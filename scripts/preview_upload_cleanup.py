"""Read-only upload inventory. No deletion mode or scheduled task is provided."""
import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path, PurePosixPath
import re
import runpy
import stat
import time
from urllib.parse import unquote, urlsplit


MANAGED_FOLDERS = ("uploads", "results", "maldi_uploads")
REFERENCE_COLUMNS = {
    "detect_task": ("image_path", "result_image_path"),
    "strain": ("main_image", "fingerprint_image", "gram_stain_image"),
    "strain_growth_cycle": ("image_path",),
    "knowledge_batch_image": ("storage_path", "thumbnail_path", "source_relative_path"),
}
_GENERATED_NAME = re.compile(
    r"(?:upload_|maldi_\d{8}_\d{6}_upload_)([0-9a-f]{12})"
    r"(?:_classified)?\.(?:jpg|jpeg|png|bmp|webp)$", re.IGNORECASE,
)


def collect_references(engine):
    """Read only known persisted image-path columns, without creating an app or tables."""
    from sqlalchemy import inspect, text

    references, sources = set(), []
    with engine.connect() as connection:
        inspector = inspect(connection)
        tables = set(inspector.get_table_names())
        for table, expected in REFERENCE_COLUMNS.items():
            if table not in tables:
                continue
            available = {column["name"] for column in inspector.get_columns(table)}
            columns = [name for name in expected if name in available]
            if not columns:
                continue
            sources.extend(f"{table}.{name}" for name in columns)
            quoted_columns = ", ".join(f"`{name}`" for name in columns)
            rows = connection.execution_options(stream_results=True).execute(
                text(f"SELECT {quoted_columns} FROM `{table}`")
            )
            for row in rows:
                references.update(value for value in row if isinstance(value, str) and value.strip())
    return references, sources


def _reference_basename(value):
    normalized = value.replace("\\", "/")
    if normalized.startswith(("http://", "https://", "//")):
        normalized = urlsplit(normalized).path
    return PurePosixPath(unquote(normalized.split("?", 1)[0].split("#", 1)[0])).name.casefold()


def _is_link(metadata):
    return (stat.S_ISLNK(metadata.st_mode)
            or bool(getattr(metadata, "st_file_attributes", 0)
                    & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)))


def preview_files(static_root, references, older_than_days=None, now=None):
    """Preview groups only; keep referenced pairs, legacy assets, links, and recent files."""
    if older_than_days is not None and older_than_days < 1:
        raise ValueError("保留天数必须为正整数；未指定时不会产生清理候选。")
    root = Path(static_root).absolute()
    now = time.time() if now is None else now
    cutoff = None if older_than_days is None else now - older_than_days * 86400
    protected_names = {_reference_basename(value) for value in references}
    protected_ids = {match.group(1).casefold() for name in protected_names
                     if (match := _GENERATED_NAME.fullmatch(name))}
    files, groups, errors, skipped = [], defaultdict(list), [], []
    for folder_name in MANAGED_FOLDERS:
        folder = root / folder_name
        if not folder.exists():
            continue
        try:
            if _is_link(os.lstat(folder)):
                skipped.append({"path": str(folder), "reason": "linked_directory"})
                continue
            for path in folder.iterdir():
                metadata = os.lstat(path)
                if _is_link(metadata) or not stat.S_ISREG(metadata.st_mode):
                    skipped.append({"path": str(path), "reason": "link_or_directory"})
                    continue
                match = _GENERATED_NAME.fullmatch(path.name)
                item = {"path": str(path), "bytes": metadata.st_size, "modified_at": metadata.st_mtime}
                if path.name.casefold() in protected_names:
                    item["reason"] = "referenced"
                elif match is None:
                    item["reason"] = "legacy_or_manual_asset"
                else:
                    groups[match.group(1).casefold()].append(item)
                files.append(item)
        except OSError as error:
            errors.append({"path": str(folder), "error_type": type(error).__name__})
    for identifier, members in groups.items():
        if identifier in protected_ids:
            reason = "referenced_group"
        elif errors:
            reason = "scan_incomplete"
        elif cutoff is None:
            reason = "retention_not_configured"
        elif any(member["modified_at"] >= cutoff for member in members):
            reason = "recent_group"
        else:
            reason = "review_candidate"
        for member in members:
            member["reason"] = reason
    counts = Counter(item["reason"] for item in files)
    return {"mode": "dry-run", "deletion_supported": False, "retention_days": older_than_days,
            "static_root": str(root), "files_scanned": len(files), "counts": dict(counts),
            "candidates": [item["path"] for item in files if item["reason"] == "review_candidate"],
            "candidate_bytes": sum(item["bytes"] for item in files if item["reason"] == "review_candidate"),
            "files": files, "skipped": skipped, "errors": errors,
            "excluded": ["maldi_results", "instance/private_knowledge", "nested directories"],
            "notice": "仅供人工审阅；未指定保留天数时无候选。数据库引用按已知图片字段保护，不代表批准删除。"}


def main(argv=None):
    parser = argparse.ArgumentParser(description="只读预览上传/结果文件；不会删除文件或创建定时任务。")
    parser.add_argument("--older-than-days", type=int, help="仅供预览的保留天数；默认不设策略、不产生清理候选")
    args = parser.parse_args(argv)
    if args.older_than_days is not None and args.older_than_days < 1:
        parser.error("--older-than-days must be a positive integer")
    project_root = Path(__file__).resolve().parents[1]
    engine = None
    try:
        from sqlalchemy import create_engine

        config = runpy.run_path(str(project_root / "app" / "config.py"))["Config"]
        engine = create_engine(config.SQLALCHEMY_DATABASE_URI, pool_pre_ping=True)
        references, sources = collect_references(engine)
        result = preview_files(project_root / "app" / "static", references, args.older_than_days)
        result["reference_sources"] = sources
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 1 if result["errors"] else 0
    except Exception as error:
        print(json.dumps({"mode": "dry-run", "deletion_supported": False, "candidates": [],
                          "error_type": type(error).__name__,
                          "message": "预览未完成，未产生清理候选；请检查数据库与文件读取权限。"}, ensure_ascii=True))
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
