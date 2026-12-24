"""Single-owner authentication helpers for PayChase MVP."""

import hashlib
import hmac
import os
import time
from pathlib import Path

from fastapi import HTTPException, Request, status

SESSION_COOKIE_NAME = "paychase_session"
SESSION_TTL_SECONDS = 7 * 24 * 60 * 60  # 7 days
ROOT_DIR = Path(__file__).resolve().parent.parent


def load_dotenv_if_present(env_path: Path | None = None) -> None:
    """Load key=value pairs from .env into os.environ without overwriting existing vars."""
    path = env_path or (ROOT_DIR / ".env")
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, val)


def get_admin_password() -> str:
    """Return configured ADMIN_PASSWORD (empty string if unset)."""
    load_dotenv_if_present()
    return os.environ.get("ADMIN_PASSWORD", "").strip()


def _signing_key(password: str) -> bytes:
    salt = os.environ.get("SESSION_SECRET", "paychase-local-session-salt")
    return hashlib.sha256(f"{salt}:{password}".encode("utf-8")).digest()


def create_session_token(password: str, now: int | None = None) -> str:
    """Create an HMAC-signed session token with expiry timestamp."""
    exp = int(now if now is not None else time.time()) + SESSION_TTL_SECONDS
    payload = f"owner:{exp}"
    sig = hmac.new(_signing_key(password), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}:{sig}"


def verify_session_token(token: str | None, password: str, now: int | None = None) -> bool:
    """Verify session token signature and expiry."""
    if not token or not password:
        return False
    parts = token.split(":")
    if len(parts) != 3 or parts[0] != "owner":
        return False
    try:
        exp = int(parts[1])
    except ValueError:
        return False
    current = int(now if now is not None else time.time())
    if current > exp:
        return False
    payload = f"{parts[0]}:{parts[1]}"
    expected = hmac.new(_signing_key(password), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(parts[2], expected)


def verify_password(candidate: str) -> bool:
    """Constant-time check against ADMIN_PASSWORD."""
    configured = get_admin_password()
    if not configured:
        return False
    return hmac.compare_digest(candidate, configured)


def require_auth(request: Request) -> None:
    """FastAPI dependency protecting API endpoints."""
    password = get_admin_password()
    if not password:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ADMIN_PASSWORD is not configured",
        )
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not verify_session_token(token, password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
