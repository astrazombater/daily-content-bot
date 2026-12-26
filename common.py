"""Shared HTTP helpers: timeouts, safe retries and secret-free error messages."""
from __future__ import annotations

import logging
import os
import re
import time

import requests

log = logging.getLogger("bot")
USER_AGENT = "daily-content-bot/1.0 (+https://github.com/{})".format(
    os.getenv("GITHUB_REPOSITORY", "local/dev")
)
_SECRET_QUERY = re.compile(r"(access_token|refresh_token|client_secret|key)=[^&\s\"']+")


class ApiError(RuntimeError):
    """A failed call. `ambiguous` means the server MAY have acted on it."""

    def __init__(self, message: str, status: int | None = None, ambiguous: bool = False):
        super().__init__(_SECRET_QUERY.sub(r"\1=***", message))
        self.status = status
        self.ambiguous = ambiguous


def request(method: str, url: str, *, retries: int = 3, safe: bool | None = None,
            timeout: int = 30, **kwargs) -> requests.Response:
    """HTTP with backoff.

    Reads (and calls marked safe=True) retry on network errors, 429 and 5xx.
    Writes retry ONLY on 429, so a slow server can never cause a double post.
    """
    safe = method.upper() == "GET" if safe is None else safe
    headers = {"User-Agent": USER_AGENT, **kwargs.pop("headers", {})}
    for attempt in range(1, retries + 1):
        wait = 2 ** attempt
        try:
            resp = requests.request(method, url, headers=headers, timeout=timeout, **kwargs)
        except requests.RequestException as exc:
            if safe and attempt < retries:
                time.sleep(wait)
                continue
            raise ApiError(f"{method} {url.split('?')[0]}: {type(exc).__name__}",
                           ambiguous=not safe) from None
        if resp.ok:
            return resp
        retryable = resp.status_code == 429 or (safe and resp.status_code >= 500)
        if retryable and attempt < retries:
            try:
                wait = max(wait, int(float(resp.headers.get("Retry-After", 0))))
            except ValueError:
                pass
            if wait <= 120:
                log.warning("HTTP %s from %s, retrying in %ss", resp.status_code,
                            url.split("?")[0], wait)
                time.sleep(wait)
                continue
        raise ApiError(
            f"{method} {url.split('?')[0]} -> HTTP {resp.status_code}: {resp.text[:300]}",
            status=resp.status_code,
            ambiguous=not safe and resp.status_code >= 500,
        )
    raise ApiError(f"{method} {url.split('?')[0]}: retries exhausted")
