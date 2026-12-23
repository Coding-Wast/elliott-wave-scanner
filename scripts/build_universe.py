"""Builds config/universe.yaml from current index lists (Wikipedia) and the crypto ranking (CoinGecko).

Run by hand only when needed, for example after index changes. The daily run uses the finished file.
Also needs: pip install lxml requests
"""

import io
from pathlib import Path

import ccxt
import pandas as pd
import requests
import yaml

TARGET = Path(__file__).resolve().parents[1] / "config" / "universe.yaml"
HEADERS = {"User-Agent": "elliott-wave-scanner/0.1"}
CRYPTO_COUNT = 20
EXCLUDED_CRYPTO = {"usdt", "usdc", "dai", "fdusd", "tusd", "usde", "usds", "pyusd", "busd", "usd1", "wbtc", "steth",
                   "wsteth", "weth", "wbeth", "weeth", "cbbtc", "figr_heloc", "bsc-usd", "susde", "usdf", "usdt0",
                   "leo", "bgb", "okb", "wlfi", "xaut", "paxg"}

# Groups with the same section appear under the same heading in the daily message.
US_SECTION = "S&P 100 and Dow"
INDICES = [("S%26P_100", "sp100", US_SECTION, "Symbol", "Name", ""),
           ("DAX", "dax", "DAX", "Ticker", "Company", ".DE"),
           ("Hang_Seng_Index", "hsi", "Hang Seng", "Ticker", "Name", ".HK")]

# Wikipedia no longer has a readable Dow table. Almost all Dow members are in the S&P 100,
# only the exceptions are listed here.
DOW_EXTRAS = [{"symbol": "TRV", "name": "Travelers"}, {"symbol": "SHW", "name": "Sherwin-Williams"}]

# ETFs instead of futures: Yahoo futures have roll gaps of up to 60% in a day.
METALS = [
    {"symbol": "GLD", "name": "Gold (SPDR Gold Shares)"},
    {"symbol": "SLV", "name": "Silver (iShares Silver Trust)"},
    {"symbol": "PPLT", "name": "Platinum (abrdn Physical Platinum)"},
    {"symbol": "PALL", "name": "Palladium (abrdn Physical Palladium)"},
]


def constituents(page: str, ticker_col: str, name_col: str, suffix: str) -> list[dict]:
    html = requests.get(f"https://en.wikipedia.org/wiki/{page}", headers=HEADERS, timeout=30).text
    for table in pd.read_html(io.StringIO(html)):
        if ticker_col in table.columns and name_col in table.columns and len(table) >= 25:
            result = []
            for _, row in table.iterrows():
                raw = str(row[ticker_col]).split(":")[-1].strip()
                if suffix == ".HK":  # Yahoo uses four digits for Hong Kong, e.g. 0700.HK
                    raw = raw.zfill(4)
                if suffix:  # tickers with an exchange suffix such as AIR.PA stay as they are
                    symbol = raw if "." in raw else raw + suffix
                else:
                    symbol = raw.replace(".", "-")
                result.append({"symbol": symbol, "name": str(row[name_col]).strip()})
            return result
    raise SystemExit(f"No matching table on {page}")


def top_crypto() -> list[dict]:
    markets = requests.get(
        "https://api.coingecko.com/api/v3/coins/markets",
        params={"vs_currency": "usd", "order": "market_cap_desc", "per_page": 60, "page": 1},
        headers=HEADERS,
        timeout=30,
    ).json()
    listed = ccxt.binance().load_markets()
    result = []
    for coin in markets:
        pair = f"{coin['symbol'].upper()}/USDT"
        if coin["symbol"].lower() not in EXCLUDED_CRYPTO and pair in listed and listed[pair]["active"]:
            result.append({"symbol": pair, "name": coin["name"]})
    return result[:CRYPTO_COUNT]


def main() -> None:
    groups = {
        "indices": {
            "section": "Indices",
            "source": "yahoo",
            "assets": [
                {"symbol": "^GDAXI", "name": "DAX"},
                {"symbol": "^GSPC", "name": "S&P 500"},
                {"symbol": "^DJI", "name": "Dow Jones"},
                {"symbol": "^NDX", "name": "Nasdaq 100"},
                {"symbol": "^HSI", "name": "Hang Seng"},
            ],
        }
    }
    for page, group, section, ticker_col, name_col, suffix in INDICES:
        assets = constituents(page, ticker_col, name_col, suffix)
        groups[group] = {"section": section, "source": "yahoo", "assets": assets}
    groups["dow_extras"] = {"section": US_SECTION, "source": "yahoo", "assets": DOW_EXTRAS}
    groups["metals"] = {"section": "Precious metals", "source": "yahoo", "assets": METALS}
    groups["crypto"] = {"section": "Crypto", "source": "binance", "assets": top_crypto()}

    TARGET.parent.mkdir(exist_ok=True)
    TARGET.write_text(yaml.safe_dump({"groups": groups}, allow_unicode=True, sort_keys=False), encoding="utf-8")
    for name, group in groups.items():
        print(f"{name}: {len(group['assets'])}")


if __name__ == "__main__":
    main()
