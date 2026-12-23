"""SQLite cache for daily candles."""

import json
import sqlite3
from pathlib import Path

import pandas as pd

COLUMNS = ["open", "high", "low", "close", "volume"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS bars (
    symbol TEXT NOT NULL,
    date   TEXT NOT NULL,
    open   REAL NOT NULL,
    high   REAL NOT NULL,
    low    REAL NOT NULL,
    close  REAL NOT NULL,
    volume REAL,
    PRIMARY KEY (symbol, date)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS counts (
    as_of          TEXT NOT NULL,
    symbol         TEXT NOT NULL,
    slot           TEXT NOT NULL,
    params_version INTEGER NOT NULL,
    degree         TEXT NOT NULL,
    kind           TEXT NOT NULL,
    direction      INTEGER NOT NULL,
    stage          TEXT NOT NULL,
    bias           TEXT NOT NULL,
    close          REAL NOT NULL,
    invalidation   REAL NOT NULL,
    target         REAL,
    score          REAL NOT NULL,
    potential      REAL,
    risk           REAL,
    horizon_days   INTEGER NOT NULL,
    components     TEXT NOT NULL,
    points         TEXT NOT NULL,
    PRIMARY KEY (as_of, symbol, slot)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS fundamentals (
    symbol  TEXT PRIMARY KEY,
    fetched TEXT NOT NULL,
    data    TEXT NOT NULL
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS comments (
    symbol TEXT PRIMARY KEY,
    day    TEXT NOT NULL,
    text   TEXT NOT NULL
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS signals (
    symbol TEXT NOT NULL,
    kind   TEXT NOT NULL,
    seen   TEXT NOT NULL,
    PRIMARY KEY (symbol, kind)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS live_signals (
    as_of          TEXT NOT NULL,
    symbol         TEXT NOT NULL,
    params_version INTEGER NOT NULL,
    data           TEXT NOT NULL,
    PRIMARY KEY (as_of, symbol, params_version)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS market_briefs (
    day  TEXT PRIMARY KEY,
    text TEXT NOT NULL
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS outlooks (
    day  TEXT PRIMARY KEY,
    data TEXT NOT NULL
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS quotes (
    symbol TEXT PRIMARY KEY,
    price  REAL NOT NULL,
    at     TEXT NOT NULL
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS versions (
    version   INTEGER PRIMARY KEY,
    created   TEXT NOT NULL,
    reference INTEGER NOT NULL,
    weights   TEXT NOT NULL,
    report    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_depots (
    name    TEXT PRIMARY KEY,
    label   TEXT NOT NULL,
    capital REAL NOT NULL,
    started TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_trades (
    id              INTEGER PRIMARY KEY,
    depot           TEXT NOT NULL,
    symbol          TEXT NOT NULL,
    side            TEXT NOT NULL,
    kind            TEXT NOT NULL,
    price           REAL,
    quantity        REAL NOT NULL,
    stop_loss       REAL,
    take_profit     REAL,
    valid_until     TEXT,
    max_bars        INTEGER,
    placed          TEXT NOT NULL,
    start           TEXT NOT NULL,
    checked         TEXT NOT NULL,
    status          TEXT NOT NULL,
    entry_date      TEXT,
    entry_price     REAL,
    entry_fx        REAL,
    exit_date       TEXT,
    exit_price      REAL,
    exit_fx         REAL,
    exit_reason     TEXT,
    close_requested TEXT,
    bars_held       INTEGER NOT NULL,
    own_count       TEXT,
    scanner_count   TEXT,
    source          TEXT,
    partial_at      REAL,
    breakeven_at    REAL,
    partial_date    TEXT,
    partial_price   REAL,
    partial_fx      REAL,
    partial_quantity REAL
);
"""

# everything else can be downloaded again
BACKUP_TABLES = ("live_signals", "versions", "signals", "paper_depots", "paper_trades", "outlooks")

COUNT_FIELDS = [
    "as_of", "symbol", "slot", "params_version", "degree", "kind", "direction", "stage", "bias",
    "close", "invalidation", "target", "score", "potential", "risk", "horizon_days", "components", "points",
]

TRADE_FIELDS = [
    "id", "depot", "symbol", "side", "kind", "price", "quantity", "stop_loss", "take_profit", "valid_until", "max_bars",
    "placed", "start", "checked", "status", "entry_date", "entry_price", "entry_fx", "exit_date", "exit_price", "exit_fx",
    "exit_reason", "close_requested", "bars_held", "own_count", "scanner_count", "source",
    "partial_at", "breakeven_at", "partial_date", "partial_price", "partial_fx", "partial_quantity",
]
TRADE_JSON = ("own_count", "scanner_count")


def encode_trade(row: dict) -> dict:
    return {**row, **{key: None if row.get(key) is None else json.dumps(row[key]) for key in TRADE_JSON}}


MIGRATIONS = {"paper_trades": {  # columns added after the table was first created
    "source": "TEXT", "partial_at": "REAL", "breakeven_at": "REAL", "partial_date": "TEXT", "partial_price": "REAL",
    "partial_fx": "REAL", "partial_quantity": "REAL",
}}


class Store:
    def __init__(self, path: Path):
        self.conn = sqlite3.connect(path)
        self.conn.executescript(SCHEMA)
        for table, columns in MIGRATIONS.items():
            present = self.columns("main", table)
            for name, kind in columns.items():
                if name not in present:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def columns(self, schema: str, table: str) -> list[str]:
        return [row[1] for row in self.conn.execute(f"PRAGMA {schema}.table_info({table})")]

    def copy_tables(self, path: Path, statement: str) -> None:
        """Copies the shared columns: older backups do not know all tables and columns."""
        self.conn.execute("ATTACH DATABASE ? AS other", (str(path),))
        try:
            with self.conn:
                for table in BACKUP_TABLES:
                    shared = [name for name in self.columns("main", table) if name in self.columns("other", table)]
                    if shared:
                        self.conn.execute(statement.format(table=table, columns=", ".join(shared)))
        finally:
            self.conn.execute("DETACH DATABASE other")

    def export_to(self, path: Path) -> None:
        Store(path).close()
        self.copy_tables(path, "INSERT INTO other.{table} ({columns}) SELECT {columns} FROM main.{table}")

    def restore_from(self, path: Path) -> None:
        """Only adds what is missing: an existing as-of date is not overwritten on restore either."""
        self.copy_tables(path, "INSERT OR IGNORE INTO main.{table} ({columns}) SELECT {columns} FROM other.{table}")

    def upsert(self, symbol: str, bars: pd.DataFrame) -> None:
        rows = [
            (symbol, day.strftime("%Y-%m-%d"), *values)
            for day, values in zip(bars.index, bars[COLUMNS].itertuples(index=False, name=None))
        ]
        with self.conn:
            self.conn.executemany("INSERT OR REPLACE INTO bars VALUES (?, ?, ?, ?, ?, ?, ?)", rows)

    def replace(self, symbol: str, bars: pd.DataFrame) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM bars WHERE symbol = ?", (symbol,))
        self.upsert(symbol, bars)

    def load(self, symbol: str, since: str = "") -> pd.DataFrame:
        """Candles from `since` (YYYY-MM-DD), the whole history if not given."""
        bars = pd.read_sql_query(
            "SELECT date, open, high, low, close, volume FROM bars WHERE symbol = ? AND date >= ? ORDER BY date",
            self.conn,
            params=(symbol, since),
            parse_dates=["date"],
        )
        return bars.set_index("date")

    def load_recent(self, symbol: str, days: int) -> pd.DataFrame:
        """Candles of the last `days` calendar days before the asset's last candle."""
        row = self.conn.execute("SELECT date(MAX(date), ?) FROM bars WHERE symbol = ?", (f"-{days} days", symbol)).fetchone()
        return self.load(symbol, row[0] or "")

    def last_closes(self) -> dict[str, tuple[str, float]]:
        """Day and close of the last candle per symbol. With MAX() SQLite returns the other columns of the same row."""
        cursor = self.conn.execute("SELECT symbol, MAX(date), close FROM bars GROUP BY symbol")
        return {symbol: (day, close) for symbol, day, close in cursor}

    def bar_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM bars").fetchone()[0]

    def save_counts(self, rows: list[dict]) -> None:
        """Stores counts for later evaluation. A second run on the same day overwrites them."""
        encoded = [
            {**row, "components": json.dumps(row["components"]), "points": json.dumps(row["points"])} for row in rows
        ]
        names = ", ".join(f":{field}" for field in COUNT_FIELDS)
        with self.conn:
            self.conn.executemany(f"INSERT OR REPLACE INTO counts VALUES ({names})", encoded)

    def load_counts(self, symbol: str) -> list[dict]:
        cursor = self.conn.execute(
            f"SELECT {', '.join(COUNT_FIELDS)} FROM counts WHERE symbol = ? ORDER BY as_of, slot", (symbol,)
        )
        rows = [dict(zip(COUNT_FIELDS, values)) for values in cursor]
        return [{**row, "components": json.loads(row["components"]), "points": json.loads(row["points"])} for row in rows]

    def load_primary_counts(self, symbol: str, version: int) -> list[dict]:
        """Primary scenario per as-of date of one parameter version, oldest first."""
        cursor = self.conn.execute(
            "SELECT as_of, bias, stage FROM counts WHERE symbol = ? AND slot = 'primary' AND params_version = ? ORDER BY as_of",
            (symbol, version),
        )
        return [{"as_of": as_of, "bias": bias, "stage": stage} for as_of, bias, stage in cursor]

    def save_fundamentals(self, symbol: str, fetched: str, data: dict) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO fundamentals VALUES (?, ?, ?)", (symbol, fetched, json.dumps(data)))

    def load_fundamentals(self) -> dict[str, dict]:
        cursor = self.conn.execute("SELECT symbol, fetched, data FROM fundamentals")
        return {symbol: {"fetched": fetched, "data": json.loads(data)} for symbol, fetched, data in cursor}

    def save_comments(self, day: str, comments: dict[str, str]) -> None:
        with self.conn:
            self.conn.executemany(
                "INSERT OR REPLACE INTO comments VALUES (?, ?, ?)",
                [(symbol, day, text) for symbol, text in comments.items()],
            )

    def load_comments(self) -> dict[str, dict]:
        cursor = self.conn.execute("SELECT symbol, day, text FROM comments")
        return {symbol: {"day": day, "text": text} for symbol, day, text in cursor}

    def save_signals(self, stamp: str, keys: list[tuple[str, str]]) -> None:
        with self.conn:
            self.conn.executemany("INSERT OR REPLACE INTO signals VALUES (?, ?, ?)", [(*key, stamp) for key in keys])

    def load_signals(self) -> dict[tuple[str, str], str]:
        return {(symbol, kind): seen for symbol, kind, seen in self.conn.execute("SELECT symbol, kind, seen FROM signals")}

    def save_quotes(self, found: dict[str, tuple[float, pd.Timestamp]]) -> None:
        rows = [(symbol, price, moment.isoformat()) for symbol, (price, moment) in found.items()]
        with self.conn:
            self.conn.executemany("INSERT OR REPLACE INTO quotes VALUES (?, ?, ?)", rows)

    def load_quotes(self) -> dict[str, tuple[float, pd.Timestamp]]:
        cursor = self.conn.execute("SELECT symbol, price, at FROM quotes")
        return {symbol: (price, pd.Timestamp(at)) for symbol, price, at in cursor}

    def save_brief(self, day: str, text: str) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO market_briefs VALUES (?, ?)", (day, text))

    def load_brief(self) -> dict | None:
        row = self.conn.execute("SELECT day, text FROM market_briefs ORDER BY day DESC LIMIT 1").fetchone()
        return {"day": row[0], "text": row[1]} if row else None

    def save_outlook(self, day: str, data: dict) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO outlooks VALUES (?, ?)", (day, json.dumps(data, ensure_ascii=False)))

    def load_outlook(self) -> dict | None:
        row = self.conn.execute("SELECT day, data FROM outlooks ORDER BY day DESC LIMIT 1").fetchone()
        return {"day": row[0], **json.loads(row[1])} if row else None

    def bars_after(self, symbol: str, day: str) -> int:
        query = "SELECT COUNT(*) FROM bars WHERE symbol = ? AND date > ?"
        return self.conn.execute(query, (symbol, day)).fetchone()[0]

    def save_live(self, version: int, rows: list[dict]) -> None:
        """Once written, an as-of date stays unchanged: the forecast is fixed before the outcome."""
        # the count partly uses numpy, whose numbers and booleans json does not know
        encoded = [
            (row["as_of"], row["symbol"], version, json.dumps(row["data"], default=lambda value: value.item()))
            for row in rows
        ]
        with self.conn:
            self.conn.executemany("INSERT OR IGNORE INTO live_signals VALUES (?, ?, ?, ?)", encoded)

    def load_live(self, version: int) -> list[dict]:
        query = "SELECT as_of, symbol, data FROM live_signals WHERE params_version = ? ORDER BY symbol, as_of"
        cursor = self.conn.execute(query, (version,))
        return [{"as_of": as_of, "symbol": symbol, "data": json.loads(data)} for as_of, symbol, data in cursor]

    def live_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM live_signals").fetchone()[0]

    def save_version(self, row: dict) -> None:
        """All learned versions are kept, including those that missed the bar."""
        values = (row["version"], row["created"], row["reference"], json.dumps(row["weights"]), json.dumps(row["report"]))
        with self.conn:
            self.conn.execute("INSERT INTO versions VALUES (?, ?, ?, ?, ?)", values)

    def load_versions(self) -> list[dict]:
        cursor = self.conn.execute("SELECT version, created, reference, weights, report FROM versions ORDER BY version")
        return [
            {"version": version, "created": created, "reference": reference,
             "weights": json.loads(weights), "report": json.loads(report)}
            for version, created, reference, weights, report in cursor
        ]

    def save_depots(self, rows: list[dict]) -> None:
        with self.conn:
            self.conn.executemany("INSERT OR IGNORE INTO paper_depots VALUES (:name, :label, :capital, :started)", rows)

    def load_depots(self) -> list[dict]:
        cursor = self.conn.execute("SELECT name, label, capital, started FROM paper_depots ORDER BY rowid")
        return [dict(zip(("name", "label", "capital", "started"), values)) for values in cursor]

    def insert_trades(self, rows: list[dict]) -> None:
        names = ", ".join(f":{field}" for field in TRADE_FIELDS)
        with self.conn:
            self.conn.executemany(
                f"INSERT INTO paper_trades ({', '.join(TRADE_FIELDS)}) VALUES ({names})",
                [encode_trade({**row, "id": None}) for row in rows],
            )

    def update_trades(self, rows: list[dict]) -> None:
        changes = ", ".join(f"{field} = :{field}" for field in TRADE_FIELDS if field != "id")
        with self.conn:
            self.conn.executemany(f"UPDATE paper_trades SET {changes} WHERE id = :id", [encode_trade(row) for row in rows])

    def load_trades(self) -> list[dict]:
        cursor = self.conn.execute(f"SELECT {', '.join(TRADE_FIELDS)} FROM paper_trades ORDER BY id")
        rows = [dict(zip(TRADE_FIELDS, values)) for values in cursor]
        return [{**row, **{key: row[key] and json.loads(row[key]) for key in TRADE_JSON}} for row in rows]

    def summary(self) -> pd.DataFrame:
        return pd.read_sql_query(
            "SELECT symbol, COUNT(*) AS bars, MIN(date) AS first, MAX(date) AS last "
            "FROM bars GROUP BY symbol ORDER BY symbol",
            self.conn,
        )
