import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from fastapi import HTTPException, Request, Response, status

import init

SESSION_COOKIE = "telegram_115bot_session"
SESSION_TTL_SECONDS = 12 * 60 * 60
LOGIN_WINDOW_SECONDS = 10 * 60
LOGIN_MAX_FAILURES = 8
_SESSION_SECRET = secrets.token_bytes(32)
_login_failures: dict[str, tuple[int, float]] = {}


def get_web_config() -> dict[str, Any]:
    config = init.bot_config.get("web_console") or {}
    return config if isinstance(config, dict) else {}


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _sign(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    signature = hmac.new(_SESSION_SECRET, raw, hashlib.sha256).digest()
    return f"{_encode(raw)}.{_encode(signature)}"


def _verify(token: str) -> dict[str, Any] | None:
    try:
        raw_token, signature_token = token.split(".", 1)
        raw = _decode(raw_token)
        signature = _decode(signature_token)
        expected = hmac.new(_SESSION_SECRET, raw, hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            return None
        payload = json.loads(raw)
        if payload.get("expires_at", 0) < time.time():
            return None
        return payload
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def validate_credentials(username: str, password: str) -> bool:
    config = get_web_config()
    expected_username = str(config.get("username", "admin"))
    expected_password = str(config.get("password", "change_this_password"))
    password_hash = str(config.get("password_hash", ""))
    password_valid = False
    if password_hash:
        try:
            algorithm, iterations_text, salt_hex, expected_hex = password_hash.split("$", 3)
            if algorithm == "pbkdf2_sha256":
                actual = hashlib.pbkdf2_hmac(
                    "sha256",
                    password.encode("utf-8"),
                    bytes.fromhex(salt_hex),
                    int(iterations_text),
                ).hex()
                password_valid = hmac.compare_digest(actual, expected_hex)
        except (ValueError, TypeError):
            password_valid = False
    else:
        password_valid = (
            hmac.compare_digest(password, expected_password)
            and expected_password != "change_this_password"
        )
    return bool(hmac.compare_digest(username, expected_username) and password_valid)


def hash_password(password: str) -> str:
    iterations = 310_000
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        iterations,
    )
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"


def login_is_rate_limited(client_id: str) -> bool:
    count, reset_at = _login_failures.get(client_id, (0, 0.0))
    if reset_at <= time.monotonic():
        _login_failures.pop(client_id, None)
        return False
    return count >= LOGIN_MAX_FAILURES


def record_login_failure(client_id: str) -> None:
    now = time.monotonic()
    count, reset_at = _login_failures.get(client_id, (0, 0.0))
    if reset_at <= now:
        count = 0
    _login_failures[client_id] = (count + 1, now + LOGIN_WINDOW_SECONDS)


def clear_login_failures(client_id: str) -> None:
    _login_failures.pop(client_id, None)


def set_session_cookie(response: Response, username: str, secure: bool = False) -> None:
    token = _sign(
        {
            "username": username,
            "expires_at": int(time.time() + SESSION_TTL_SECONDS),
        }
    )
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=secure,
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE)


def get_session_user(request: Request) -> str | None:
    token = request.cookies.get(SESSION_COOKIE)
    payload = _verify(token) if token else None
    return payload.get("username") if payload else None


def require_session(request: Request) -> str:
    username = get_session_user(request)
    if username is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="请先登录 Web 控制台",
        )
    return username
