"""Atomic publish (PRD §8.2): write ``runs/{run_id}/``, then swap the ``latest`` symlink.

1. Write every file into ``runs/.{run_id}.tmp/`` and rename it to ``runs/{run_id}/``
   (a half-written run is never visible under its real name).
2. Point a fresh symlink ``.latest.tmp`` at ``runs/{run_id}`` and ``os.replace`` it onto
   ``latest``: rename is atomic, so readers see either the old run or the new one.
3. Keep the newest ``keep`` runs (run ids sort chronologically); never delete the run
   ``latest`` points to.
"""

import os
import shutil
from collections.abc import Mapping
from pathlib import Path

RUNS = "runs"
LATEST = "latest"
DEFAULT_KEEP = 7


class AtomicPublishError(RuntimeError):
    pass


def _safe_rel(path: str) -> Path:
    rel = Path(path)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        raise AtomicPublishError(f"unsafe publish path: {path!r}")
    return rel


def _check_run_id(run_id: str) -> None:
    if not run_id or "/" in run_id or run_id.startswith(".") or run_id in (".", ".."):
        raise AtomicPublishError(f"bad run id {run_id!r}")


def latest_run(publish_dir: Path) -> str | None:
    link = publish_dir / LATEST
    if not link.is_symlink():
        return None
    return Path(os.readlink(link)).name


def write_run(publish_dir: Path, run_id: str, files: Mapping[str, str]) -> Path:
    """Write ``files`` (relative path -> text) to ``runs/{run_id}/``; returns that path."""
    _check_run_id(run_id)
    runs = publish_dir / RUNS
    runs.mkdir(parents=True, exist_ok=True)
    final = runs / run_id
    if final.exists():
        raise AtomicPublishError(f"run {run_id} is already published")
    tmp = runs / f".{run_id}.tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    try:
        for rel, text in files.items():
            target = tmp / _safe_rel(rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        os.replace(tmp, final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return final


def point_latest(publish_dir: Path, run_id: str) -> None:
    """Atomically repoint ``latest`` at ``runs/{run_id}`` (relative symlink)."""
    _check_run_id(run_id)
    if not (publish_dir / RUNS / run_id).is_dir():
        raise AtomicPublishError(f"run {run_id} does not exist")
    tmp = publish_dir / ".latest.tmp"
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    os.symlink(Path(RUNS) / run_id, tmp, target_is_directory=True)
    os.replace(tmp, publish_dir / LATEST)


def prune_runs(publish_dir: Path, keep: int = DEFAULT_KEEP) -> list[str]:
    """Delete all but the newest ``keep`` runs (and stray temp dirs); returns deleted ids."""
    if keep < 1:
        raise ValueError("keep must be >= 1")
    runs = publish_dir / RUNS
    if not runs.is_dir():
        return []
    current = latest_run(publish_dir)
    ids = sorted(p.name for p in runs.iterdir() if p.is_dir() and not p.name.startswith("."))
    doomed = [r for r in ids[:-keep] if r != current]
    for r in doomed:
        shutil.rmtree(runs / r)
    for p in runs.iterdir():
        if p.name.startswith(".") and p.name.endswith(".tmp"):
            shutil.rmtree(p, ignore_errors=True)
    return doomed


def publish(
    publish_dir: Path, run_id: str, files: Mapping[str, str], *, keep: int = DEFAULT_KEEP
) -> Path:
    """Write the run, swap ``latest``, prune old runs. Returns the run directory."""
    publish_dir.mkdir(parents=True, exist_ok=True)
    path = write_run(publish_dir, run_id, files)
    point_latest(publish_dir, run_id)
    prune_runs(publish_dir, keep)
    return path
