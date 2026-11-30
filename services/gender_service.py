"""Service for storing and changing user gender (used to address users correctly in prompts)."""
import logging
from typing import Optional, Tuple

from database.repository import UserGenderRepository
from utils.chat_members import MemberCheck, filter_members


logger = logging.getLogger(__name__)

GENDER_FEMALE = "f"
GENDER_MALE = "m"
GENDER_CLEAR = "clear"

GENDER_LABELS = {GENDER_FEMALE: "женский", GENDER_MALE: "мужской"}

_GENDER_ALIASES = {
    "f": GENDER_FEMALE, "ж": GENDER_FEMALE, "female": GENDER_FEMALE,
    "m": GENDER_MALE, "м": GENDER_MALE, "male": GENDER_MALE,
    "clear": GENDER_CLEAR, "reset": GENDER_CLEAR, "сброс": GENDER_CLEAR, "-": GENDER_CLEAR,
}

USAGE_USER = (
    "Использование: /gender f или /gender m\n"
    "f - женский, m - мужской, clear - сбросить."
)
USAGE_ADMIN = (
    USAGE_USER + "\n\n"
    "Админ может указать другого пользователя:\n"
    "/gender @username f\n"
    "или ответить командой на его сообщение: /gender f"
)
DENIED = "Только админ может менять пол другим пользователям."


def parse_gender_token(token: str) -> Optional[str]:
    """Return 'f', 'm', GENDER_CLEAR or None if the token is not a gender."""
    return _GENDER_ALIASES.get(token.strip().lower())


class GenderService:
    """Business logic of the gender commands (independent of Telegram types)."""
    
    def __init__(self, repository: UserGenderRepository):
        self.repository = repository
    
    async def handle_command(
        self,
        actor_id: int,
        actor_name: str,
        is_admin: bool,
        args: str,
        reply_target: Optional[Tuple[int, str]] = None
    ) -> str:
        """
        Process /gender or /set_gender and return the text of the reply.
        
        Args:
            actor_id: Telegram id of the user who sent the command
            actor_name: Display name of the actor ("@username" or first name)
            is_admin: Whether the actor is the bot admin
            args: Text after the command
            reply_target: (user_id, display name) of the author of the replied message
        """
        usage = USAGE_ADMIN if is_admin else USAGE_USER
        tokens = args.split()
        
        # Target taken from the reply (if any), otherwise the actor himself
        target_id, target_name = reply_target if reply_target else (actor_id, actor_name)
        if reply_target and not is_admin and reply_target[0] != actor_id:
            return DENIED
        
        if not tokens:
            current = await self.repository.get(target_id)
            label = GENDER_LABELS.get(current, "не задан")
            return f"Пол {target_name}: {label}.\n\n{usage}"
        
        gender = parse_gender_token(tokens[-1])
        if gender is None or len(tokens) > 2:
            return f"Не понял команду.\n\n{usage}"
        
        if len(tokens) == 2:
            ref = tokens[0]
            if not is_admin and ref.lstrip("@").lower() != actor_name.lstrip("@").lower():
                return DENIED
            if not is_admin:
                target_id, target_name = actor_id, actor_name
            else:
                resolved = await self._resolve_ref(ref)
                if resolved is None:
                    return (
                        f"Не знаю пользователя {ref}: его нет среди сохранённых сообщений. "
                        "Ответь командой на его сообщение."
                    )
                target_id, target_name = resolved
        
        if gender == GENDER_CLEAR:
            await self.repository.delete(target_id)
            logger.info("User gender cleared", extra={"user_id": target_id, "by": actor_id})
            return f"Пол {target_name} сброшен."
        
        await self.repository.set(target_id, gender, target_name if target_name.startswith("@") else None)
        logger.info(
            "User gender set",
            extra={"user_id": target_id, "gender": gender, "by": actor_id}
        )
        return f"Готово: у {target_name} теперь {GENDER_LABELS[gender]} пол."
    
    async def format_list(self, member_check: Optional[MemberCheck] = None) -> str:
        """
        Return a plain-text list of saved genders.

        With ``member_check`` only users for whom it returns True are listed
        (genders of the current group's members).
        """
        rows = await self.repository.get_all()
        if not rows:
            return "Пол пока не задан ни одному пользователю."
        title = "Заданный пол"
        if member_check is not None:
            rows = await filter_members(rows, member_check)
            if not rows:
                return "У участников этой группы пол не задан."
            title = "Заданный пол участников группы"
        lines = [
            f"{r['username'] or 'без username'} ({r['user_id']}): {GENDER_LABELS.get(r['gender'], r['gender'])}"
            for r in rows
        ]
        return f"{title} ({len(rows)}):\n" + "\n".join(lines)
    
    async def _resolve_ref(self, ref: str) -> Optional[Tuple[int, str]]:
        """Resolve '@username' or a numeric user id to (user_id, display name)."""
        if ref.isdigit():
            return int(ref), ref
        username = ref.lstrip("@")
        if not username:
            return None
        user_id = await self.repository.find_user_id_by_username(username)
        if user_id is None:
            return None
        return user_id, f"@{username}"
