"""Shared test setup."""
import functools

import httpx._transports.default as _httpx_transport

# Every httpx client (e.g. AsyncOpenAI inside OpenAIClient) builds 3 transports, and each one loads the CA bundle from disk: ~0.3 s per
# transport, ~0.9 s per OpenAIClient on Windows. Tests never open real TLS
# connections, so one shared SSL context per (verify, cert, trust_env) is enough.
_original_create_ssl_context = _httpx_transport.create_ssl_context


@functools.lru_cache(maxsize=None)
def _cached_ssl_context(verify, cert, trust_env):
    return _original_create_ssl_context(verify=verify, cert=cert, trust_env=trust_env)


def _create_ssl_context(verify=True, cert=None, trust_env=True):
    try:
        return _cached_ssl_context(verify, cert, trust_env)
    except TypeError:
        # Unhashable arguments (e.g. a ready SSLContext): no caching
        return _original_create_ssl_context(verify=verify, cert=cert, trust_env=trust_env)


_httpx_transport.create_ssl_context = _create_ssl_context
