"""API-key authentication. The key a caller presents decides WHO they are; nothing the caller types does.

REVIEWER_KEYS in .env is a comma-separated list of  identity:key  pairs, e.g.  alice@company.com:Xk3...,bob@company.com:Qw9...
The approval endpoint takes the reviewer's name from the key, so `approved_by` in the outbox cannot be spoofed by
sending a different name in the request body.
"""

from __future__ import annotations

import logging
import secrets
from functools import lru_cache

from fastapi import Depends, HTTPException, Security
from fastapi.security import APIKeyHeader

from .config import get_settings

log = logging.getLogger(__name__)
_header = APIKeyHeader(name="X-API-Key", auto_error=False, description="A reviewer's API key (see REVIEWER_KEYS in .env)")


def parse_keys(raw: str) -> dict[str, str]:
    """'alice:k1,bob:k2' -> {'k1': 'alice', 'k2': 'bob'}. Blank or malformed entries are skipped."""
    keys: dict[str, str] = {}
    for part in (raw or "").split(","):
        who, sep, key = part.strip().partition(":")
        if sep and who.strip() and key.strip():
            keys[key.strip()] = who.strip()
    return keys


@lru_cache
def get_reviewer_keys() -> dict[str, str]:
    return parse_keys(get_settings().reviewer_keys)


def current_reviewer(key: str | None = Security(_header), keys: dict[str, str] = Depends(get_reviewer_keys)) -> str:
    """The authenticated reviewer's identity, or an HTTP error. Fails closed: no configured keys means nobody gets in."""
    if not keys:
        raise HTTPException(503, "Authentication is not configured: set REVIEWER_KEYS in .env and restart")
    who = None
    for known, name in keys.items():  # check every key (no early exit) and compare in constant time
        if key and secrets.compare_digest(known.encode(), key.encode()):
            who = name
    if who is None:
        log.warning("rejected request: missing or invalid API key")
        raise HTTPException(401, "Missing or invalid API key", headers={"WWW-Authenticate": "ApiKey"})
    return who
