# -*- coding: utf-8 -*-

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional


VIDEO_EXTENSIONS = {
    ".3gp",
    ".avi",
    ".flv",
    ".m2ts",
    ".m4v",
    ".mkv",
    ".mov",
    ".mp4",
    ".mpg",
    ".mpeg",
    ".rm",
    ".rmvb",
    ".ts",
    ".webm",
    ".wmv",
}


@dataclass(frozen=True)
class SeriesFilePlan:
    source_name: str
    episode_numbers: tuple[int, ...]
    target_name: str


@dataclass(frozen=True)
class SeriesPlan:
    series_name: str
    season: int
    files: tuple[SeriesFilePlan, ...]


def parse_season(value: object) -> Optional[int]:
    text = str(value or "").strip()
    match = re.fullmatch(r"(?i)(?:s|season\s*)?(\d{1,3})", text)
    if not match:
        return None
    season = int(match.group(1))
    return season if 0 <= season <= 999 else None


def parse_episode_numbers(filename: str) -> tuple[int, ...]:
    patterns = (
        r"(?i)\bS\d{1,3}[ ._-]*E(\d{1,3})(?:\s*[-~]\s*(?:S\d{1,3}[ ._-]*)?E?(\d{1,3}))?",
        r"(?i)\bEP?(?:ISODE)?[ ._-]*(\d{1,3})(?:\s*[-~]\s*(?:EP?)?(\d{1,3}))?",
        r"(?i)\b(\d{1,3})x(\d{1,3})\b",
        r"第\s*(\d{1,3})\s*[集话]",
    )
    for index, pattern in enumerate(patterns):
        match = re.search(pattern, filename)
        if not match:
            continue
        start = int(match.group(2) if index == 2 else match.group(1))
        end_group = match.group(2) if index < 2 else None
        end = int(end_group) if end_group else start
        if start <= end:
            return tuple(range(start, end + 1))
    return ()


def parse_episode_numbers_input(value: str, expected_count: int) -> Optional[list[tuple[int, ...]]]:
    text = str(value or "").strip()
    if not text:
        return None

    indexed: dict[int, tuple[int, ...]] = {}
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in lines:
        match = re.fullmatch(r"(\d+)\s*[:=]\s*(.+)", line)
        if match:
            indexed[int(match.group(1)) - 1] = parse_episode_token(match.group(2))

    if indexed:
        values = [indexed.get(index, ()) for index in range(expected_count)]
        if len(indexed) != expected_count or any(not item for item in values):
            return None
        return values

    tokens = [item for item in re.split(r"\s*[,，]\s*", text) if item]
    if len(tokens) != expected_count:
        return None
    parsed = [parse_episode_token(token) for token in tokens]
    return parsed if all(parsed) else None


def parse_episode_token(value: str) -> tuple[int, ...]:
    text = str(value or "").strip()
    match = re.fullmatch(
        r"(?i)(?:s\d{1,3})?e(\d{1,3})(?:\s*[-~]\s*(?:e)?(\d{1,3}))?",
        text,
    )
    if not match:
        match = re.fullmatch(r"(\d{1,3})(?:\s*[-~]\s*(\d{1,3}))?", text)
    if not match:
        return ()
    start = int(match.group(1))
    end = int(match.group(2) or start)
    return tuple(range(start, end + 1)) if start <= end else ()


def normalize_series_name(value: str) -> str:
    name = re.sub(r'[\\/:"*?<>|]', " ", str(value or "")).strip()
    return re.sub(r"\s+", " ", name)


def natural_sort_key(value: str):
    return [
        (1, int(part)) if part.isdigit() else (0, part.lower())
        for part in re.split(r"(\d+)", str(value))
    ]


def infer_series_name(resource_name: str) -> str:
    stem = Path(str(resource_name)).stem
    stem = re.sub(
        r"(?i)[.\s_-]*(?:s\d{1,3}[ ._-]*e\d{1,3}(?:-?[ ._-]*e?\d{1,3})?|"
        r"\bcomplete\b|\b\d{3,4}p\b|\b(?:web-?dl|bluray|remux|x26[45]|hevc)\b).*$",
        "",
        stem,
    )
    name = stem.replace(".", " ").replace("_", " ").strip(" -")
    return normalize_series_name(name) or normalize_series_name(Path(resource_name).stem)


def episode_label(numbers: tuple[int, ...], season: int) -> str:
    if not numbers:
        return f"S{season:02d}E??"
    first = f"S{season:02d}E{numbers[0]:02d}"
    if len(numbers) == 1:
        return first
    return f"{first}-E{numbers[-1]:02d}"


def build_series_plan(
    series_name: str,
    season: int,
    filenames: Iterable[str],
    episode_numbers: Optional[Iterable[tuple[int, ...]]] = None,
) -> SeriesPlan:
    normalized_name = normalize_series_name(series_name)
    if not normalized_name:
        raise ValueError("剧集名称不能为空")
    normalized_season = parse_season(season)
    if normalized_season is None:
        raise ValueError("季度编号无效")

    video_files = sorted(
        (str(name) for name in filenames if Path(str(name)).suffix.lower() in VIDEO_EXTENSIONS),
        key=natural_sort_key,
    )
    overrides = list(episode_numbers) if episode_numbers is not None else None
    plans: list[SeriesFilePlan] = []
    for index, filename in enumerate(video_files):
        episodes = (
            overrides[index]
            if overrides is not None and index < len(overrides)
            else parse_episode_numbers(Path(filename).name)
        )
        extension = Path(filename).suffix.lower()
        target_name = (
            f"{normalized_name} - "
            f"{episode_label(tuple(episodes), normalized_season)}{extension}"
        )
        plans.append(
            SeriesFilePlan(
                source_name=filename,
                episode_numbers=tuple(episodes),
                target_name=target_name,
            )
        )
    return SeriesPlan(
        series_name=normalized_name,
        season=normalized_season,
        files=tuple(plans),
    )


def list_video_files(client, path: str) -> list[str]:
    root_info = client.get_file_info(path)
    if not root_info or not client.is_directory(path):
        return [Path(path).name]

    found: list[str] = []

    def walk(current_path: str, directory_info: dict) -> None:
        items = client.get_file_list(
            {
                "cid": directory_info["file_id"],
                "limit": 1000,
                "show_dir": 1,
            }
        ) or []
        for item in items:
            name = str(item.get("fn") or item.get("file_name") or "")
            if not name:
                continue
            full_path = str(Path(current_path) / name)
            file_category = str(item.get("fc", item.get("file_category", "")))
            if file_category == "0":
                child_info = client.get_file_info(full_path)
                if child_info:
                    walk(full_path, child_info)
                continue
            if Path(name).suffix.lower() in VIDEO_EXTENSIONS:
                found.append(str(Path(full_path).relative_to(path)))

    walk(path, root_info)
    return sorted(found, key=natural_sort_key)


def remove_empty_directories(client, path: str) -> list[str]:
    root_info = client.get_file_info(path)
    if not root_info or not client.is_directory(path):
        return []

    removed: list[str] = []

    def clean(current_path: str, directory_info: dict) -> bool:
        items = client.get_file_list(
            {
                "cid": directory_info["file_id"],
                "limit": 1000,
                "show_dir": 1,
            }
        ) or []
        for item in items:
            file_category = str(item.get("fc", item.get("file_category", "")))
            if file_category != "0":
                continue
            name = str(item.get("fn") or item.get("file_name") or "")
            if not name:
                continue
            child_path = str(Path(current_path) / name)
            child_info = client.get_file_info(child_path)
            if child_info:
                clean(child_path, child_info)

        remaining = client.get_file_list(
            {
                "cid": directory_info["file_id"],
                "limit": 1000,
                "show_dir": 1,
            }
        ) or []
        if remaining:
            return False
        if client.delete_single_file(current_path):
            removed.append(current_path)
            return True
        return False

    clean(path, root_info)
    return removed


def organize_series(client, source_path: str, save_path: str, plan: SeriesPlan) -> dict:
    unresolved = [item.source_name for item in plan.files if not item.episode_numbers]
    if unresolved:
        raise ValueError(f"仍有文件未识别集数: {', '.join(unresolved)}")

    show_path = str(Path(save_path) / plan.series_name)
    season_path = str(Path(show_path) / f"Season {plan.season:02d}")
    if not client.create_dir_recursive(season_path):
        raise RuntimeError(f"创建季度目录失败: {season_path}")

    created: list[str] = []
    skipped: list[str] = []
    for item in plan.files:
        source_file = str(Path(source_path) / item.source_name)
        target_file = str(Path(season_path) / item.target_name)
        if client.get_file_info(target_file):
            skipped.append(item.target_name)
            continue

        renamed_source = str(Path(source_file).parent / item.target_name)
        if source_file != renamed_source and not client.rename(source_file, item.target_name):
            raise RuntimeError(f"文件重命名失败: {item.source_name}")
        if not client.move_file(renamed_source, season_path):
            raise RuntimeError(f"文件移动失败: {item.target_name}")
        created.append(item.target_name)

    removed_directories = remove_empty_directories(client, source_path)
    return {
        "show_path": show_path,
        "season_path": season_path,
        "created": created,
        "skipped": skipped,
        "removed_directories": removed_directories,
    }
