"""Demonstration-grade authentication + role-based access control.

HONESTY (SPEC §2): this is a DEMO access-control layer, NOT production security.
It uses real, honest primitives (PBKDF2-HMAC-SHA256 password hashing with a
per-user salt; HMAC-SHA256 signed session tokens) so the approach is defensible,
but production hardening is out of scope and marked below:

    # PRODUCTION INTEGRATION POINT — SSO / secrets vault / rate-limiting /
    # short-lived rotating keys / HTTPS-only secure cookies.

Passwords are never stored in plaintext. Demo accounts are pre-seeded (one per
role) with credentials shown on the login screen — because it's a demo.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time

# Roles
LEA = "LEA"
BANK = "Bank"
I4C = "I4C"
ADMIN = "Admin"
ROLES = (LEA, BANK, I4C, ADMIN)

# PRODUCTION INTEGRATION POINT — load from a secrets vault, rotate regularly.
_SECRET = os.getenv("DHAN_AUTH_SECRET", "dhanrakshak-demo-signing-key-not-for-production")
_PBKDF2_ITER = 200_000
_TOKEN_TTL_SECONDS = 8 * 3600


def hash_password(password: str, salt: bytes | None = None) -> str:
    """PBKDF2-HMAC-SHA256 with a per-user random salt. Returns a self-describing
    string 'pbkdf2$iter$salt_hex$hash_hex' — never the plaintext."""
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _PBKDF2_ITER)
    return f"pbkdf2${_PBKDF2_ITER}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iters, salt_hex, hash_hex = stored.split("$")
        assert scheme == "pbkdf2"
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), int(iters))
        return hmac.compare_digest(dk.hex(), hash_hex)
    except Exception:
        return False


# --- pre-seeded demo users (hashed at import) --------------------------------

DEMO_CREDENTIALS = {
    "lea": ("lea123", LEA),
    "bank": ("bank123", BANK),
    "i4c": ("i4c123", I4C),
    "admin": ("admin123", ADMIN),
}

# {username: {"role": ..., "password_hash": ...}} — hash computed once, no plaintext kept.
USERS: dict[str, dict] = {
    username: {"role": role, "password_hash": hash_password(pw)}
    for username, (pw, role) in DEMO_CREDENTIALS.items()
}


# --- signed session tokens ---------------------------------------------------


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def make_token(username: str, role: str) -> str:
    payload = {"u": username, "role": role, "exp": int(time.time()) + _TOKEN_TTL_SECONDS}
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(_SECRET.encode(), body.encode(), hashlib.sha256).digest()
    return f"{body}.{_b64(sig)}"


def verify_token(token: str) -> dict | None:
    """Return {'u', 'role'} for a valid, unexpired, correctly-signed token, else None."""
    try:
        body, sig = token.split(".")
        expected = hmac.new(_SECRET.encode(), body.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(_unb64(sig), expected):
            return None
        payload = json.loads(_unb64(body))
        if payload.get("exp", 0) < int(time.time()):
            return None
        return {"u": payload["u"], "role": payload["role"]}
    except Exception:
        return None


def authenticate(username: str, password: str) -> dict | None:
    user = USERS.get((username or "").strip().lower())
    if not user:
        return None
    if not verify_password(password, user["password_hash"]):
        return None
    return {"u": username.strip().lower(), "role": user["role"]}
