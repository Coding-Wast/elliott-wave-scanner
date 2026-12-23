"""Local dashboard: FastAPI serves prices and counts as JSON, the interface lives in static/.

Without settings the server binds to localhost only. In the home network it requires a password (access.py). In both
cases it checks the Host header so that no foreign website can read along via DNS rebinding. The dashboard never
hangs open on the internet: no port forwarding on the router.
"""

import logging
import os
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import date, datetime
from pathlib import Path
from urllib.parse import parse_qs

import pandas as pd
from fastapi import Body, FastAPI, HTTPException, Header, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import access, chart, comment, compare, fetch, fundamentals, market, outlook, paper, quotes, report, reporting, scan, timing, verdict
from .bot import find_asset
from .config import ROOT, Asset, data_dir
from .pivots import resample_weekly
from .store import Store
from .zones import trade_zone

STATIC_DIR = Path(__file__).parent / "static"
TOP_PER_SIDE = 20
SPARK_POINTS = 90
WATCH_SECONDS = 300
CHART_YEARS = 5  # weekly chart in the outlook if there is no count

log = logging.getLogger(__name__)


class Scanner:
    """Holds the last count in memory. A scan takes about half a minute and runs in the background."""

    def __init__(self, assets: list[Asset], params: dict, database: Path):
        self.assets = assets
        self.params = params
        self.database = database
        self.analyses: dict[str, scan.Analysis] = {}
        self.facts: outlook.Facts | None = None
        self.step: str | None = None
        self.error: str | None = None
        self.bars_seen: int | None = None
        self.lock = threading.Lock()
        self.evaluation: tuple[tuple, dict] | None = None
        self.trend_cache: tuple[int, list] | None = None

    def start(self, load_prices: bool) -> bool:
        """Starts a run. False if one is already running."""
        with self.lock:
            if self.step:
                return False
            self.step = "Loading prices" if load_prices else "Counting"
            self.error = None
        threading.Thread(target=self.run, args=(load_prices,), daemon=True).start()
        return True

    def run(self, load_prices: bool) -> None:
        store = Store(self.database)  # SQLite connections are only valid in their own thread
        try:
            if load_prices:
                fetch.update_all(store, [*self.assets, *paper.FX_ASSETS, *outlook.MACRO_ASSETS])
                quotes.update(store, self.assets)
                paper.process(store)
                self.step = "Counting"
            self.bars_seen = store.bar_count()
            analyses = scan.scan_assets(store, self.assets, self.params)
            self.analyses = {analysis.symbol: analysis for analysis in analyses}
            self.look_ahead(store)
        except Exception as error:  # the server keeps running, the interface shows the error
            log.exception("Run failed")
            self.error = str(error)
        finally:
            store.close()
            self.step = None

    def look_ahead(self, store: Store) -> None:
        """Verdicts and trends for the outlook. If they fail, the scanner's count still stands."""
        self.step = "Computing outlook"
        try:
            self.facts = outlook.collect(store, self.assets, self.params)
        except Exception as error:
            log.exception("Outlook failed")
            self.error = f"Outlook: {error}"

    def rescan_if_changed(self) -> None:
        """Recounts if another process wrote prices, for example the scheduled daily run."""
        store = Store(self.database)
        try:
            count = store.bar_count()
        finally:
            store.close()
        if self.bars_seen is not None and count != self.bars_seen:
            self.start(load_prices=False)

    def watch(self) -> None:
        while True:
            time.sleep(WATCH_SECONDS)
            try:
                self.rescan_if_changed()
            except sqlite3.Error as error:
                log.warning("Check for new prices failed: %s", error)

    def status(self) -> dict:
        return {"step": self.step, "error": self.error}

    def readings(self, store: Store) -> list:
        """Trend and strength of all assets for the portfolio. Reading all prices takes seconds, so only with new prices."""
        key = store.bar_count()
        if self.trend_cache is None or self.trend_cache[0] != key:
            self.trend_cache = key, paper.readings(store, self.assets)
        return self.trend_cache[1]

    def report(self) -> dict:
        """The evaluation replays all as-of dates. It is only recalculated when new data exists."""
        store = Store(self.database)
        try:
            key = (store.bar_count(), store.live_count(), len(store.load_versions()))
            if self.evaluation is None or self.evaluation[0] != key:
                self.evaluation = key, reporting.overview(store, self.params, self.database.parent / "backtest.csv")
            return self.evaluation[1]
        finally:
            store.close()


def day_span(days: list[pd.Timestamp]) -> str:
    first, last = min(days), max(days)
    return f"{last:%Y-%m-%d}" if first == last else f"{first:%Y-%m-%d} to {last:%Y-%m-%d}"


def stand_text(assets: list[Asset], analyses: dict[str, scan.Analysis]) -> str | None:
    """Crypto also trades at weekends. A single date would otherwise suggest a too recent state of the exchanges."""
    groups = {"Exchanges": [], "Crypto": []}
    for asset in assets:
        if asset.symbol in analyses:
            groups["Crypto" if asset.source == "binance" else "Exchanges"].append(analyses[asset.symbol].as_of)
    return " · ".join(f"{name} {day_span(days)}" for name, days in groups.items() if days) or None


def spark_view(analysis: scan.Analysis, bars: pd.DataFrame) -> dict:
    """Price history for the mini chart. Thinned from the back so that the last price is always included."""
    closes = chart.recent_closes(bars, analysis.primary)
    sampled = closes.iloc[::-max(1, len(closes) // SPARK_POINTS)].iloc[::-1]
    return {
        "closes": sampled.tolist(),
        "entry": trade_zone(analysis.primary.count, analysis.close).entry,
        "since": f"{sampled.index[0]:%Y-%m-%d}",
        "change": report.percent(sampled.iloc[-1] / sampled.iloc[0] - 1, signed=True),
    }


def row_view(analysis: scan.Analysis, name: str, bars: pd.DataFrame, note: dict | None, params: dict) -> dict:
    setup = analysis.primary
    zone = trade_zone(setup.count, analysis.close)
    return {
        "symbol": analysis.symbol,
        "name": name,
        "close": report.number(analysis.close),
        "asOf": f"{analysis.as_of:%Y-%m-%d}",
        "wave": report.wave_text(setup),
        "score": round(setup.count.score),
        "potential": report.percent(setup.potential),
        "risk": report.percent(setup.risk),
        "timing": timing.short_text(timing.estimate(setup, bars, params)),
        "zone": zone.position(analysis.close),
        "open": zone.is_open(analysis.close),
        "spark": spark_view(analysis, bars),
        "basis": (note or {}).get("rating", "-"),
    }


def signal_rows(found: list[report.Signal], kind: str, names: dict[str, str]) -> list[dict]:
    """All active signals of one kind. The message shows only the new ones and only the first per section."""
    chosen = sorted(report.of_kind(found, kind), key=lambda signal: signal.order)
    return [
        {"symbol": s.symbol, "name": names[s.symbol], "close": report.number(s.close), "text": s.text}
        for s in chosen
    ]


def position_view(position: report.Position, analysis: scan.Analysis | None) -> dict:
    if analysis is None:
        return {"symbol": position.symbol, "gain": None, "wave": None, "warnings": ["no count"]}
    return {
        "symbol": position.symbol,
        "close": report.number(analysis.close),
        "gain": report.percent(analysis.close / position.entry - 1, signed=True),
        "wave": report.wave_text(analysis.primary),
        "warnings": report.warnings_for(analysis),
    }


def snap_points(setup: scan.Setup, frame: pd.DataFrame) -> list[dict]:
    """Puts the wave points on the candles of the shown timeframe. Two points on one candle become one."""
    points: dict[str, dict] = {}
    for label, point in zip(setup.count.labels, setup.count.points):
        nearest = frame.index[frame.index.get_indexer([point.date], method="nearest")[0]]
        day = nearest.strftime("%Y-%m-%d")
        points[day] = {"time": day, "label": label, "price": point.price, "kind": point.kind}
    return list(points.values())


def scenario_view(title: str, setup: scan.Setup, frame: pd.DataFrame, bars: pd.DataFrame, params: dict) -> dict:
    count = setup.count
    zone = trade_zone(count, setup.close)
    return {
        "title": title,
        "text": report.wave_text(setup),
        "score": round(count.score),
        "bias": count.bias,
        "invalidation": count.invalidation,
        "targets": list(count.targets),
        "potential": None if setup.potential is None else report.percent(setup.potential),
        "risk": None if setup.risk is None else report.percent(setup.risk),
        "horizonDays": count.horizon_days,
        "timing": timing.text(timing.estimate(setup, bars, params)),
        "points": snap_points(setup, frame),
        "proposal": paper.proposal(setup),
        "zone": {
            "side": zone.side,
            "entry": zone.entry,
            "stop": zone.stop,
            "exit": zone.exit,
            "exitState": report.exit_text(zone, setup.close),
            "position": zone.position(setup.close),
            "text": report.zone_text(zone, setup.close),
        },
    }


def hint_text(item: verdict.Verdict) -> str:
    """Which weekly close changes the verdict. The level moves with the 200 day average."""
    side = item.primary.count.bias if item.primary else None
    if side not in ("long", "short"):
        return "The count has to show a direction first."
    if item.flip is None:
        return "Not enough history for the trend yet."
    level = f"{'above' if side == 'long' else 'below'} {report.number(item.flip)}"
    if item.verdict == side:
        return f"{report.SIDE_NAMES[side]} as long as the weekly close stays {level} (as of {item.as_of:%Y-%m-%d})."
    return f"{report.SIDE_NAMES[side]} on a weekly close {level} (as of {item.as_of:%Y-%m-%d})."


def market_view(item: verdict.Verdict, bars: pd.DataFrame) -> dict:
    """One market in the outlook, with weekly candles from a year before the first wave point."""
    setup = item.primary
    first = setup.count.points[0].date - pd.DateOffset(years=1) if setup else bars.index[-1] - pd.DateOffset(years=CHART_YEARS)
    frame = resample_weekly(bars[bars.index >= first])
    return {
        "symbol": item.symbol,
        "name": item.name,
        "verdict": item.verdict,
        "label": verdict.LABELS[item.verdict],
        "trend": outlook.TREND_NAMES[item.trend],
        "wave": outlook.wave_line(setup) if setup else None,
        "close": report.number(item.close),
        "closeDay": f"{item.close_day:%Y-%m-%d}",
        "asOf": f"{item.as_of:%Y-%m-%d}",
        "hint": hint_text(item),
        "invalidation": setup.count.invalidation if setup else None,
        "broken": item.broken,
        "bars": [
            {"time": day.strftime("%Y-%m-%d"), "open": o, "high": h, "low": l, "close": c}
            for day, o, h, l, c in frame[["open", "high", "low", "close"]].itertuples(name=None)
        ],
        "points": snap_points(setup, frame) if setup else [],
    }


def facts_view(facts: outlook.Facts) -> dict:
    """The tables of the outlook, ready formatted."""
    def share(value: float | None) -> str | None:
        return None if value is None else report.percent(value, signed=True)

    def moved(row: dict, key: str) -> str | None:
        return None if row[key] is None else outlook.amount(row[key], row["unit"]).replace("percentage points", "pp")

    return {
        "trends": [[row["name"], *(share(row[key]) for key in ("m1", "m3", "m12", "average", "high"))] for row in facts.trends],
        "breadth": [[row["section"], f"{row['now']:.0%}", f"{row['month_ago']:.0%}", row["n"]] for row in facts.breadth],
        "macro": [[row["name"], outlook.level(row), moved(row, "m1"), moved(row, "m12")] for row in facts.macro],
    }


class DailyRun:
    """Starts `elliott daily` as its own process, just like the task scheduler, with output in daily.log.

    A separate process keeps the server free and takes the same path as the scheduled run, Telegram included.
    """

    def __init__(self, log_file: Path, command: list[str] | None = None):
        self.log_file = log_file
        self.command = command or [sys.executable, "-m", "elliott_scanner.cli", "daily"]
        self.process: subprocess.Popen | None = None
        self.started: datetime | None = None
        self.lock = threading.Lock()

    def start(self) -> bool:
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                return False
            self.started = datetime.now()
            with self.log_file.open("a", encoding="utf-8") as handle:
                handle.write(f"=== {self.started:%Y-%m-%d %H:%M:%S} Dashboard\n")
            output = self.log_file.open("a", encoding="utf-8")
            try:
                self.process = subprocess.Popen(
                    self.command, cwd=ROOT, stdout=output, stderr=subprocess.STDOUT,
                    env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            finally:
                output.close()  # the process has its own copy
            return True

    def status(self) -> dict:
        if self.process is None:
            return {"state": None}
        code = self.process.poll()
        state = "running" if code is None else "done" if code == 0 else "failed"
        return {"state": state, "started": f"{self.started:%H:%M}", "log": str(self.log_file)}


def versioned_index() -> str:
    """Appends the state of the files to their address. A browser with an old cache has to reload them then."""
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    for name in ("app.js", "style.css"):
        stamp = int((STATIC_DIR / name).stat().st_mtime)
        html = html.replace(f"/static/{name}\"", f"/static/{name}?v={stamp}\"")
    return html


LOGIN_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Elliott Wave Scanner: Sign in</title>
<style>
:root { color-scheme: light dark; --page: #f4f4f1; --surface: #fcfcfb; --line: #e2e1dc; --text: #0b0b0b; --muted: #52514e;
  --accent: #2a78d6; --bad: #c43a39; }
@media (prefers-color-scheme: dark) { :root { --page: #111110; --surface: #1a1a19; --line: #33332f; --text: #f0efec;
  --muted: #c3c2b7; --accent: #3987e5; --bad: #e66767; } }
body { margin: 0; min-height: 100vh; display: grid; place-items: center; background: var(--page); color: var(--text);
  font: 15px/1.45 system-ui, "Segoe UI", Roboto, sans-serif; }
form { width: min(340px, calc(100vw - 32px)); padding: 24px; background: var(--surface); border: 1px solid var(--line);
  border-radius: 8px; display: grid; gap: 12px; }
h1 { margin: 0; font-size: 18px; } p { margin: 0; color: var(--muted); font-size: 14px; } .bad { color: var(--bad); }
input, button { font: inherit; padding: 8px 10px; border-radius: 6px; border: 1px solid var(--line); }
input { background: var(--page); color: var(--text); }
button { background: var(--accent); border-color: var(--accent); color: #fff; cursor: pointer; }
</style></head>
<body><form method="post" action="/login">
<h1>Elliott Wave Scanner</h1>
<p class="{css}">{message}</p>
<input type="password" name="password" autocomplete="current-password" aria-label="Password" required autofocus>
<button type="submit">Sign in</button>
</form></body></html>"""


def login_page(message: str = "Please sign in with the password.", bad: bool = False, status: int = 200) -> HTMLResponse:
    return HTMLResponse(LOGIN_PAGE.replace("{css}", "bad" if bad else "").replace("{message}", message), status_code=status)


def create_app(
    scanner: Scanner,
    positions: list[report.Position],
    daily: DailyRun | None = None,
    settings: access.Settings | None = None,
) -> FastAPI:
    app = FastAPI(title="Elliott Wave Scanner", docs_url=None, redoc_url=None, openapi_url=None)
    daily = daily or DailyRun(data_dir() / "daily.log")
    settings = settings or access.Settings()
    sessions, lockout = access.Sessions(), access.Lockout()
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    assets = scanner.assets
    names = {asset.symbol: asset.name for asset in assets}

    @app.middleware("http")
    async def fresh_files(request, call_next):
        """Without this header the browser sometimes takes the old app.js from its cache after an update."""
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-cache"
        return response

    if settings.protected:

        @app.middleware("http")
        async def require_login(request: Request, call_next):
            if request.url.path == "/login" or sessions.valid(request.cookies.get(access.COOKIE), time.time()):
                return await call_next(request)
            if request.url.path.startswith("/api/"):
                return JSONResponse({"detail": "Please sign in."}, status_code=401)
            return RedirectResponse("/login", status_code=303)

        @app.get("/login")
        def login_form() -> HTMLResponse:
            return login_page()

        @app.post("/login")
        async def login(request: Request) -> Response:
            client, now = request.client.host if request.client else "?", time.time()
            if lockout.locked(client, now):
                return login_page("Too many failed attempts, please try again in 15 minutes.", bad=True, status=429)
            password = parse_qs((await request.body()).decode("utf-8", "replace")).get("password", [""])[0]
            if not access.check_password(password, settings.password_hash):
                lockout.fail(client, now)
                return login_page("Wrong password.", bad=True, status=401)
            lockout.reset(client)
            response = RedirectResponse("/", status_code=303)
            response.set_cookie(access.COOKIE, sessions.issue(now), max_age=access.SESSION_SECONDS,
                                httponly=True, samesite="strict")
            return response

        @app.post("/logout")
        def logout() -> Response:
            response = RedirectResponse("/login", status_code=303)
            response.delete_cookie(access.COOKIE)
            return response

    @app.get("/")
    def index() -> HTMLResponse:
        return HTMLResponse(versioned_index())

    @app.get("/api/status")
    def status() -> dict:
        return {**scanner.status(), "daily": daily.status(), "login": settings.protected}

    @app.post("/api/daily")
    def start_daily(x_requested_with: str | None = Header(default=None)) -> dict:
        only_dashboard(x_requested_with)
        if not daily.start():
            raise HTTPException(409, "The daily run is already running.")
        return daily.status()

    @app.get("/api/overview")
    def overview() -> dict:
        analyses = scanner.analyses
        sections = []
        store = Store(scanner.database)
        try:
            notes = fundamentals.notes(store)
            brief = store.load_brief()
            current = quotes.view(store.load_quotes(), store.last_closes())
            for title in dict.fromkeys(asset.section for asset in assets):
                members = [analyses[a.symbol] for a in assets if a.section == title and a.symbol in analyses]
                found = report.signals(members, [], scanner.params)
                sections.append({
                    "title": title,
                    "entries": signal_rows(found, "entry", names),
                    "exits": signal_rows(found, "exit", names),
                    **{
                        side: [
                            row_view(
                                analysis, names[analysis.symbol], store.load(analysis.symbol), notes.get(analysis.symbol), scanner.params
                            )
                            for analysis in scan.rank(members, scanner.params, TOP_PER_SIDE, side)
                        ]
                        for side in ("long", "short")
                    },
                })
        finally:
            store.close()
        return {
            **scanner.status(),
            "asOf": stand_text(assets, analyses),
            "market": brief and brief["text"],
            "quotes": current,
            "counted": len(analyses),
            "total": len(assets),
            "sections": sections,
            "positions": [position_view(position, analyses.get(position.symbol)) for position in positions],
            "assets": [{"symbol": asset.symbol, "name": asset.name} for asset in assets],
            "footnote": report.FOOTNOTE,
        }

    @app.get("/api/ideas")
    def ideas(scanner_name: str = Query(alias="scanner")) -> dict:
        if scanner_name not in paper.IDEA_DEPOTS:
            raise HTTPException(400, "There is no idea list for this scanner.")
        store = Store(scanner.database)
        try:
            rows = paper.ideas(store, scanner_name, list(scanner.analyses.values()), scanner.params)
        finally:
            store.close()
        return {"rows": [row | {"name": names.get(row["symbol"], row["symbol"])} for row in rows]}

    @app.get("/api/compare")
    def compare_scanners() -> dict:
        store = Store(scanner.database)
        try:
            performance = compare.performance(store)
        finally:
            store.close()
        ideas = compare.matrix(list(scanner.analyses.values()), scanner.params)
        return {"ideas": [row | {"name": names.get(row["symbol"], row["symbol"])} for row in ideas], "performance": performance}

    @app.get("/api/outlook")
    def show_outlook() -> dict:
        facts = scanner.facts
        store = Store(scanner.database)
        try:
            saved = store.load_outlook()
            newest = market.latest_close(store)
            markets = [market_view(item, store.load(item.symbol)) for item in facts.verdicts] if facts else []
        finally:
            store.close()
        return {
            "ready": facts is not None,
            "text": saved and {
                "day": f"{date.fromisoformat(saved['day']):%Y-%m-%d}", "text": saved["text"], "news": saved["news"],
                "stale": newest is not None and saved["day"] < newest,
            },
            "markets": markets,
            **(facts_view(facts) if facts else {"trends": [], "breadth": [], "macro": []}),
            "history": {
                "rows": [
                    {"label": verdict.LABELS[name], "cases": cases, "mean": report.percent(mean, signed=True),
                     "median": report.percent(median, signed=True)}
                    for name, cases, mean, median in verdict.HISTORY
                ],
                "note": verdict.HISTORY_NOTE,
            },
            "assets": [{"symbol": asset.symbol, "name": asset.name} for asset in assets],
            "footnote": report.FOOTNOTE,
        }

    @app.get("/api/report")
    def evaluation() -> dict:
        return scanner.report()

    @app.get("/api/asset")
    def asset_detail(symbol: str, timeframe: str | None = None) -> dict:
        asset = find_asset(symbol, assets)
        if asset is None:
            raise HTTPException(404, f"{symbol} is not in the universe.")
        store = Store(scanner.database)
        try:
            bars = store.load(asset.symbol)
            note = fundamentals.notes(store).get(asset.symbol)
            current = quotes.view(store.load_quotes(), store.last_closes())
        finally:
            store.close()
        if bars.empty:
            raise HTTPException(404, f"No prices for {asset.symbol}.")

        analysis = scanner.analyses.get(asset.symbol)
        shown = timeframe or (analysis.primary.timeframe if analysis else "1d")
        frame = resample_weekly(bars) if shown == "1w" else bars
        setups = [("Primary scenario", analysis.primary), ("Alternative", analysis.alternative)] if analysis else []
        return {
            "symbol": asset.symbol,
            "name": asset.name,
            "section": asset.section,
            "timeframe": shown,
            "close": report.number(float(bars["close"].iloc[-1])),
            "asOf": f"{bars.index[-1]:%Y-%m-%d}",
            "quotes": {asset.symbol: current[asset.symbol]} if asset.symbol in current else {},
            "bars": [
                {"time": day.strftime("%Y-%m-%d"), "open": o, "high": h, "low": l, "close": c}
                for day, o, h, l, c in frame[["open", "high", "low", "close"]].itertuples(name=None)
            ],
            "scenarios": [scenario_view(title, setup, frame, bars, scanner.params) for title, setup in setups if setup],
            "fundamentals": note and {
                "rows": report.basis_rows(note),
                "comment": note.get("comment"),
                "fetched": note["fetched"],
            },
        }

    @app.post("/api/comment")
    def write_comment(symbol: str, x_requested_with: str | None = Header(default=None)) -> dict:
        """Writes the comment on the first view of the detail page, because it takes a few seconds."""
        if x_requested_with != "dashboard":
            raise HTTPException(403, "Only allowed from the dashboard.")
        asset = find_asset(symbol, assets)
        if asset is None:
            raise HTTPException(404, f"{symbol} is not in the universe.")
        store = Store(scanner.database)
        try:
            notes = fundamentals.notes(store)
            comment.refresh(store, {asset.symbol: asset.name}, notes)
        finally:
            store.close()
        return {"comment": notes.get(asset.symbol, {}).get("comment")}

    def only_dashboard(header: str | None) -> None:
        # Foreign pages may not set this header without CORS permission.
        if header != "dashboard":
            raise HTTPException(403, "Only allowed from the dashboard.")

    def depot_action(header: str | None, action) -> dict:
        only_dashboard(header)
        store = Store(scanner.database)
        try:
            action(store)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        finally:
            store.close()
        return {"ok": True}

    @app.get("/api/depot")
    def depot() -> dict:
        store = Store(scanner.database)
        try:
            paper.process(store)
            paper.ensure_depots(store)
            data = paper.overview(store, names, scanner.readings(store), scanner.params.get("version"))
            last = store.last_closes()
            data["quotes"] = quotes.view(store.load_quotes(), last)
        finally:
            store.close()
        data["assets"] = [
            {"symbol": a.symbol, "name": a.name, "currency": paper.currency(a.symbol),
             "close": last[a.symbol][1] if a.symbol in last else None}
            for a in assets
        ]
        return data

    @app.post("/api/depot/start")
    def depot_start(body: dict = Body(default={}), x_requested_with: str | None = Header(default=None)) -> dict:
        def begin(store: Store) -> None:
            paper.start(store, paper.number_or_none(body, "capital", "Starting capital"), date.today())

        return depot_action(x_requested_with, begin)

    @app.post("/api/depot/order")
    def depot_order(body: dict = Body(default={}), x_requested_with: str | None = Header(default=None)) -> dict:
        asset = find_asset(str(body.get("symbol") or ""), assets)
        if asset is None:
            raise HTTPException(400, "The asset is not in the universe.")

        def place(store: Store) -> None:
            order = paper.user_order(store, asset.symbol, body, scanner.analyses.get(asset.symbol), datetime.now())
            store.insert_trades([order])

        return depot_action(x_requested_with, place)

    @app.post("/api/depot/cancel")
    def depot_cancel(id: int, x_requested_with: str | None = Header(default=None)) -> dict:
        return depot_action(x_requested_with, lambda store: paper.cancel(store, id))

    @app.post("/api/depot/close")
    def depot_close(id: int, x_requested_with: str | None = Header(default=None)) -> dict:
        return depot_action(x_requested_with, lambda store: paper.request_close(store, id, date.today()))

    @app.post("/api/depot/modify")
    def depot_modify(id: int, body: dict = Body(default={}), x_requested_with: str | None = Header(default=None)) -> dict:
        return depot_action(x_requested_with, lambda store: paper.modify(store, id, body))

    @app.post("/api/refresh")
    def refresh(x_requested_with: str | None = Header(default=None)) -> dict:
        # Foreign pages may not set this header without CORS permission.
        if x_requested_with != "dashboard":
            raise HTTPException(403, "Only allowed from the dashboard.")
        if not scanner.start(load_prices=True):
            raise HTTPException(409, "A run is already in progress.")
        return scanner.status()

    # added last, so it is the outermost layer: foreign host names fail before anything else (DNS rebinding)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(settings.allowed_hosts))
    return app
