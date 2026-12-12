"""Client of the Wikipedia REST API: random article summaries."""
import asyncio
import logging
from dataclasses import dataclass
from typing import Optional

import aiohttp


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WikipediaArticle:
    title: str
    extract: str
    url: str


class WikipediaService:
    """Fetches random article summaries; one aiohttp session for the bot's lifetime."""

    BASE_URL = "https://{language}.wikipedia.org/api/rest_v1/page/random/summary"
    TIMEOUT_SECONDS = 10
    # Wikimedia asks API clients to identify themselves
    USER_AGENT = "TelegramAnalyticsBot-WikipediaPlugin/1.0 (Telegram bot; aiohttp)"
    MAX_RETRIES = 2
    RETRY_DELAY_SECONDS = 0.5

    def __init__(self):
        self._session: Optional[aiohttp.ClientSession] = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.TIMEOUT_SECONDS),
                headers={"User-Agent": self.USER_AGENT},
            )
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()

    @staticmethod
    def parse(data: dict) -> Optional[WikipediaArticle]:
        """Article from an API response, or None if title or URL is missing."""
        title = (data.get("title") or "").strip()
        url = ((data.get("content_urls") or {}).get("desktop") or {}).get("page")
        if not title or not url:
            return None
        return WikipediaArticle(title=title, extract=(data.get("extract") or "").strip(), url=url)

    async def get_random_article(self, language: str) -> Optional[WikipediaArticle]:
        """Random article of the language edition, or None after failed attempts."""
        url = self.BASE_URL.format(language=language)
        for attempt in range(1, self.MAX_RETRIES + 1):
            try:
                session = await self._get_session()
                async with session.get(url) as response:
                    if response.status == 200:
                        article = self.parse(await response.json())
                        if article is None:
                            logger.warning(f"Incomplete Wikipedia article for '{language}'")
                        return article
                    logger.warning(
                        f"Wikipedia API returned {response.status} for '{language}' "
                        f"(attempt {attempt}/{self.MAX_RETRIES})"
                    )
            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                logger.warning(
                    f"Wikipedia request failed for '{language}' "
                    f"(attempt {attempt}/{self.MAX_RETRIES}): {e!r}"
                )
            except Exception as e:
                logger.error(f"Unexpected Wikipedia error for '{language}': {e}", exc_info=True)
                return None
            if attempt < self.MAX_RETRIES:
                await asyncio.sleep(self.RETRY_DELAY_SECONDS)
        return None
