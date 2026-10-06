"""Edge device tokens: ``cctv_edge_<8-char prefix>_<secret>``.

Only the SHA-256 hash is stored; lookups go by the prefix (unique) and the hash is compared in
constant time. Generated prefixes are 8 hex characters; configured demo tokens may use any 8
lowercase alphanumerics.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass

TOKEN_PREFIX = "cctv_edge_"
_TOKEN_RE = re.compile(r"^cctv_edge_([a-z0-9]{8})_([A-Za-z0-9_\-]{8,256})$")


@dataclass(frozen=True)
class NewToken:
    token: str
    prefix: str
    token_hash: str


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def parse_token(token: str) -> tuple[str, str] | None:
    m = _TOKEN_RE.match(token.strip())
    if not m:
        return None
    return m.group(1), m.group(2)


def generate_token() -> NewToken:
    prefix = secrets.token_hex(4)
    secret = secrets.token_urlsafe(32)
    token = f"{TOKEN_PREFIX}{prefix}_{secret}"
    return NewToken(token=token, prefix=prefix, token_hash=hash_token(token))


def from_configured(token: str) -> NewToken:
    parsed = parse_token(token)
    if parsed is None:
        raise ValueError("edge token must look like cctv_edge_<8 chars>_<secret>")
    return NewToken(token=token, prefix=parsed[0], token_hash=hash_token(token))


def verify_token(token: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_token(token), stored_hash)
