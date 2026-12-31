import hashlib
import os
import uuid
from pathlib import Path

# Linux NAME_MAX is 255 bytes (UTF-8). Keep a safe margin for all components.
MAX_PATH_COMPONENT_BYTES = 240


def truncate_utf8_bytes(text: str, max_bytes: int) -> str:
    """Truncate a string cleanly at UTF-8 character boundaries."""
    if max_bytes <= 0 or not text:
        return ""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    truncated = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return truncated.rstrip(" .")


def safe_path_component(
    name: str,
    *,
    suffix: str = "",
    max_bytes: int = MAX_PATH_COMPONENT_BYTES,
) -> str:
    """Ensure a single path component (with optional suffix) stays within UTF-8 byte limits.

    Normal names within `max_bytes` are returned unchanged. Overlong names are
    deterministically truncated and tagged with an 8-char SHA-1 hash of the
    original full component name to prevent collisions.
    """
    candidate = f"{name}{suffix}"
    if len(candidate.encode("utf-8")) <= max_bytes:
        return candidate

    digest = hashlib.sha1(candidate.encode("utf-8")).hexdigest()[:8]
    tail = f"_{digest}{suffix}"
    tail_bytes = len(tail.encode("utf-8"))
    allowed_prefix_bytes = max(1, max_bytes - tail_bytes)
    prefix = truncate_utf8_bytes(name, allowed_prefix_bytes)
    if not prefix:
        return f"{digest}{suffix}"[:max_bytes]
    return f"{prefix}{tail}"


def safe_relative_path(
    relative_path: Path,
    *,
    max_bytes: int = MAX_PATH_COMPONENT_BYTES,
) -> Path:
    """Apply `safe_path_component` to every segment of a relative path."""
    parts = [
        safe_path_component(part, max_bytes=max_bytes)
        for part in relative_path.parts
        if part not in ("", ".")
    ]
    return Path(*parts) if parts else Path()


def write_strm_atomically(target_path: Path, content: str) -> None:
    """Write a .strm file atomically using a short fixed-length temp filename."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = target_path.with_name(f".tmp.{uuid.uuid4().hex[:12]}.strm")
    try:
        temporary_path.write_text(content, encoding="utf-8")
        os.replace(temporary_path, target_path)
    finally:
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError:
            pass
