import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

import init

VIDEO_EXTENSIONS = {
    ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv",
    ".webm", ".m4v", ".ts", ".m2ts", ".rmvb", ".iso",
}
KEEP_METADATA_EXTENSIONS = {
    ".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx", ".sup", ".nfo",
}
SMALL_VIDEO_FALLBACK_BYTES = 30 * 1024 * 1024  # 30 MB
AD_VIDEO_KEYWORDS = (
    "最新情报",
    "最新情報",
    "信誉保证",
    "信譽保證",
    "地址获取",
    "位址獲取",
    "地址发布",
    "地址發布",
    "社区最新",
    "社區最新",
    "荷官",
    "澳门",
    "澳門",
    "博彩",
    "棋牌",
    "美少女直播",
    "聚合全网",
    "聚合全網",
    "收藏不迷路",
    "宣传片",
    "宣傳片",
)


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(init.DB_FILE, timeout=30)
    conn.execute("PRAGMA busy_timeout = 30000")
    ensure_junk_sha1_table(conn)
    return conn


def ensure_junk_sha1_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS junk_video_sha1 (
            sha1 TEXT PRIMARY KEY,
            sample_name TEXT DEFAULT '',
            file_size INTEGER DEFAULT 0,
            hit_count INTEGER DEFAULT 1,
            first_seen_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            last_seen_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """
    )


def load_known_ad_sha1s() -> set[str]:
    try:
        with _connect() as conn:
            rows = conn.execute("SELECT sha1 FROM junk_video_sha1").fetchall()
            return {str(row[0]).upper() for row in rows if row and row[0]}
    except Exception as err:
        if init.logger:
            init.logger.warning(f"读取广告视频 SHA1 黑名单失败: {err}")
        return set()


def record_ad_sha1s(entries: dict[str, tuple[str, int, int]]) -> None:
    """Persist newly discovered or re-seen ad video SHA1s into SQLite.

    entries: {sha1_upper: (sample_name, file_size, hits)}
    """
    if not entries:
        return
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        with _connect() as conn:
            for sha1, (sample_name, file_size, hits) in entries.items():
                conn.execute(
                    """
                    INSERT INTO junk_video_sha1 (
                        sha1, sample_name, file_size, hit_count, first_seen_at, last_seen_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(sha1) DO UPDATE SET
                        sample_name = CASE WHEN excluded.sample_name <> '' THEN excluded.sample_name ELSE junk_video_sha1.sample_name END,
                        file_size = CASE WHEN excluded.file_size > 0 THEN excluded.file_size ELSE junk_video_sha1.file_size END,
                        hit_count = junk_video_sha1.hit_count + excluded.hit_count,
                        last_seen_at = excluded.last_seen_at
                    """,
                    (sha1, sample_name[:200], int(file_size or 0), max(1, int(hits)), now_str, now_str),
                )
    except Exception as err:
        if init.logger:
            init.logger.warning(f"写入广告视频 SHA1 黑名单失败: {err}")


def _matches_ad_keyword(filename: str) -> bool:
    compact = "".join(str(filename or "").split()).lower()
    return any(kw.lower() in compact for kw in AD_VIDEO_KEYWORDS)


def select_junk_files(
    candidates: list[dict[str, Any]],
    *,
    min_video_bytes: int = SMALL_VIDEO_FALLBACK_BYTES,
) -> list[dict[str, Any]]:
    """Filter `< less_than` candidate files into true junk without deleting short feature videos.

    Rules:
    1. Non-video & non-subtitle/nfo files (txt, html, url, ad images, etc.) -> always delete.
    2. Videos whose SHA1 appears in >= 2 distinct parent folders (pid) -> confirmed ad video,
       persisted into `junk_video_sha1` and deleted.
    3. Videos whose SHA1 is already in `junk_video_sha1` -> deleted (works even for single tasks).
    4. Remaining single-occurrence videos -> delete only if `< min_video_bytes` (30 MB) or
       filename matches ad keywords; otherwise keep as legitimate short/multi-clip video.
    """
    if not candidates:
        return []

    known_ad_sha1s = load_known_ad_sha1s()
    video_candidates: list[dict[str, Any]] = []
    junk_files: list[dict[str, Any]] = []

    # Step 1: separate non-media junk from video candidates
    for file_item in candidates:
        fn = str(file_item.get("fn") or "")
        ext = Path(fn).suffix.lower()
        if ext in VIDEO_EXTENSIONS:
            video_candidates.append(file_item)
        elif ext in KEEP_METADATA_EXTENSIONS:
            continue
        else:
            junk_files.append(file_item)

    if not video_candidates:
        return junk_files

    # Step 2: count distinct parent dirs (pid) per SHA1 across video candidates
    sha_pids: dict[str, set[str]] = {}
    sha_samples: dict[str, tuple[str, int]] = {}
    for vf in video_candidates:
        sha = str(vf.get("sha") or "").strip().upper()
        if not sha:
            continue
        pid = str(vf.get("pid") or "")
        sha_pids.setdefault(sha, set()).add(pid)
        if sha not in sha_samples:
            try:
                fsize = int(vf.get("fs") or 0)
            except (TypeError, ValueError):
                fsize = 0
            sha_samples[sha] = (str(vf.get("fn") or ""), fsize)

    cross_folder_ad_sha1s = {
        sha for sha, pids in sha_pids.items() if len(pids) >= 2
    }
    to_record: dict[str, tuple[str, int, int]] = {}

    # Step 3: classify each video candidate
    for vf in video_candidates:
        fn = str(vf.get("fn") or "")
        sha = str(vf.get("sha") or "").strip().upper()
        try:
            fsize = int(vf.get("fs") or 0)
        except (TypeError, ValueError):
            fsize = 0

        if sha and (sha in cross_folder_ad_sha1s or sha in known_ad_sha1s):
            junk_files.append(vf)
            sample_name, sample_size = sha_samples.get(sha, (fn, fsize))
            prev = to_record.get(sha)
            to_record[sha] = (sample_name, sample_size, (prev[2] + 1) if prev else 1)
        elif fsize < min_video_bytes or _matches_ad_keyword(fn):
            junk_files.append(vf)
            if sha and _matches_ad_keyword(fn):
                prev = to_record.get(sha)
                to_record[sha] = (fn, fsize, (prev[2] + 1) if prev else 1)

    if to_record:
        record_ad_sha1s(to_record)

    return junk_files
