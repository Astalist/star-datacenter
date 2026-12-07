"""Safe group-folder scanning, deterministic ordering, and shared media claims."""
from __future__ import annotations

import fnmatch
import re
from datetime import datetime
from pathlib import Path


TASK_ID = re.compile(r"(?<!\d)(\d{18,20})(?!\d)")
CALENDAR_TIME = re.compile(r"(?<!\d)(20\d{6}_\d{6}|20\d{2}-\d{2}-\d{2}-\d{6})(?!\d)")
EXPORT_TIME = re.compile(r"(?<!\d)(\d{13})(?!\d)")
EPISODE = re.compile(r"(?:_|\s)(\d{1,4})$|第\s*(\d+)\s*[集话]")
BRACKETED_DRAMA = re.compile(r"《([^》]+)》")


def parse_media(path: Path) -> dict:
    stem = path.stem
    task = TASK_ID.search(stem)
    if not task:
        raise ValueError("文件名中缺少 18–20 位任务 ID")

    drama_part = re.sub(r"\s*\(\d+\)\s*$", "", stem[:task.start()].rstrip("- _")).strip()
    calendar = CALENDAR_TIME.search(stem)
    export = EXPORT_TIME.search(stem[calendar.end():] if calendar else stem[task.end():])
    export_timestamp = export.group(1) if export else ""
    if calendar:
        raw_time = calendar.group(1)
        coordinates = raw_time.replace("-", "")
        if raw_time.count("-") == 3:
            year, month, day, clock = raw_time.split("-")
            coordinates = f"{year}{month}{day}_{clock}"
        suffix = stem[calendar.end():]
    elif export_timestamp:
        try:
            coordinates = datetime.fromtimestamp(int(export_timestamp) / 1000).strftime("%Y%m%d_%H%M%S")
        except (OSError, OverflowError, ValueError) as error:
            raise ValueError("文件名中的 13 位导出时间无效") from error
        suffix = stem[task.end():]
    else:
        raise ValueError("文件名中缺少时间坐标")

    try:
        datetime.strptime(coordinates, "%Y%m%d_%H%M%S")
    except ValueError as error:
        raise ValueError(f"文件名中的时间坐标无效：{coordinates}") from error

    episode_text = suffix
    if export:
        start = calendar.end() + export.start() if calendar else task.end() + export.start()
        end = calendar.end() + export.end() if calendar else task.end() + export.end()
        episode_text = stem[(calendar.end() if calendar else task.end()):start] + stem[end:]
    episode_match = EPISODE.search(episode_text)
    episode = (episode_match.group(1) or episode_match.group(2)) if episode_match else ""

    bracketed = set(BRACKETED_DRAMA.findall(drama_part))
    if len(bracketed) > 1:
        raise ValueError("文件名中包含多个不同的剧名")
    drama = next(iter(bracketed), drama_part).strip()
    if not drama:
        raise ValueError("任务 ID 前缺少剧名")

    return {"task_id": task.group(1), "coordinates": coordinates, "episode": episode,
            "export_timestamp": export_timestamp, "drama": drama}


def scan_group(folder: Path, patterns: str, recursive: bool) -> tuple[list[dict], list[dict]]:
    root = folder.resolve(strict=True)
    masks = [pattern.strip().casefold() for pattern in patterns.split(",") if pattern.strip()]
    candidates = root.rglob("*") if recursive else root.iterdir()
    media, rejected = [], []
    for path in candidates:
        if not path.is_file() or not any(fnmatch.fnmatchcase(path.name.casefold(), mask) for mask in masks):
            continue
        try:
            actual = path.resolve(strict=True)
            if not actual.is_relative_to(root):
                raise ValueError("素材路径越出分组取片目录")
            identity = parse_media(actual)
            stat = actual.stat()
            if stat.st_size <= 1_048_576:
                raise ValueError(f"文件过小（{stat.st_size} 字节）")
            identity.update(path=actual, relative=actual.relative_to(root).as_posix(),
                            size=stat.st_size, mtime=stat.st_mtime)
            media.append(identity)
        except (OSError, ValueError) as error:
            rejected.append({"name": path.name, "reason": str(error)})
    media.sort(key=lambda item: (item["coordinates"], item["mtime"], item["relative"].casefold()),
               reverse=True)
    return media, rejected

