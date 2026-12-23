"""Command line: elliott fetch | status | pivots | chart | count | scan | daily | market | outlook | live | learn | backup |
restore | bot | dashboard | password | backtest.
"""

import argparse
import getpass
import logging
import os
import socket
import sys
import threading
import warnings
import webbrowser
from datetime import datetime
from pathlib import Path

import pandas as pd
import uvicorn

from . import (
    access, backup, backtest, bot, chart, dashboard, fetch, fundamentals, learn, live, market, notify, outlook, paper, pivots,
    quotes, report, scan, verdict,
)
from .config import data_dir, load_env, load_params, load_positions, load_universe
from .store import Store
from .zones import trade_zone

FUNDAMENTALS_PER_RUN = 40  # spreads the weekly reload over several runs
FAILED_SHOWN = 10


def open_store() -> Store:
    return Store(data_dir() / "market.sqlite")


def load_daily(store: Store, symbol: str, as_of: str | None = None) -> pd.DataFrame:
    bars = store.load(symbol)
    if bars.empty:
        sys.exit(f"No data for {symbol}. Run 'elliott fetch --symbol {symbol}' first.")
    return bars[:as_of] if as_of else bars


def load_bars(store: Store, args: argparse.Namespace) -> pd.DataFrame:
    bars = load_daily(store, args.symbol)
    return pivots.resample_weekly(bars) if args.timeframe == "1w" else bars


def describe(setup: scan.Setup) -> str:
    count = setup.count
    direction = "up" if count.direction == 1 else "down"
    text = (
        f"{report.KIND_NAMES[count.kind]} {direction}, wave {count.stage} in progress, degree {setup.degree}, "
        f"Score {count.score:.0f}, Bias {count.bias}\n"
        f"  Points: {', '.join(f'{l}={p.price:.2f} ({p.date:%Y-%m-%d})' for l, p in zip(count.labels, count.points))}\n"
        f"  Invalidation: {count.invalidation:.2f}, targets: {', '.join(f'{t:.2f}' for t in count.targets)}, "
        f"horizon about {count.horizon_days} days"
    )
    if setup.potential is not None:
        text += (
            f"\n  Next target {setup.target:.2f}: potential {setup.potential:+.1%}, "
            f"risk {setup.risk:.1%}, reward/risk {setup.reward_risk:.1f}"
        )
    return f"{text}\n  {report.zone_text(trade_zone(count, setup.close), setup.close)}"


def cmd_fetch(args: argparse.Namespace) -> None:
    assets = load_universe()
    if args.symbol:
        assets = [asset for asset in assets if asset.symbol in args.symbol]
    if args.group:
        assets = [asset for asset in assets if asset.group == args.group]
    if not assets:
        sys.exit("No matching assets found in config/universe.yaml.")

    if not args.symbol and not args.group:
        assets = [*assets, *paper.FX_ASSETS, *outlook.MACRO_ASSETS]  # exchange rates for the paper portfolio, economy for the outlook
    store = open_store()
    result = fetch.update_all(store, assets)
    store.close()
    print(f"OK: {len(result['ok'])}, empty: {len(result['empty'])}, failed: {len(result['failed'])}")
    for key in ("empty", "failed"):
        if result[key]:
            print(f"{key}: {', '.join(result[key])}")


def cmd_status(args: argparse.Namespace) -> None:
    store = open_store()
    summary = store.summary()
    store.close()
    print(summary.to_string(index=False) if not summary.empty else "No prices stored yet.")


def cmd_pivots(args: argparse.Namespace) -> None:
    store = open_store()
    bars = load_bars(store, args)
    store.close()
    frame = pivots.as_frame(pivots.zigzag(bars, args.atr_factor))
    print(frame.tail(args.last).to_string(index=False))


def cmd_chart(args: argparse.Namespace) -> None:
    store = open_store()
    bars = load_bars(store, args)
    store.close()
    found = pivots.zigzag(bars, args.atr_factor)
    shown = bars[bars.index >= bars.index[-1] - pd.DateOffset(years=args.years)]
    target = data_dir() / "charts" / f"{chart.safe_name(args.symbol)}_{args.timeframe}.png"
    print(chart.render(args.symbol, shown, found, target))


def cmd_count(args: argparse.Namespace) -> None:
    store = open_store()
    bars = load_daily(store, args.symbol, args.as_of)
    store.close()
    analysis = scan.analyze(args.symbol, bars, load_params())
    if analysis is None:
        sys.exit(f"No count for {args.symbol}: too little history or no rule-conforming structure.")

    print(f"{args.symbol}, as of {analysis.as_of:%Y-%m-%d}, close {analysis.close:.2f}")
    print(f"Primary scenario: {describe(analysis.primary)}")
    if analysis.alternative:
        print(f"Alternative: {describe(analysis.alternative)}")

    if args.chart:
        setup = analysis.primary
        frame = pivots.resample_weekly(bars) if setup.timeframe == "1w" else bars
        start = min(setup.count.points[0].date, frame.index[-1] - pd.DateOffset(years=2))
        name = f"{chart.safe_name(args.symbol)}_{analysis.as_of:%Y%m%d}_count.png"
        found = pivots.zigzag(frame, setup.atr_factor)
        print(chart.render(args.symbol, frame[start:], found, data_dir() / "charts" / name, count=setup.count))


def cmd_scan(args: argparse.Namespace) -> None:
    params = load_params()
    assets = load_universe()
    if args.group:
        assets = [asset for asset in assets if asset.group == args.group]
    names = {asset.symbol: asset.name for asset in assets}

    store = open_store()
    analyses = scan.scan_assets(store, assets, params)
    store.close()

    print(f"{len(analyses)} of {len(assets)} assets counted. A watchlist, not a buy list:")
    for side in ("long", "short"):
        print(f"--- {side} ---")
        for position, analysis in enumerate(scan.rank(analyses, params, args.top, side), 1):
            setup = analysis.primary
            print(
                f"{position:2}. {analysis.symbol:10} {names[analysis.symbol][:24]:24} "
                f"{report.KIND_NAMES[setup.count.kind]:9} W{setup.count.stage} {setup.degree:6} "
                f"Score {setup.count.score:3.0f}  potential {setup.potential:+7.1%}  "
                f"risk {setup.risk:6.1%}  R/R {setup.reward_risk:4.1f}  {setup.count.horizon_days:5} days"
            )


def cmd_daily(args: argparse.Namespace) -> None:
    load_env()
    try:
        run_daily(args)
    except (Exception, SystemExit) as error:  # sys.exit too: without a count there would be no message at all
        if not args.dry_run:
            notify.alert(f"Daily run aborted: {error}")
        raise


def failed_text(failed: list[str], total: int) -> str:
    shown = ", ".join(failed[:FAILED_SHOWN])
    more = f" and {len(failed) - FAILED_SHOWN} more" if len(failed) > FAILED_SHOWN else ""
    return f"Prices for {len(failed)} of {total} assets not loaded: {shown}{more}"


def run_daily(args: argparse.Namespace) -> None:
    params = load_params()
    assets = load_universe()
    positions = [report.Position(**entry) for entry in load_positions()]

    store = open_store()
    if not args.skip_fetch:
        wanted = [*assets, *paper.FX_ASSETS, *outlook.MACRO_ASSETS]
        failed = fetch.update_all(store, wanted)["failed"]
        if failed and not args.dry_run:
            notify.alert(failed_text(failed, len(wanted)))
        print(f"Latest quotes: {quotes.update(store, assets)} assets.")
        fundamentals.update(store, assets, FUNDAMENTALS_PER_RUN)
    analyses = scan.scan_assets(store, assets, params)
    if not analyses:
        sys.exit("No counts available.")

    as_of = max(analysis.as_of for analysis in analyses)
    names = {asset.symbol: asset.name for asset in assets}
    sections = {asset.symbol: asset.section for asset in assets}
    current = report.signals(analyses, positions, params)
    fresh, gone = report.changes(current, store.load_signals())
    fresh = current if args.all else fresh
    message = report.daily_message(current, fresh, gone, names, sections, as_of)
    if args.dry_run:
        print(message)
    else:
        notify.send(message)  # text first: if an image fails the message is already there
        # only after sending: if it fails, the signals still count as new in the next run
        store.save_signals(datetime.now().isoformat(timespec="seconds"), [signal.key for signal in current])
        print(f"Message sent: {len(message)} characters.")
        print(f"Live check: {live.record(store, analyses, assets, params)} new as-of dates.")
        print(f"Learned versions: {live.record_versions(store, assets, learn.shadow_params(store, params))} new as-of dates.")
        trade_paper(store, analyses, assets, params)

    by_symbol = {analysis.symbol: analysis for analysis in analyses}
    items = [(by_symbol[symbol], names[symbol], store.load(symbol)) for symbol in report.pushed(fresh, sections)]
    if items:
        title = f"New on {as_of:%Y-%m-%d}"
        image = chart.render_minis(title, items)
        if args.dry_run:
            target = data_dir() / "charts" / "mini_new.png"
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(image)
            print(f"Minichart: {target}")
        else:
            notify.send_photo(image, title)
    due = not args.dry_run and learn.is_due(store.load_versions(), datetime.now())
    store.close()
    if due:
        calibrate(assets, params)
    if not args.dry_run:
        save_backup()


def trade_paper(store: Store, analyses: list[scan.Analysis], assets: list, params: dict) -> None:
    """Paper portfolio: book the new candles first, then let the portfolios order. An error does not stop the daily run."""
    try:
        booked = paper.process(store)
        paper.ensure_depots(store)
        placed = paper.place_scanner_orders(store, analyses, params, datetime.now())
        placed += paper.place_deep_zone_orders(store, analyses, params, datetime.now())
        bought, sold = paper.place_rule_orders(store, assets, datetime.now())
        print(f"Paper portfolio: {booked} orders and positions moved, {placed} new scanner orders, "
              f"rule portfolios {bought} buys and {sold} sells.")
    except Exception as error:
        logging.exception("Paper portfolio failed")
        notify.alert(f"Paper portfolio failed: {error}")


def cmd_market(args: argparse.Namespace) -> None:
    load_env()
    try:
        run_market(args)
    except Exception as error:
        if not args.dry_run:
            notify.alert(f"Market brief aborted: {error}")
        raise
    if args.dry_run:
        return
    try:
        refresh_outlook()
    except Exception as error:  # the market brief is already out, the outlook must not change its result
        logging.exception("Outlook failed")
        notify.alert(f"Outlook aborted: {error}")


def refresh_outlook(dry_run: bool = False) -> None:
    """Loads the markets and economic series and writes the outlook, once per new stock market close."""
    assets = load_universe()
    store = open_store()
    try:
        fetch.update_all(store, [*(asset for asset in assets if asset.symbol in verdict.SYMBOLS), *outlook.MACRO_ASSETS])
        day = outlook.run_outlook(store, assets, load_params(), dry_run)
    finally:
        store.close()
    print(f"Outlook: as of {day}." if day else "Outlook: nothing new.")


def cmd_outlook(args: argparse.Namespace) -> None:
    load_env()
    try:
        refresh_outlook(args.dry_run)
    except RuntimeError as error:
        sys.exit(f"Outlook: {error}")


def run_market(args: argparse.Namespace) -> None:
    assets = load_universe()
    store = open_store()
    try:
        # fetches the lead assets itself in case the machine was off and the daily run has not finished
        reference = [asset for asset in assets if asset.symbol in market.MARKETS]
        failed = fetch.update_all(store, reference)["failed"]
        if failed and not args.dry_run:
            notify.alert(failed_text(failed, len(reference)))
        day = market.latest_close(store)
        if day is None:
            sys.exit("No prices for the market brief.")
        last = store.load_brief()
        if last and last["day"] == day and not args.dry_run:
            print(f"Market brief: nothing new since the close of {day}.")
            return
        text = market.write(market.collect(store, assets, market.load_vix()))
        if args.dry_run:
            print(f"{text}\n({len(text)} characters, as of {day})")
            return
        notify.send(text)
        store.save_brief(day, text)  # only after sending: if it fails, the next run tries again
        print(f"Market brief sent: {len(text)} characters.")
    finally:
        store.close()


def calibrate(assets: list, params: dict) -> None:
    """If learning fails the daily run is still complete. The next run tries again."""
    try:
        workers = max(1, (os.cpu_count() or 2) - 1)
        row = learn.run(assets, data_dir() / "market.sqlite", params, workers)
        verdict = "passed" if row["report"]["passed"] else "not passed"
        print(f"Learning loop: version {row['version']} saved, bar {verdict}.")
    except Exception as error:
        logging.exception("Learning loop failed")
        notify.alert(f"Learning loop failed, the next daily run tries again: {error}")


def save_backup() -> None:
    """Here too: the daily run is complete, a failed backup is made up by the next one."""
    store = open_store()
    try:
        print(f"Backup: {backup.write(store, backup.folder(), datetime.now())}")
    except Exception as error:
        logging.exception("Backup failed")
        notify.alert(f"Backup failed: {error}")
    finally:
        store.close()


def cmd_learn(args: argparse.Namespace) -> None:
    load_env()
    calibrate(load_universe(), load_params())


def cmd_backup(args: argparse.Namespace) -> None:
    load_env()
    save_backup()


def cmd_restore(args: argparse.Namespace) -> None:
    load_env()
    source = args.file or backup.latest(backup.folder())
    if source is None or not source.exists():
        sys.exit("No backup found.")
    store = open_store()
    before = store.live_count()
    store.restore_from(source)
    print(f"{source}: {store.live_count() - before} as-of dates added, {len(store.load_versions())} learned versions.")
    store.close()


def cmd_live(args: argparse.Namespace) -> None:
    print(live.summary(data_dir() / "market.sqlite", load_params()["version"]))


def cmd_fundamentals(args: argparse.Namespace) -> None:
    store = open_store()
    written = fundamentals.update(store, load_universe())
    store.close()
    print(f"{written} assets updated.")


def cmd_bot(args: argparse.Namespace) -> None:
    load_env()
    if not (os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID")):
        sys.exit("The bot needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env, 'elliott chat-id' shows the ID.")
    assets = load_universe()
    params = load_params()
    database = data_dir() / "market.sqlite"
    print("Bot is running, stop with Ctrl+C.")
    bot.run(lambda query: bot.check(query, assets, params, database), lambda: live.summary(database, params["version"]))


def cmd_dashboard(args: argparse.Namespace) -> None:
    load_env()
    settings = access.settings_from_env()
    access.check(settings)
    shown = "127.0.0.1" if settings.host in ("0.0.0.0", "::") else settings.host
    url = f"http://{shown}:{args.port}"
    with socket.socket() as probe:
        if probe.connect_ex((shown, args.port)) == 0:  # second click on the shortcut
            webbrowser.open(url)
            return

    assets = load_universe()
    params = load_params()
    database = data_dir() / "market.sqlite"
    positions = [report.Position(**entry) for entry in load_positions()]
    if args.bot and not notify.configured():
        print("Telegram is not set up, the dashboard starts without the Telegram bot.")
    elif args.bot:
        if not os.environ.get("TELEGRAM_CHAT_ID"):
            sys.exit("TELEGRAM_CHAT_ID is missing in .env, 'elliott chat-id' shows it")
        answer = lambda query: bot.check(query, assets, params, database)  # noqa: E731
        results = lambda: live.summary(database, params["version"])  # noqa: E731
        threading.Thread(target=bot.run, args=(answer, results), daemon=True).start()

    scanner = dashboard.Scanner(assets, params, database)
    scanner.start(load_prices=False)
    threading.Thread(target=scanner.watch, daemon=True).start()
    protection = "with password" if settings.protected else "this computer only"
    print(f"Dashboard running at {url} ({protection}), stop with Ctrl+C.")
    if not args.no_browser:
        threading.Timer(1, webbrowser.open, [url]).start()
    app = dashboard.create_app(scanner, positions, settings=settings)
    uvicorn.run(app, host=settings.host, port=args.port, log_level="warning")


def cmd_password(args: argparse.Namespace) -> None:
    """Asks for the password twice and shows the line for .env. The password itself is not stored anywhere."""
    first = getpass.getpass(f"New dashboard password (at least {access.MIN_LENGTH} characters): ")
    if len(first) < access.MIN_LENGTH:
        sys.exit(f"Too short: at least {access.MIN_LENGTH} characters.")
    if getpass.getpass("Again: ") != first:
        sys.exit("The two entries do not match.")
    print("Add to .env, replacing an existing line, then restart the dashboard:")
    print(f"ELLIOTT_PASSWORD_HASH={access.hash_password(first)}")


def cmd_chat_id(args: argparse.Namespace) -> None:
    load_env()
    if not os.environ.get("TELEGRAM_BOT_TOKEN"):
        sys.exit("Put TELEGRAM_BOT_TOKEN into .env first, the README explains how to create a bot.")
    chats = notify.chat_ids()
    if not chats:
        sys.exit("No chats found. Send the bot a message in Telegram and try again.")
    for chat_id, name in chats.items():
        print(f"TELEGRAM_CHAT_ID={chat_id}  ({name})")


def cmd_backtest(args: argparse.Namespace) -> None:
    name = "backtest_wxy" if args.double else f"backtest_v{args.params_version}" if args.params_version else "backtest"
    target = data_dir() / f"{name}.csv"
    assets = load_universe()
    if args.symbol:
        assets = [asset for asset in assets if asset.symbol in args.symbol]
    params = load_params()
    if args.params_version:
        store = open_store()
        versions = {row["version"]: row for row in store.load_versions()}
        store.close()
        if args.params_version not in versions:
            sys.exit(f"There is no version {args.params_version}.")
        params = learn.as_params(params, versions[args.params_version])
    params = {**params, "double_corrections": args.double}
    frame = backtest.run(assets, data_dir() / "market.sqlite", params, args.start, args.step, args.workers)
    frame.to_csv(target, index=False)
    print(f"{len(frame)} as-of dates in {target}")
    print(backtest.report(frame))


def cmd_backtest_report(args: argparse.Namespace) -> None:
    path = data_dir() / "backtest.csv"
    if not path.exists():
        raise SystemExit("No backtest yet. Run 'elliott backtest' first.")
    print(backtest.report(pd.read_csv(path, dtype={"stage": str})))


def add_analysis_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("symbol")
    parser.add_argument("--timeframe", choices=["1d", "1w"], default="1d")
    parser.add_argument("--atr-factor", type=float, default=pivots.DEFAULT_ATR_FACTOR)


def main() -> None:
    parser = argparse.ArgumentParser(prog="elliott")
    parser.add_argument("-v", "--verbose", action="store_true")
    commands = parser.add_subparsers(dest="command", required=True)

    fetch_parser = commands.add_parser("fetch", help="Load or update prices")
    fetch_parser.add_argument("--symbol", action="append")
    fetch_parser.add_argument("--group")
    fetch_parser.set_defaults(run=cmd_fetch)

    commands.add_parser("status", help="Show stored data").set_defaults(run=cmd_status)

    pivots_parser = commands.add_parser("pivots", help="Pivots as a table")
    add_analysis_options(pivots_parser)
    pivots_parser.add_argument("--last", type=int, default=15)
    pivots_parser.set_defaults(run=cmd_pivots)

    chart_parser = commands.add_parser("chart", help="Check chart as PNG")
    add_analysis_options(chart_parser)
    chart_parser.add_argument("--years", type=int, default=5)
    chart_parser.set_defaults(run=cmd_chart)

    count_parser = commands.add_parser("count", help="Wave count for one asset")
    count_parser.add_argument("symbol")
    count_parser.add_argument("--as-of", help="Only use data up to this day, e.g. 2020-03-31")
    count_parser.add_argument("--chart", action="store_true")
    count_parser.set_defaults(run=cmd_count)

    scan_parser = commands.add_parser("scan", help="Count all assets, store and sort by potential")
    scan_parser.add_argument("--group")
    scan_parser.add_argument("--top", type=int, default=20)
    scan_parser.set_defaults(run=cmd_scan)

    daily_parser = commands.add_parser("daily", help="Daily run: prices, counts and Telegram message")
    daily_parser.add_argument("--dry-run", action="store_true", help="Only show the message")
    daily_parser.add_argument("--skip-fetch", action="store_true", help="Do not load new prices")
    daily_parser.add_argument("--all", action="store_true", help="Show all active signals, not only new ones")
    daily_parser.set_defaults(run=cmd_daily)

    commands.add_parser("live", help="Show the state of the live check").set_defaults(run=cmd_live)
    commands.add_parser("learn", help="Learn the weights anew and save them as a version").set_defaults(run=cmd_learn)
    market_parser = commands.add_parser("market", help="Send the market brief (140 characters) by Telegram")
    market_parser.add_argument("--dry-run", action="store_true", help="Only show, do not send")
    market_parser.set_defaults(run=cmd_market)
    outlook_parser = commands.add_parser("outlook", help="Write the outlook for the start page")
    outlook_parser.add_argument("--dry-run", action="store_true", help="Only show, do not save")
    outlook_parser.set_defaults(run=cmd_outlook)
    commands.add_parser("backup", help="Back up as-of dates and versions").set_defaults(run=cmd_backup)
    restore_parser = commands.add_parser("restore", help="Restore missing as-of dates and versions from the backup")
    restore_parser.add_argument("--file", type=Path, help="Backup file, otherwise the newest")
    restore_parser.set_defaults(run=cmd_restore)
    commands.add_parser("fundamentals", help="Load outdated fundamentals").set_defaults(run=cmd_fundamentals)
    commands.add_parser("bot", help="Start the Telegram bot for /check SYMBOL").set_defaults(run=cmd_bot)
    dashboard_parser = commands.add_parser("dashboard", help="Start the local dashboard in the browser")
    dashboard_parser.add_argument("--port", type=int, default=8000)
    dashboard_parser.add_argument("--bot", action="store_true", help="Also start the Telegram bot for /check")
    dashboard_parser.add_argument("--no-browser", action="store_true", help="Do not open the browser")
    dashboard_parser.set_defaults(run=cmd_dashboard)

    commands.add_parser("chat-id", help="Show the Telegram chat ID").set_defaults(run=cmd_chat_id)
    commands.add_parser("password", help="Create a password for the dashboard in the home network").set_defaults(run=cmd_password)

    backtest_parser = commands.add_parser("backtest", help="Test the counts over history")
    backtest_parser.add_argument("--start", default="2005-01-01")
    backtest_parser.add_argument("--step", type=int, default=20, help="Spacing of as-of dates in trading days")
    backtest_parser.add_argument("--workers", type=int, default=4)
    backtest_parser.add_argument("--symbol", action="append")
    backtest_parser.add_argument("--params-version", type=int, help="Test a learned version instead of the reference")
    backtest_parser.add_argument("--double", action="store_true", help="Experiment: also count double corrections (W-X-Y)")
    backtest_parser.set_defaults(run=cmd_backtest)

    commands.add_parser("backtest-report", help="Report of the last backtest").set_defaults(run=cmd_backtest_report)

    args = parser.parse_args()
    warnings.filterwarnings("ignore", module=r"yfinance\.")
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")
    args.run(args)


if __name__ == "__main__":
    main()
