import os
import shutil
import tempfile
import threading
import uuid
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import init
from telethon import TelegramClient
from telethon.errors import (
    AuthKeyError,
    AuthKeyUnregisteredError,
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberInvalidError,
    SessionPasswordNeededError,
    SessionRevokedError,
    UserDeactivatedBanError,
    UserDeactivatedError,
)

_FLOW_TTL = timedelta(minutes=10)
_VALIDATION_CACHE_TTL = timedelta(hours=24)
_flows_lock = threading.Lock()
_flows: dict[str, dict[str, Any]] = {}
_active_flow_id: str | None = None
_validation_lock = threading.Lock()
_validation_in_progress = False
_validation_result: dict[str, Any] = {
    "state": "unchecked",
    "checked_at": None,
    "account": None,
    "detail": None,
}


class TelegramSessionError(RuntimeError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class SessionInfo:
    exists: bool
    size: int | None
    updated_at: str | None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _configured_api() -> tuple[int, str]:
    api_id = str(init.bot_config.get("tg_api_id") or "").strip()
    api_hash = str(init.bot_config.get("tg_api_hash") or "").strip()
    try:
        parsed_api_id = int(api_id)
    except ValueError:
        parsed_api_id = 0
    if not parsed_api_id or not api_hash or api_hash.startswith("your_"):
        raise TelegramSessionError(
            "请先在配置中心填写有效的 Telegram API ID 和 API Hash",
            409,
        )
    return parsed_api_id, api_hash


def _api_is_configured() -> bool:
    try:
        _configured_api()
        return True
    except TelegramSessionError:
        return False


def _proxy() -> tuple[Any, ...] | None:
    value = (os.getenv("HTTP_PROXY") or os.getenv("HTTPS_PROXY") or "").strip()
    if not value:
        return None
    if "://" not in value:
        value = f"http://{value}"
    parsed = urlparse(value)
    if not parsed.hostname or not parsed.port or parsed.scheme.lower() not in {
        "http",
        "https",
    }:
        return None
    import socks

    return (
        socks.HTTP,
        parsed.hostname,
        parsed.port,
        True,
        parsed.username,
        parsed.password,
    )


def _session_info() -> SessionInfo:
    path = Path(init.TG_SESSION_FILE)
    if not path.is_file():
        return SessionInfo(False, None, None)
    stat = path.stat()
    return SessionInfo(
        True,
        stat.st_size,
        datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(
            timespec="seconds"
        ),
    )


def _mask_phone(phone: str) -> str:
    digits = "".join(character for character in phone if character.isdigit())
    if len(digits) <= 6:
        return f"+{digits}"
    return f"+{digits[:3]}****{digits[-4:]}"


def _public_flow(flow: dict[str, Any]) -> dict[str, Any]:
    return {
        "request_id": flow["request_id"],
        "state": flow["state"],
        "phone_masked": flow["phone_masked"],
        "expires_at": flow["expires_at"].isoformat(timespec="seconds"),
    }


async def _discard_flow(flow: dict[str, Any]) -> None:
    global _active_flow_id

    client: TelegramClient | None = flow.get("client")
    if client is not None:
        try:
            await client.disconnect()
        except Exception:
            pass
    shutil.rmtree(flow["temp_dir"], ignore_errors=True)
    with _flows_lock:
        _flows.pop(flow["request_id"], None)
        if _active_flow_id == flow["request_id"]:
            _active_flow_id = None


async def _expire_flows() -> None:
    with _flows_lock:
        expired = [
            flow for flow in _flows.values() if flow["expires_at"] <= _now()
        ]
    for flow in expired:
        await _discard_flow(flow)


def _cleanup_abandoned_temp_dirs() -> None:
    target_parent = Path(init.TG_SESSION_FILE).parent
    if not target_parent.is_dir():
        return
    with _flows_lock:
        active_dirs = {Path(flow["temp_dir"]).name for flow in _flows.values()}
    cutoff = _now().timestamp() - _FLOW_TTL.total_seconds()
    for prefix in (".telegram-login-*", ".telegram-check-*"):
        for path in target_parent.glob(prefix):
            if path.name in active_dirs:
                continue
            try:
                if path.stat().st_mtime < cutoff:
                    shutil.rmtree(path, ignore_errors=True)
            except FileNotFoundError:
                pass


def _flow_for(username: str, request_id: str) -> dict[str, Any]:
    with _flows_lock:
        flow = _flows.get(request_id)
    if flow is None or flow["username"] != username:
        raise TelegramSessionError("登录流程不存在或已过期，请重新开始", 404)
    if flow["expires_at"] <= _now():
        raise TelegramSessionError("登录流程已过期，请重新开始", 410)
    return flow


async def get_telegram_session_status(username: str) -> dict[str, Any]:
    await _expire_flows()
    _cleanup_abandoned_temp_dirs()
    session = _session_info()
    with _flows_lock:
        active = next(
            (
                flow
                for flow in _flows.values()
                if flow["username"] == username
            ),
            None,
        )
        active_payload = _public_flow(active) if active else None
        busy = _active_flow_id is not None and active is None
    with _validation_lock:
        validation = dict(_validation_result)
        validation_in_progress = _validation_in_progress
    if not session.exists:
        validation = {
            "state": "missing",
            "checked_at": None,
            "account": None,
            "detail": "未找到 Session 文件",
            "session_updated_at": None,
        }
    elif (
        validation.get("session_updated_at")
        and validation["session_updated_at"] != session.updated_at
    ):
        validation = {
            "state": "unchecked",
            "checked_at": None,
            "account": None,
            "detail": "Session 文件已变化，请重新检查有效性",
            "session_updated_at": session.updated_at,
        }
    return {
        "configured": _api_is_configured(),
        "session_exists": session.exists,
        "session_size": session.size,
        "session_updated_at": session.updated_at,
        "active_flow": active_payload,
        "busy": busy,
        "validation": validation,
        "validation_in_progress": validation_in_progress,
    }


def _set_validation_result(
    state: str,
    detail: str | None = None,
    account: dict[str, Any] | None = None,
) -> dict[str, Any]:
    global _validation_result

    result = {
        "state": state,
        "checked_at": _now().isoformat(timespec="seconds"),
        "account": account,
        "detail": detail,
        "session_updated_at": _session_info().updated_at,
    }
    with _validation_lock:
        _validation_result = result
    return result


def mark_telegram_session_invalid(detail: str) -> dict[str, Any]:
    return _set_validation_result("invalid", detail)


def mark_telegram_session_check_error(detail: str) -> dict[str, Any]:
    return _set_validation_result("error", detail)


async def check_telegram_session(force: bool = False) -> dict[str, Any]:
    global _validation_in_progress

    with _validation_lock, _flows_lock:
        previous = dict(_validation_result)
        if _validation_in_progress:
            raise TelegramSessionError("Session 有效性检查正在进行", 409)
        if _active_flow_id is not None:
            raise TelegramSessionError("正在登录 Telegram，不能同时检查 Session", 409)
        checked_at = previous.get("checked_at")
        if (
            not force
            and checked_at
            and previous.get("session_updated_at") == _session_info().updated_at
        ):
            try:
                checked = datetime.fromisoformat(checked_at)
                if _now() - checked < _VALIDATION_CACHE_TTL:
                    return previous
            except (TypeError, ValueError):
                pass
        _validation_in_progress = True

    session = _session_info()
    temp_dir: str | None = None
    client: TelegramClient | None = None
    try:
        api_id, api_hash = _configured_api()
        if not session.exists:
            return _set_validation_result("missing", "未找到 Session 文件")

        temp_dir = tempfile.mkdtemp(prefix=".telegram-check-", dir=Path(init.TG_SESSION_FILE).parent)
        copied_session = Path(temp_dir) / "user_session.session"
        shutil.copy2(init.TG_SESSION_FILE, copied_session)
        client_params: dict[str, Any] = {
            "session": str(copied_session.with_suffix("")),
            "api_id": api_id,
            "api_hash": api_hash,
        }
        proxy = _proxy()
        if proxy:
            client_params["proxy"] = proxy
        client = TelegramClient(**client_params)
        await client.connect()
        if not await client.is_user_authorized():
            return _set_validation_result(
                "invalid", "Session 已失效，请重新登录"
            )
        me = await client.get_me()
        if me is None:
            return _set_validation_result(
                "invalid", "Session 已登录但无法读取 Telegram 用户"
            )
        return _set_validation_result(
            "valid",
            account={
                "first_name": getattr(me, "first_name", "") or "",
                "username": getattr(me, "username", "") or "",
            },
        )
    except (
        AuthKeyError,
        AuthKeyUnregisteredError,
        SessionRevokedError,
        UserDeactivatedError,
        UserDeactivatedBanError,
    ) as error:
        return _set_validation_result(
            "invalid", f"Telegram 已撤销当前 Session（{type(error).__name__}）"
        )
    except TelegramSessionError:
        raise
    except Exception as error:
        detail = f"无法连接 Telegram，现有 Session 未修改（{type(error).__name__}）"
        return _set_validation_result("error", detail)
    finally:
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                pass
        if temp_dir:
            shutil.rmtree(temp_dir, ignore_errors=True)
        with _validation_lock:
            _validation_in_progress = False


def schedule_telegram_session_check() -> None:
    session = _session_info()
    if not session.exists or not _api_is_configured():
        return

    def run() -> None:
        try:
            asyncio.run(check_telegram_session())
        except TelegramSessionError as error:
            if init.logger is not None:
                init.logger.warning(f"Telegram Session 启动检查失败: {error}")

    threading.Thread(
        target=run,
        daemon=True,
        name="telegram-session-check",
    ).start()


async def start_telegram_session(
    username: str, phone: str, replace: bool = False
) -> dict[str, Any]:
    global _active_flow_id

    api_id, api_hash = _configured_api()
    normalized_phone = phone.strip().replace(" ", "")
    if not normalized_phone.startswith("+") or not normalized_phone[1:].isdigit():
        raise TelegramSessionError("手机号必须使用国际格式，例如 +8613812345678", 422)
    if _session_info().exists and not replace:
        raise TelegramSessionError("Session 已存在，请确认重新登录后再开始", 409)

    await _expire_flows()
    _cleanup_abandoned_temp_dirs()
    request_id = uuid.uuid4().hex
    with _validation_lock, _flows_lock:
        if _validation_in_progress:
            raise TelegramSessionError("Session 有效性检查正在进行，请稍后再登录", 409)
        if _active_flow_id is not None:
            raise TelegramSessionError("另一个 Telegram 登录流程正在进行", 409)
        _active_flow_id = request_id

    target = Path(init.TG_SESSION_FILE)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_dir = tempfile.mkdtemp(prefix=".telegram-login-", dir=target.parent)
    client_params: dict[str, Any] = {
        "session": str(Path(temp_dir) / "user_session"),
        "api_id": api_id,
        "api_hash": api_hash,
    }
    proxy = _proxy()
    if proxy:
        client_params["proxy"] = proxy
    client = TelegramClient(**client_params)
    flow: dict[str, Any] = {
        "request_id": request_id,
        "username": username,
        "phone": normalized_phone,
        "phone_masked": _mask_phone(normalized_phone),
        "phone_code_hash": None,
        "state": "awaiting_code",
        "expires_at": _now() + _FLOW_TTL,
        "temp_dir": temp_dir,
        "session_file": str(Path(temp_dir) / "user_session.session"),
        "client": client,
        "target": str(target),
    }
    with _flows_lock:
        _flows[request_id] = flow

    try:
        await client.connect()
        if await client.is_user_authorized():
            await client.sign_out()
        sent = await client.send_code_request(normalized_phone)
        flow["phone_code_hash"] = sent.phone_code_hash
        return _public_flow(flow)
    except PhoneNumberInvalidError as error:
        await _discard_flow(flow)
        raise TelegramSessionError("手机号无效，请检查国际区号", 422) from error
    except FloodWaitError as error:
        retry_after = int(getattr(error, "seconds", 60) or 60)
        await _discard_flow(flow)
        raise TelegramSessionError(
            f"Telegram 请求过于频繁，请等待 {retry_after} 秒后重试",
            429,
        ) from error
    except Exception as error:
        await _discard_flow(flow)
        raise TelegramSessionError("无法连接 Telegram 或发送验证码，请稍后重试", 502) from error


async def submit_telegram_code(
    username: str, request_id: str, code: str
) -> dict[str, Any]:
    flow = _flow_for(username, request_id)
    if flow["state"] != "awaiting_code":
        raise TelegramSessionError("当前步骤不需要验证码", 409)
    normalized_code = code.strip().replace(" ", "")
    if not normalized_code or len(normalized_code) > 12:
        raise TelegramSessionError("验证码格式无效", 422)
    try:
        await flow["client"].sign_in(
            phone=flow["phone"],
            code=normalized_code,
            phone_code_hash=flow["phone_code_hash"],
        )
    except SessionPasswordNeededError:
        flow["state"] = "awaiting_password"
        return _public_flow(flow)
    except PhoneCodeInvalidError as error:
        raise TelegramSessionError("验证码错误，请重新输入", 422) from error
    except PhoneCodeExpiredError as error:
        await _discard_flow(flow)
        raise TelegramSessionError("验证码已过期，请重新开始登录", 410) from error
    except FloodWaitError as error:
        await _discard_flow(flow)
        retry_after = int(getattr(error, "seconds", 60) or 60)
        raise TelegramSessionError(
            f"Telegram 请求过于频繁，请等待 {retry_after} 秒后重试",
            429,
        ) from error
    except Exception as error:
        await _discard_flow(flow)
        raise TelegramSessionError("Telegram 验证失败，请重新开始登录", 502) from error
    return await _complete_flow(flow)


async def submit_telegram_password(
    username: str, request_id: str, password: str
) -> dict[str, Any]:
    flow = _flow_for(username, request_id)
    if flow["state"] != "awaiting_password":
        raise TelegramSessionError("当前步骤不需要两步验证密码", 409)
    if not password:
        raise TelegramSessionError("请输入两步验证密码", 422)
    try:
        await flow["client"].sign_in(password=password)
    except PasswordHashInvalidError as error:
        raise TelegramSessionError("两步验证密码错误，请重新输入", 422) from error
    except FloodWaitError as error:
        await _discard_flow(flow)
        retry_after = int(getattr(error, "seconds", 60) or 60)
        raise TelegramSessionError(
            f"Telegram 请求过于频繁，请等待 {retry_after} 秒后重试",
            429,
        ) from error
    except Exception as error:
        await _discard_flow(flow)
        raise TelegramSessionError("两步验证失败，请重新开始登录", 502) from error
    return await _complete_flow(flow)


async def _complete_flow(flow: dict[str, Any]) -> dict[str, Any]:
    global _active_flow_id

    client: TelegramClient = flow["client"]
    try:
        me = await client.get_me()
        if me is None:
            raise TelegramSessionError("登录未完成，Telegram 未返回用户信息", 502)
        await client.disconnect()
        session_file = Path(flow["session_file"])
        if not session_file.is_file():
            raise TelegramSessionError("登录成功，但 Session 文件未生成", 500)
        os.replace(session_file, flow["target"])
        os.chmod(flow["target"], 0o600)
        shutil.rmtree(flow["temp_dir"], ignore_errors=True)
        flow["state"] = "completed"
        result = _public_flow(flow)
        result["account"] = {
            "first_name": getattr(me, "first_name", "") or "",
            "username": getattr(me, "username", "") or "",
            "phone": flow["phone_masked"],
        }
        _set_validation_result("valid", account=result["account"])
        with _flows_lock:
            _flows.pop(flow["request_id"], None)
            if _active_flow_id == flow["request_id"]:
                _active_flow_id = None
        return result
    except TelegramSessionError:
        await _discard_flow(flow)
        raise
    except Exception as error:
        await _discard_flow(flow)
        raise TelegramSessionError("登录成功后的 Session 保存失败，请重试", 500) from error


async def cancel_telegram_session(username: str, request_id: str) -> dict[str, Any]:
    flow = _flow_for(username, request_id)
    await _discard_flow(flow)
    return {"cancelled": True}
