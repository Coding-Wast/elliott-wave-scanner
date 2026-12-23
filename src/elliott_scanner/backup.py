"""Backs up what cannot be downloaded again: frozen as-of dates, learned versions and reported signals.

Prices and fundamentals can be fetched from the sources at any time. A backup therefore stays small, even if it goes
into a cloud folder twice a day.
"""

import os
from datetime import date
from pathlib import Path

from .store import Store

KEEP = 14
PATTERN = "elliott_*.sqlite"


def folder() -> Path:
    """Without a target outside the project there is no backup: a copy on the same disk only pretends to be one."""
    explicit = os.environ.get("ELLIOTT_BACKUP_DIR")
    cloud = os.environ.get("OneDrive")
    if not explicit and not cloud:
        raise RuntimeError("No backup folder: set ELLIOTT_BACKUP_DIR in .env")
    return Path(explicit) if explicit else Path(cloud) / "Elliott-Wave-Scanner-Backup"


def write(store: Store, target_dir: Path, day: date) -> Path:
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"elliott_{day:%Y-%m-%d}.sqlite"
    partial = target.with_suffix(".tmp")  # the old backup stays until the new one is complete
    partial.unlink(missing_ok=True)
    store.export_to(partial)
    partial.replace(target)
    for old in sorted(target_dir.glob(PATTERN))[:-KEEP]:
        old.unlink()
    return target


def latest(target_dir: Path) -> Path | None:
    found = sorted(target_dir.glob(PATTERN))
    return found[-1] if found else None
