"""Offline consistent snapshot of runtime DB and evidence. Stop all writers first."""

import argparse
import hashlib
import json
import shutil
import sqlite3
from pathlib import Path


def digest(path):
    with path.open("rb") as stream:
        hasher = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(block)
        return hasher.hexdigest()


def create(source: Path, target: Path):
    source, target = source.resolve(), target.resolve()
    if not (source / "workbench.sqlite").is_file():
        raise ValueError("Runtime database missing")
    if target == source or source in target.parents or target in source.parents:
        raise ValueError("Snapshot and runtime must be separate directories")
    if target.exists():
        raise ValueError("Snapshot destination already exists")
    target.mkdir(parents=True)
    # Caller stops writers; SQLite backup also guarantees a consistent DB image.
    with sqlite3.connect(source / "workbench.sqlite") as src:
        with sqlite3.connect(target / "workbench.sqlite") as dst:
            src.backup(dst)
    for name in ("uploads", "feedback.jsonl"):
        item = source / name
        if item.is_symlink():
            raise ValueError("Symlinks are not supported")
        if item.is_dir():
            if any(p.is_symlink() for p in item.rglob("*")):
                raise ValueError("Symlinks are not supported")
            shutil.copytree(item, target / name)
        elif item.is_file():
            shutil.copy2(item, target / name)
    manifest = {
        p.relative_to(target).as_posix(): digest(p) for p in target.rglob("*") if p.is_file()
    }
    (target / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def restore(source: Path, target: Path):
    source, target = source.resolve(), target.resolve()
    if target == source or source in target.parents or target in source.parents:
        raise ValueError("Snapshot and restore destination must be separate directories")
    if target.exists():
        raise ValueError("Restore only into a NEW directory; never overwrite live data")
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    if "workbench.sqlite" not in manifest:
        raise ValueError("Database missing from manifest")
    for name, expected in manifest.items():
        path = source / name
        if (
            Path(name).is_absolute()
            or ".." in Path(name).parts
            or source not in path.resolve().parents
            or path.is_symlink()
            or any(p.is_symlink() for p in path.parents if p != source)
            or digest(path) != expected
        ):
            raise ValueError("Invalid snapshot entry: " + name)
    with sqlite3.connect(source / "workbench.sqlite") as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Database integrity check failed")
    target.mkdir(parents=True)
    for name in manifest:
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / name, path)
    # Backups contain password hashes; sessions must not survive a restore.
    with sqlite3.connect(target / "workbench.sqlite") as db:
        for table in ("security_sessions", "security_approvals"):
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone():
                db.execute("DELETE FROM " + table)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["create", "restore"])
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--writers-stopped", action="store_true", required=True)
    args = parser.parse_args()
    (create if args.action == "create" else restore)(args.source, args.target)
    print("Verified snapshot operation completed")


if __name__ == "__main__":
    main()
