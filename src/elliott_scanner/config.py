"""Paths and asset universe. All paths go through pathlib so Windows and Linux behave the same."""

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
UNIVERSE_FILE = ROOT / "config" / "universe.yaml"
PARAMS_FILE = ROOT / "config" / "params.yaml"
POSITIONS_FILE = ROOT / "config" / "positions.yaml"
ENV_FILE = ROOT / ".env"


def data_dir() -> Path:
    path = Path(os.environ.get("ELLIOTT_DATA_DIR", ROOT / "data"))
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass(frozen=True)
class Asset:
    symbol: str
    name: str
    group: str
    source: str  # "yahoo" or "binance"
    section: str = ""  # section in the daily message


def load_params(path: Path = PARAMS_FILE) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_env(path: Path = ENV_FILE) -> None:
    """Reads KEY=VALUE lines. Environment variables that are already set take precedence."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, separator, value = line.partition("=")
        if separator and not key.strip().startswith("#"):
            os.environ.setdefault(key.strip(), value.strip())


def load_positions(path: Path = POSITIONS_FILE) -> list[dict]:
    if not path.exists():
        return []
    return yaml.safe_load(path.read_text(encoding="utf-8")).get("positions") or []


def load_universe(path: Path = UNIVERSE_FILE) -> list[Asset]:
    """Reads the universe. A symbol listed in several groups counts once."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    assets: dict[str, Asset] = {}
    for group, spec in raw["groups"].items():
        for entry in spec["assets"]:
            symbol = entry["symbol"]
            name = entry.get("name", symbol)
            assets.setdefault(symbol, Asset(symbol, name, group, spec["source"], spec.get("section", group)))
    return list(assets.values())
