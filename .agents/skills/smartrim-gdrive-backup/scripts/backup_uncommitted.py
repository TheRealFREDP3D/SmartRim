#!/usr/bin/env python3
"""Backup uncommitted SmartRim project data.

Creates a timestamped zip of files reported by `git status --porcelain` (modified,
staged, renamed, deleted, and untracked non-ignored files by default). Optionally
uploads the zip with rclone to a configured Google Drive remote.

Safe by default: it never deletes project files, never commits, and never overwrites
an existing backup archive.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

EXCLUDED_PREFIXES = (
    ".git/",
    ".venv/",
    "backups/",
    "runtime/",
    "__pycache__/",
    ".pytest_cache/",
    ".ruff_cache/",
    ".mypy_cache/",
)


def repo_root() -> Path:
    proc = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "not a git repository")
    return Path(proc.stdout.strip())


def git_status(root: Path, include_untracked: bool) -> list[dict]:
    cmd = ["git", "status", "--porcelain=v1", "-z"]
    if not include_untracked:
        cmd.append("-uno")
    proc = subprocess.run(cmd, cwd=root, capture_output=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", errors="ignore").strip() or "git status failed")
    entries = proc.stdout.decode("utf-8", errors="surrogateescape").split("\0")
    items = []
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if not entry:
            continue
        status = entry[:2]
        path = entry[3:] if len(entry) > 3 else ""
        # Renames/copies have a second path entry
        if (status[0] in "RC" or status[1] in "RC") and i < len(entries):
            _old = path
            path = entries[i]
            i += 1
        path = path.replace("\\", "/")
        if not path:
            continue
        if any(path == p.rstrip("/") or path.startswith(p) for p in EXCLUDED_PREFIXES):
            continue
        items.append({"status": status, "path": path, "exists": (root / path).exists()})
    # de-dupe while preserving order
    seen = set()
    deduped = []
    for item in items:
        key = (item["status"], item["path"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def create_backup(root: Path, items: list[dict], output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    archive = output_dir / f"smartrim-uncommitted-{stamp}.zip"
    manifest_path = output_dir / f"smartrim-uncommitted-{stamp}.manifest.json"
    if archive.exists() or manifest_path.exists():
        raise FileExistsError(f"Backup already exists: {archive}")

    manifest = {
        "created_at": datetime.now(UTC).isoformat(),
        "repo_root": str(root),
        "archive": str(archive),
        "file_count": 0,
        "items": items,
    }

    seen_arcnames: set[str] = set()
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as zf:
        for item in items:
            rel = item["path"]
            src = root / rel
            if rel in seen_arcnames:
                print(f"Warning: duplicate backup path skipped: {rel}", file=sys.stderr)
                continue
            seen_arcnames.add(rel)
            zf.writestr(
                "MANIFEST_ENTRY/" + rel.replace("/", "__") + ".json",
                json.dumps(item, ensure_ascii=False, indent=2),
            )
            if item["exists"] and src.is_file():
                zf.write(src, arcname=rel)
                manifest["file_count"] += 1
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return archive, manifest_path


def rclone_upload(archive: Path, remote: str) -> None:
    exe = shutil.which("rclone")
    if not exe:
        raise RuntimeError("rclone not found in PATH. Install rclone and configure a Google Drive remote.")
    proc = subprocess.run([exe, "copy", str(archive), remote], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or "rclone copy failed")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default="backups", help="Directory for backup zip/manifest (default: backups)")
    parser.add_argument("--remote", default=None, help="Optional rclone destination, e.g. gdrive:SmartRimBackups")
    parser.add_argument("--no-untracked", action="store_true", help="Exclude untracked files")
    parser.add_argument("--dry-run", action="store_true", help="List files that would be backed up")
    args = parser.parse_args(argv)

    root = repo_root()
    items = git_status(root, include_untracked=not args.no_untracked)
    if not items:
        print("No uncommitted files to back up.")
        return 0

    print(f"Uncommitted files: {len(items)}")
    for item in items:
        mark = item["status"].strip() or item["status"]
        print(f" {mark:>2} {item['path']}")

    if args.dry_run:
        return 0

    output_dir = (root / args.output_dir).resolve() if not os.path.isabs(args.output_dir) else Path(args.output_dir)
    archive, manifest_path = create_backup(root, items, output_dir)
    print(f"Backup created: {archive}")
    print(f"Manifest: {manifest_path}")

    if args.remote:
        try:
            rclone_upload(archive, args.remote)
            manifest_name = manifest_path.name
            exe = shutil.which("rclone")
            if exe:
                proc = subprocess.run([exe, "copy", str(manifest_path), args.remote], capture_output=True, text=True, check=False)
                if proc.returncode != 0:
                    print(f"Warning: archive uploaded but manifest upload failed: {proc.stderr.strip() or proc.stdout.strip()}", file=sys.stderr)
                else:
                    print(f"Uploaded to rclone remote: {args.remote} ({archive.name}, {manifest_name})")
        except RuntimeError as e:
            print(f"Upload failed: {e}", file=sys.stderr)
            print(f"Local backup is still available: {archive}", file=sys.stderr)
            return 1
    else:
        print("No --remote provided; backup is local only. Configure rclone and pass --remote gdrive:<path> to upload.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
