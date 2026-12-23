import os
from dataclasses import replace
from io import BytesIO

import pandas as pd
import pytest

from elliott_scanner import bot, chart, notify
from elliott_scanner.config import Asset, load_env, load_params, load_universe
from elliott_scanner.notify import split_message
from elliott_scanner.pivots import Pivot
from elliott_scanner.report import (
    SHORT_NOTE,
    Position,
    Signal,
    changes,
    check_block,
    command,
    daily_message,
    entry_signal,
    exit_signal,
    number,
    pushed,
    signals,
    warnings_for,
    zone_text,
)
from elliott_scanner.scan import Analysis, assess, is_eligible
from elliott_scanner.waves import Count
from elliott_scanner.zones import TradeZone, deep_zone, retrace, trade_zone

PARAMS = load_params()
DAY = pd.Timestamp("2024-01-01")
OPEN_LIMITS = {
    **PARAMS,
    "ranking": {"min_score": 0, "min_reward_risk": 0, "potential_cap": 1.0, "max_risk": 1.0, "max_horizon_days": 9999},
}


def make_count(kind, direction, stage, prices, targets, invalidation, bias=None):
    kinds = ["low", "high"] if prices[1] > prices[0] else ["high", "low"]
    points = tuple(
        Pivot(DAY + pd.Timedelta(days=30 * i), price, kinds[i % 2], None) for i, price in enumerate(prices)
    )
    side = "long" if direction == 1 else "short"
    return Count(kind, direction, stage, tuple(str(i) for i in range(len(prices))), points, bias or side,
                 invalidation, tuple(targets), 70.0, {}, 90)


def test_retrace():
    assert retrace(100, 200, 0.5) == 150
    assert retrace(200, 100, 0.25) == 125


def test_wave2_entry_is_in_the_retracement_band():
    count = make_count("impulse", 1, "2", [100, 200, 160], [260, 322, 422], 100)
    zone = trade_zone(count, 160)
    assert zone.side == "long"
    assert zone.entry == pytest.approx((121.4, 150))
    assert zone.exit == (260, 322)
    assert zone.stop == 100


def test_bearish_wave2_gives_a_short_zone():
    count = make_count("impulse", -1, "2", [200, 100, 130], [80, 60, 40], 200)
    zone = trade_zone(count, 130)
    assert zone.side == "short"
    assert zone.entry == pytest.approx((150, 178.6))
    assert zone.exit == (60, 80)
    assert zone.next_exit(130) == 80
    assert zone.stop == 200


def test_running_wave3_offers_no_new_entry():
    count = make_count("impulse", 1, "3", [100, 200, 160, 240], [260, 322, 422], 200)
    zone = trade_zone(count, 240)
    assert zone.entry is None
    assert zone.position(240) == "no entry"


def test_wave4_zone_stops_at_the_invalidation():
    count = make_count("impulse", 1, "4", [100, 120, 110, 300, 250], [320, 340], 120)
    zone = trade_zone(count, 250)
    assert zone.entry == pytest.approx((205, 255.16))
    deep = make_count("impulse", 1, "4", [100, 200, 110, 230, 210], [250, 260], 200)
    assert trade_zone(deep, 210).entry[0] == pytest.approx(200)


def test_late_wave5_gives_a_short_zone_in_the_target_area():
    count = make_count("impulse", 1, "5", [100, 200, 160, 340, 280, 350], [340, 380, 400], 280, bias="neutral")
    zone = trade_zone(count, 350)
    assert zone.side == "short"
    assert zone.entry == (340, 380)
    assert zone.stop > 380
    assert zone.exit[1] < 350


def test_wave_b_gives_a_counter_trend_zone():
    count = make_count("zigzag", -1, "B", [200, 140, 165], [130, 105, 68], 200, bias="neutral")
    zone = trade_zone(count, 165)
    assert zone.side == "short"
    assert zone.entry == pytest.approx((170, 187.16))
    assert zone.stop == 200


def test_wave_c_gives_a_long_zone_in_an_uptrend():
    count = make_count("zigzag", -1, "C", [200, 140, 170, 120], [200, 250], 50)
    zone = trade_zone(count, 120)
    assert zone.side == "long"
    assert zone.entry == pytest.approx((170 * 0.7, 170 * 0.7**0.618))
    assert zone.stop == pytest.approx(170 * 0.7**1.618)
    assert zone.exit[1] == 200


def test_price_inside_the_exit_zone_is_shown_and_targets_the_far_end():
    count = make_count("impulse", 1, "3", [100, 200, 160, 340], [260, 322, 422], 200)
    zone = trade_zone(count, 340)
    assert zone.exit == (322, 422)
    inside = make_count("impulse", 1, "3", [100, 200, 160, 300], [260, 322, 422], 200)
    inner = trade_zone(inside, 290)
    assert inner.exit == (260, 322)
    assert inner.in_exit(290) and inner.next_exit(290) == 322
    assert "Exit 260.00-322.00 (price inside)" in zone_text(inner, 290)


def test_short_zone_inside_targets_the_lower_end():
    zone = TradeZone("short", (150, 170), 200, (60, 80), "x")
    assert zone.next_exit(130) == 80 and zone.next_exit(70) == 60


def test_passed_targets_are_no_exit_zone():
    count = make_count("impulse", 1, "3", [100, 200, 160, 900], [260, 322, 422], 200)
    zone = trade_zone(count, 900)
    assert zone.exit is None and zone.next_exit(900) is None and not zone.in_exit(900)
    assert zone_text(zone, 900) == "Long: no new entry | targets reached | Stop 200.00"


def test_end_of_wave_five_joins_long_exit_and_short_zone():
    count = make_count("impulse", 1, "5", [100, 200, 160, 340, 280, 350], [340, 380, 400], 280, bias="neutral")
    rest, text = exit_signal(analysis_for(count, 350))
    assert rest == 0.0
    assert text.startswith("End of wave 5: Long exit 340.00-380.00, also Short zone, stop ")


def test_excluded_stages_leave_the_watch_list():
    count = make_count("impulse", 1, "3", [100, 200, 160, 240], [260, 322, 422], 200)
    setup = analysis_for(count, 240).primary
    assert is_eligible(setup, OPEN_LIMITS, "long")
    limits = {**OPEN_LIMITS, "ranking": {**OPEN_LIMITS["ranking"], "excluded_stages": ["3"]}}
    assert not is_eligible(setup, limits, "long")


def test_zone_position():
    zone = TradeZone("long", (100, 110), 90, (130, 150), "x")
    assert [zone.position(price) for price in (95, 105, 115)] == ["below", "inside", "above"]
    assert zone.is_open(105) and not zone.is_open(95)


def test_number_format():
    assert number(12345.6) == "12,346"
    assert number(12.5) == "12.50"
    assert number(0.1234) == "0.1234"


def analysis_for(count, close, symbol="X"):
    return Analysis(symbol, DAY, close, assess(count, "1d", 3, close), None)


def test_position_warns_before_invalidation():
    count = make_count("impulse", 1, "2", [100, 200, 160], [260, 322, 422], 150)
    analysis = analysis_for(count, 153)
    assert any("invalidation" in text for text in warnings_for(analysis))


def test_position_warns_when_scenario_turns_down():
    count = make_count("impulse", -1, "2", [200, 100, 130], [80, 60, 40], 200)
    assert "primary scenario points down" in warnings_for(analysis_for(count, 130))


def wave_two(symbol="L", close=140):
    count = make_count("impulse", 1, "2", [100, 200, close], [260, 322, 422], 100)
    return analysis_for(count, close, symbol)


def test_entry_signal_needs_the_price_in_the_zone_and_the_filters():
    assert entry_signal(wave_two(), OPEN_LIMITS) == "Long entry 121.40-150.00, stop 100.00, target 260.00"
    assert entry_signal(wave_two(close=170), OPEN_LIMITS) is None
    strict = {**OPEN_LIMITS, "ranking": {**OPEN_LIMITS["ranking"], "min_score": 90}}
    assert entry_signal(wave_two(), strict) is None


def test_signals_collect_entries_exits_and_position_warnings():
    exiting = analysis_for(make_count("impulse", 1, "3", [100, 200, 160, 300], [260, 322, 422], 200), 290, "E")
    falling = analysis_for(make_count("impulse", -1, "2", [200, 100, 130], [80, 60, 40], 200), 130, "P")
    found = signals([wave_two(), exiting, falling], [Position("P", 150, 1)], OPEN_LIMITS)
    assert {signal.key for signal in found} >= {("L", "entry"), ("E", "exit"), ("P", "position")}


def test_exit_signal_skips_weak_counts():
    count = replace(make_count("impulse", 1, "3", [100, 200, 160, 300], [260, 322, 422], 200), score=10.0)
    limits = {**OPEN_LIMITS, "ranking": {**OPEN_LIMITS["ranking"], "min_score": 60}}
    assert signals([analysis_for(count, 290)], [], limits) == []


def signal(symbol, kind="entry", order=0.0):
    return Signal(kind, symbol, 10.0, order, "Text")


RUN = "2024-03-10T08:00:00"


def test_first_run_only_stores_the_starting_point():
    assert changes([signal("A")], {}) == ([], {})


def test_only_new_signals_are_reported():
    fresh, gone = changes([signal("A"), signal("B")], {("A", "entry"): RUN})
    assert [item.symbol for item in fresh] == ["B"]
    assert not gone


def test_signal_that_ended_is_counted_once():
    seen = {("A", "entry"): RUN, ("B", "exit"): RUN, ("C", "entry"): "2024-03-09T18:00:00"}
    assert changes([signal("A")], seen)[1] == {"exit": 1}


def test_price_swinging_around_the_zone_edge_is_not_new_again():
    assert changes([signal("A")], {("A", "entry"): "2024-03-08T08:00:00", ("Z", "exit"): RUN})[0] == []
    fresh, _ = changes([signal("A")], {("A", "entry"): "2024-03-01T08:00:00", ("Z", "exit"): RUN})
    assert [item.symbol for item in fresh] == ["A"]


@pytest.mark.parametrize(
    "symbol, link",
    [("SAP.DE", "/check_SAP_DE"), ("BTC/USDT", "/check_BTC_USDT"), ("^GSPC", "/check_GSPC"), ("MOG-A", "/check_MOG_A")],
)
def test_command_is_a_tappable_telegram_link(symbol, link):
    assert command(symbol) == link


def test_message_without_changes_stays_short():
    text = daily_message([signal("A"), signal("B", "exit")], [], {}, {}, {"A": "Market"}, DAY)
    assert text.splitlines() == ["Elliott update 2024-01-01", "New: 0, no longer active: 0", "Active: entry 1, exit 1"]


def test_message_groups_new_signals_by_kind_and_section():
    fresh = [signal("A1", order=2.0), signal("A2", order=1.0), signal("B1"), signal("B1", "exit"), signal("P", "position")]
    sections = {"A1": "First", "A2": "First", "B1": "Second", "C1": "Third"}
    text = daily_message(fresh, fresh, {"entry": 2}, {"A1": "One"}, sections, DAY)
    assert "New: 5, no longer active: 2" in text
    assert "YOUR POSITIONS\nP (P): 10.00\n  Text /check_P" in text
    assert "NEW ENTRIES (3)\nFirst\nA2" in text
    assert text.index("A2 (A2)") < text.index("A1 (One)") < text.index("Second")
    assert "NEW EXITS (1)\nSecond\nB1" in text
    assert "Third" not in text
    assert text.endswith(SHORT_NOTE)


def test_message_points_to_the_dashboard_beyond_the_top():
    fresh = [signal(f"A{i}") for i in range(4)]
    text = daily_message(fresh, fresh, {}, {}, {item.symbol: "Market" for item in fresh}, DAY, top=3)
    assert "A2 (A2)" in text and "A3 (A3)" not in text
    assert "  and 1 more in the dashboard" in text


def test_minichart_shows_what_the_message_shows():
    fresh = [signal("B", "exit"), signal("A1"), signal("A2", order=1.0), signal("A3", order=2.0), signal("P", "position")]
    sections = {"A1": "Market", "A2": "Market", "A3": "Market", "B": "Market"}
    assert pushed(fresh, sections, top=2) == ["A1", "A2", "B"]


def bars_for(days=300):
    index = pd.date_range("2023-06-01", periods=days, freq="D")
    close = pd.Series(range(100, 100 + days), index=index, dtype=float)
    return pd.DataFrame({"open": close, "high": close, "low": close, "close": close, "volume": 1.0})


def test_minichart_window_covers_the_whole_count():
    count = make_count("impulse", 1, "2", [100, 200, 160], [260, 322, 422], 100)
    bars = bars_for()
    closes = chart.recent_closes(bars, analysis_for(count, 160).primary)
    assert closes.index[-1] == bars.index[-1]
    assert len(closes) >= chart.MINI_BARS
    early = bars.index[10]
    long_count = replace(count, points=(replace(count.points[0], date=early), *count.points[1:]))
    assert chart.recent_closes(bars, analysis_for(long_count, 160).primary).index[0] <= early


@pytest.mark.parametrize("amount", [1, 3])
def test_minicharts_render_as_png(amount):
    count = make_count("impulse", 1, "2", [100, 200, 160], [260, 322, 422], 100)
    items = [(analysis_for(count, 160, f"S{i}"), "Name $ with special characters", bars_for()) for i in range(amount)]
    assert chart.render_minis("Abschnitt", items).startswith(b"\x89PNG")


def test_new_universe_group_brings_its_own_section(tmp_path):
    path = tmp_path / "universe.yaml"
    path.write_text(
        "groups:\n"
        "  hsi:\n    section: Hang Seng\n    source: yahoo\n    assets:\n    - {symbol: 0700.HK}\n"
        "  extra:\n    source: yahoo\n    assets:\n    - {symbol: X}\n",
        encoding="utf-8",
    )
    assert [asset.section for asset in load_universe(path)] == ["Hang Seng", "extra"]


def test_long_messages_are_split_at_line_breaks():
    text = "\n".join(f"Zeile {i}" for i in range(2000))
    parts = split_message(text, limit=500)
    assert all(len(part) <= 500 for part in parts)
    assert "\n".join(parts) == text


def test_send_posts_to_telegram(monkeypatch):
    sent = []
    monkeypatch.setattr(
        notify.urllib.request, "urlopen", lambda request, timeout: sent.append(request) or BytesIO(b'{"ok": true}')
    )
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    notify.send("Hallo")
    assert "botabc/sendMessage" in sent[0].full_url
    assert b"chat_id=42" in sent[0].data


def test_send_photo_uploads_png_and_caption(monkeypatch):
    sent = []
    monkeypatch.setattr(
        notify.urllib.request, "urlopen", lambda request, timeout: sent.append(request) or BytesIO(b'{"ok": true}')
    )
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    notify.send_photo(b"\x89PNGdata", "S&P 100 and Dow")
    assert "botabc/sendPhoto" in sent[0].full_url
    assert sent[0].headers["Content-type"].startswith("multipart/form-data; boundary=")
    assert b'name="chat_id"\r\n\r\n42\r\n' in sent[0].data
    assert "S&P 100 and Dow".encode() in sent[0].data
    assert b"\x89PNGdata" in sent[0].data


def test_send_without_token_explains_the_problem(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    with pytest.raises(RuntimeError, match="TELEGRAM_BOT_TOKEN"):
        notify.send("Hallo")


def test_http_errors_do_not_reveal_the_token(monkeypatch):
    def fail(request, timeout):
        raise notify.urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, None)

    monkeypatch.setattr(notify.urllib.request, "urlopen", fail)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "geheim")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    with pytest.raises(RuntimeError) as caught:
        notify.send("Hallo")
    assert "geheim" not in str(caught.value)
    assert caught.value.__cause__ is None


def test_chat_ids_lists_senders(monkeypatch):
    body = b'{"ok": true, "result": [{"message": {"chat": {"id": 7, "first_name": "Alex"}}}, {"edited": {}}]}'
    monkeypatch.setattr(notify.urllib.request, "urlopen", lambda request, timeout: BytesIO(body))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "abc")
    assert notify.chat_ids() == {7: "Alex"}


ASSETS = [
    Asset("SAP.DE", "SAP", "dax", "yahoo"),
    Asset("BTC/USDT", "Bitcoin", "crypto", "binance"),
    Asset("0700.HK", "Tencent", "hsi", "yahoo"),
    Asset("BRK-B", "Berkshire", "sp100", "yahoo"),
]


@pytest.mark.parametrize(
    ("query", "symbol"),
    [("sap.de", "SAP.DE"), ("SAP", "SAP.DE"), ("btc", "BTC/USDT"), ("0700", "0700.HK"), ("brk-b", "BRK-B")],
)
def test_find_asset_accepts_short_forms(query, symbol):
    assert bot.find_asset(query, ASSETS).symbol == symbol


@pytest.mark.parametrize("query, symbol", [("SAP_DE", "SAP.DE"), ("BTC_USDT", "BTC/USDT"), ("0700_HK", "0700.HK")])
def test_find_asset_understands_the_tappable_links(query, symbol):
    assert bot.find_asset(query, ASSETS).symbol == symbol


def test_find_asset_rejects_unknown_symbols():
    assert bot.find_asset("XYZ", ASSETS) is None


def update_from(chat_id, text):
    return {"update_id": 1, "message": {"chat": {"id": chat_id}, "text": text}}


def test_bot_ignores_foreign_chats():
    assert bot.reply_to(update_from(99, "/check SAP"), "42", lambda query: "geheim") is None
    assert bot.reply_to({"update_id": 1, "edited_message": {}}, "42", lambda query: "geheim") is None


def test_bot_answers_check_in_own_chat():
    assert bot.reply_to(update_from(42, "/check SAP"), "42", str.lower) == "sap"
    assert bot.reply_to(update_from(42, "/check@ElliottBot SAP"), "42", str.lower) == "sap"


def test_bot_explains_usage():
    assert bot.reply_to(update_from(42, "/check"), "42", str.lower) == bot.USAGE
    assert bot.reply_to(update_from(42, "hallo"), "42", str.lower) == bot.USAGE


def test_check_block_shows_date_and_invalidation():
    count = make_count("impulse", 1, "3", [100, 200, 160, 240], [260, 322, 422], 200)
    lines = check_block(analysis_for(count, 240), "Asset")
    assert "X (Asset): 240.00, as of 2024-01-01" == lines[0]
    assert "invalidation 200.00" in lines[1]


def test_updates_confirms_older_messages(monkeypatch):
    sent = []
    body = b'{"ok": true, "result": []}'
    monkeypatch.setattr(
        notify.urllib.request, "urlopen", lambda request, timeout: sent.append(request) or BytesIO(body)
    )
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "abc")
    assert notify.updates(7) == []
    assert b"offset=7" in sent[0].data


def test_env_file_does_not_override_environment(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text("# Kommentar\nELLIOTT_A=aus_datei\nELLIOTT_B=aus_datei\n", encoding="utf-8")
    monkeypatch.setenv("ELLIOTT_A", "gesetzt")
    monkeypatch.delenv("ELLIOTT_B", raising=False)
    load_env(path)
    assert os.environ["ELLIOTT_A"] == "gesetzt"
    assert os.environ["ELLIOTT_B"] == "aus_datei"
    monkeypatch.delenv("ELLIOTT_B")


def test_bot_follows_tappable_links_and_answers_live():
    assert bot.reply_to(update_from(42, "/check_SAP_DE"), "42", str.lower) == "sap_de"
    assert bot.reply_to(update_from(42, "/check_SAP_DE@ElliottBot"), "42", str.lower) == "sap_de"
    assert bot.reply_to(update_from(42, "/live"), "42", str.lower, lambda: "state") == "state"
    assert bot.reply_to(update_from(99, "/live"), "42", str.lower, lambda: "state") is None


# Deeper zones, only for the Deep Zone portfolio


def test_deep_zone_wave_four_is_38_to_62_percent_of_wave_three():
    count = make_count("impulse", 1, "4", [100, 150, 130, 230, 200], [260, 300], 150)
    zone = deep_zone(count, 200)
    assert zone.entry == pytest.approx((168.2, 191.8))  # wave 3 from 130 to 230
    assert zone.basis == "38.2-61.8% of wave 3"


def test_deep_zone_wave_four_stops_at_the_invalidation():
    count = make_count("impulse", 1, "4", [100, 180, 140, 230, 200], [260, 300], 180)
    assert deep_zone(count, 200).entry[0] == 180  # 61.8% would be 174.4, below the top of wave 1


def test_deep_zone_wave_c_is_62_to_79_percent_of_the_trend():
    # uptrend from 100 to 300, correction A-B-C down, invalidation = origin of the trend 100
    count = make_count("zigzag", -1, "C", [300, 220, 260, 200], [300, 340], 100, bias="long")
    zone = deep_zone(count, 200)
    assert zone.side == "long"
    assert zone.entry == pytest.approx((300 - 0.786 * 200, 300 - 0.618 * 200))
    assert zone.basis == "61.8-78.6% of the trend"


def test_deep_zone_keeps_the_scanner_zone_elsewhere():
    count = make_count("impulse", 1, "2", [100, 200, 140], [260, 322, 422], 100)
    assert deep_zone(count, 140) == trade_zone(count, 140)
