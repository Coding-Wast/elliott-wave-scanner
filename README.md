# Elliott Wave Scanner

A daily scanner for stocks, indices and crypto based on Elliott wave theory. It counts waves by fixed rules, sends what is
new by Telegram, and shows everything in a local web dashboard with charts and paper portfolios.

All calculation is rule-based code. An LLM (optional; Claude or an OpenAI-compatible service) only writes short comments on fundamentals, the market brief and the
outlook text.

> **Private hobby project, not financial advice.** In its own backtest the wave count did **not** beat buying an equally
> deep dip, and short zones lost money. Read the [disclaimer](#disclaimer) and the [known weaknesses](#known-weaknesses)
> first. No broker connection, no real orders.

## Disclaimer

> This is a private hobby project by a non-professional trader. It is for educational and research purposes only and is not financial advice or a recommendation to buy or sell anything. Signals may be wrong. Our backtests show no reliable edge. Trading can lead to the loss of your entire investment. Use at your own risk. You are responsible for complying with your local laws and the terms of the data providers.

> This tool has no broker or exchange connection and never places real orders. Any trade must be entered manually by the user with their own broker, at their own responsibility.

## Known weaknesses

- **No edge over dip buying.** In the backtest, neither the wave count nor the Fibonacci zones beat buying after an equally deep decline in the same asset.
- **Short zones lost money** in every market, on average 0.7 to 10.8% per trade.
- **The score does not sort.** A higher score did not mean a better result.
- **Survivor bias.** The universe holds today's index members only, which flatters long results.
- **A count is a hypothesis.** An experienced analyst may count differently; the engine checks the inner structure only one level deep.
- **AI texts can be wrong.** A text with a number that is not in its input is discarded, false statements without a number are not caught.
- **The live check has no result yet.** Reliable figures take about a year after you start it.

## Data sources

No price data is included in this repository; it is downloaded to your computer when you run the tool.

- **Stocks, indices, ETFs, currencies, fundamentals:** Yahoo Finance through [yfinance](https://github.com/ranaroussi/yfinance). yfinance is an unofficial library, not affiliated with or endorsed by Yahoo. Yahoo's terms of use apply; it describes the data as intended for personal use.
- **Crypto prices:** the public market data of Binance through [ccxt](https://github.com/ccxt/ccxt), without an account or API key. Binance's terms of use apply.
- **Crypto ranking and fundamentals:** CoinGecko, under its API terms.
- **Asset lists** in `config/universe.yaml`: index members taken from [Wikipedia](https://en.wikipedia.org/) (CC BY-SA 4.0), crypto ranking from CoinGecko.

## What it does

- Loads daily prices (Yahoo Finance, Binance) for the major indices, S&P 100, DAX 40, Hang Seng, precious metal ETFs and
  the top 20 cryptocurrencies, and caches them in SQLite.
- Counts Elliott waves on several degrees, with a primary and an alternative scenario, targets, invalidation and Fibonacci
  entry and exit zones. The rules are in [docs/rules.md](docs/rules.md).
- Sends a Telegram message with new entry and exit signals and warnings on your positions, and a short market brief.
- Dashboard with these tabs:
  - **Outlook:** long-term verdict per market (Long, Wait, Short (defensive)) from trend and weekly count, plus breadth,
    rates, dollar, oil, gold and VIX.
  - **Scanner:** watchlist ranked by potential, and order ideas from the entry zones and from the deeper "Deep Zone"
    variant.
  - **Portfolio:** paper trading without real money. Six portfolios with the same starting capital: yours, three traded by
    the wave count and two simple rules without a count (trend following, relative strength) as a yardstick.
  - **Compare:** the ideas and the performance of all portfolios side by side.
  - **Evaluation:** live check of the forecasts and the monthly learning loop.
- Appearance: automatic, light, dark or terminal.

## Install

Needs Python 3.11 or newer and git.

### Windows (PowerShell)

```powershell
git clone https://github.com/Coding-Wast/elliott-wave-scanner.git
cd elliott-wave-scanner
powershell -ExecutionPolicy Bypass -File scripts\install_windows.ps1
```

The script creates the virtual environment, installs the program and puts the shortcut **"Elliott Wave Scanner"** on your
desktop. `-ExecutionPolicy Bypass` lets this one script run and changes no setting of your computer. Add `-Schedule` to
also run the daily run and the market brief automatically. If it picks no suitable Python, name one with
`-Python C:\path\to\python.exe`.

### Linux / macOS

```bash
git clone https://github.com/Coding-Wast/elliott-wave-scanner.git
cd elliott-wave-scanner
python3 -m venv .venv
.venv/bin/pip install -e .
```

There is no desktop shortcut here. For a server that runs by itself see [docs/raspberry-pi.md](docs/raspberry-pi.md).

## First start

**Windows:** double-click the desktop shortcut. The dashboard opens in your browser at http://127.0.0.1:8000; click
**"Update prices"** once to load the prices, which takes a while the first time. The minimised window is the running
program, closing it stops the dashboard.

**Linux / macOS:**

```bash
.venv/bin/elliott fetch        # load all prices, takes a while the first time
.venv/bin/elliott dashboard    # http://127.0.0.1:8000
```

No configuration is needed for this. Data is stored in `data/`; `ELLIOTT_DATA_DIR` moves the folder. If another program
already uses port 8000, start with `elliott dashboard --port 8001`.

## Running commands

The `elliott` command lives in the project's virtual environment, so a new terminal does not know it. Go to the project
folder first, then either name the path or activate the environment once per terminal window:

| | Windows (PowerShell) | Linux / macOS |
|---|---|---|
| With the path, always works | `.\.venv\Scripts\elliott.exe status` | `.venv/bin/elliott status` |
| Activate the environment | `.\.venv\Scripts\Activate.ps1` | `source .venv/bin/activate` |
| Then | `elliott status` | `elliott status` |

If PowerShell says that running scripts is disabled, use the path. Or allow local scripts for your account with
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, which loosens a Windows security setting.

To run the tests: `pip install -e ".[dev]"` in the activated environment, then `pytest`.

## Paper portfolio: how to get something to show

A new portfolio is empty. It fills up in three steps, no real money involved:

1. **Create it:** "Portfolio" tab, enter the starting capital, "Create paper portfolio".
2. **Place the first orders:** click **"Start daily run"** at the top (or run `elliott daily`). Creating the portfolio
   places no orders by itself. The run takes a few minutes; reload the page to see the waiting orders. The first run of a
   month also re-learns the score weights and keeps running much longer, the orders are there before that.
3. **Fill them:** an order is filled at the earliest with the candle of the day after it was placed. Once that trading day
   has closed, click **"Update prices"** or run the daily run again. Weekends and holidays delay this. Then positions,
   results and curves appear.

Keep the daily run going so that the portfolios keep trading: `scripts/install_windows.ps1 -Schedule` on Windows or
[on a server](docs/raspberry-pi.md). Your own portfolio ("You") only gets what you order yourself, with the form in the
Portfolio tab or the "Copy" buttons in the Scanner tab.

Fundamentals and ratings are loaded bit by bit by the daily run; `elliott fundamentals` loads them at once.

## Usage

Written for an activated environment, see [Running commands](#running-commands).

```bash
elliott fetch --symbol SAP.DE          # one asset
elliott fetch --group crypto           # one group
elliott status                         # stored data
elliott pivots ^GDAXI --last 10        # latest pivots as a table
elliott chart BTC/USDT --years 6       # check chart as PNG into data/charts/
elliott count SAP.DE --chart           # primary scenario, alternative and chart with waves
elliott count ^GSPC --as-of 2009-03-31 # count using data up to that day only
elliott scan                           # count all assets, top 20 by potential
elliott daily --dry-run                # daily run, show the message without sending
elliott daily                          # daily run with Telegram message
elliott market --dry-run               # show the market brief without sending
elliott outlook                        # write the outlook for the start page
elliott live                           # state of the live check
elliott learn                          # learn the weights anew (otherwise monthly)
elliott backup                         # back up as-of dates and versions
elliott restore                        # restore missing entries from the newest backup
elliott fundamentals                   # load outdated fundamentals
elliott bot                            # Telegram bot for /check SYMBOL and /live
elliott dashboard --bot                # dashboard and Telegram bot together
elliott backtest --workers 12          # test the counts over history
elliott backtest-report                # show the last backtest again
```

### Telegram (optional)

1. Create a bot with [@BotFather](https://t.me/BotFather).
2. Copy `.env.example` to `.env` and put the token into `TELEGRAM_BOT_TOKEN`.
3. Send your bot a message, run `elliott chat-id` and put the ID into `TELEGRAM_CHAT_ID`.

Without Telegram everything else works: the daily run prints its message into the log instead of sending it.
The bot only answers your own chat. The message shows what is new since the last run; details come with `/check SYMBOL`.

### Your positions (optional)

Copy `config/positions.example.yaml` to `config/positions.yaml` to get warnings for what you hold. `.env` and
`positions.yaml` stay local, they are in `.gitignore`.

### AI texts (optional)

A model writes the comments on fundamentals, the market brief and the outlook text. Everything else works without it, the
market brief is then a fixed line of figures. Choose the provider in `.env`:

| `ELLIOTT_LLM_PROVIDER` | What is used | News in the outlook |
|---|---|---|
| `claude` (default) | [Claude Code](https://claude.com/claude-code) (`claude -p`, Haiku), if installed and signed in | yes, by web search |
| `openai` | any service with an OpenAI-compatible `/chat/completions` interface | no |
| `off` | no AI texts at all | no |

**Claude:** nothing to set if Claude Code is signed in on this computer. On a server, run `claude setup-token` and set
`CLAUDE_CODE_OAUTH_TOKEN`. `ELLIOTT_LLM_MODEL` picks another Claude model.

**Another provider:** set the model, the address and the key. For example:

```
# OpenAI (the default address, so none is needed)
ELLIOTT_LLM_PROVIDER=openai
ELLIOTT_LLM_MODEL=name-of-a-model
ELLIOTT_LLM_API_KEY=your-key

# a local model with Ollama, no key
ELLIOTT_LLM_PROVIDER=openai
ELLIOTT_LLM_MODEL=name-of-a-pulled-model
ELLIOTT_LLM_BASE_URL=http://localhost:11434/v1
```

For Mistral, OpenRouter, Google and others, take the address of their OpenAI-compatible interface from their documentation
and put it into `ELLIOTT_LLM_BASE_URL`. A key is only sent over https or to your own computer.

- **What is sent:** market figures and the fundamentals of single assets, no positions and no portfolio data. The provider's
  terms and prices apply.
- **No news with other providers:** the outlook text then rests on the figures alone.
- **Quality:** the prompts were written for Claude Haiku and have not been tested with other models. A text containing a
  number that is not in its input is discarded, so weaker models lose their text more often. False statements without a
  number are not caught, the tables are what counts.

#### What the AI texts cost

Only the texts use AI. Counts, signals, orders, paper portfolios and the daily run do not, so with
`ELLIOTT_LLM_PROVIDER=off` the tool costs nothing to run.

With the `claude` command line on a Claude subscription nothing is billed per call; the calls count against the usage
limits of your plan. With an API key (`ANTHROPIC_API_KEY`) you pay per token. Set the model with
`ELLIOTT_LLM_MODEL`, the default is `claude-haiku-5-5`.

Estimated cost in US dollars with the Claude API:

| Model (`ELLIOTT_LLM_MODEL`) | Market brief | Outlook with news | Comment on one asset | Per month* |
|---|---|---|---|---|
| `claude-haiku-5-5` (default) | 0.0002 | 0.04 | 0.0005 | about 0.90 |
| `claude-sonnet-5-5` | 0.004 | 0.22 | 0.01 | about 5 |
| `claude-opus-5-5` | 0.009 | 0.41 | 0.02 | about 10 |
| `claude-fable-5-2` | 0.018 | 0.79 | 0.04 | about 19 |

\* 22 market briefs and 22 outlooks (one per stock market close, both run by `elliott market`) and 40 comments, which are
written when you open an asset's page or ask the Telegram bot, at most once a week per asset.

How these figures were made: one call of each kind was measured with Haiku 5.5 in December 2026, and the same token
counts were priced for the other models. Larger models may think and write more, or less, so treat them as a rough guide.
The outlook's news search is three web searches at 0.01 each plus their tokens. All calls leave your own Claude Code
settings, plugins and MCP servers out.

| Price per million tokens | Input | Cache write (1 h) | Cache read | Output |
|---|---|---|---|---|
| Haiku 5.5 (prompts up to 100,000 tokens) | 0.10 | 0.20 | 0.01 | 0.50 |
| Sonnet 5.5 | 2 | 4 | 0.10 | 10 |
| Opus 5.5 | 4 | 8 | 0.20 | 20 |
| Fable 5.2 | 8 | 16 | 0.20 | 40 |

Prices change; the current ones are on [Anthropic's pricing page](https://platform.claude.com/docs/en/about-claude/pricing).
With other providers (`openai`) their prices apply and there is no news search; a local model costs no fees.

### Scheduled runs

- **Raspberry Pi or Linux server:** [docs/raspberry-pi.md](docs/raspberry-pi.md)
- **Windows:** `scripts/install_windows.ps1 -Schedule` creates tasks at 08:00, 08:30 and 18:00.

## Configuration

- `config/universe.yaml`: the assets. Groups with the same `section` share a ranking list. Rebuild it when indices change
  with `pip install lxml requests` and `python scripts/build_universe.py`.
- `config/params.yaml`: all rules that can be tuned. Raise `version` on every change.

## How it behaves

- Prices are split-adjusted, not dividend-adjusted, like a normal chart. The running daily candle is discarded.
- The dashboard binds to localhost. Setting `ELLIOTT_HOST` opens it to your network and then requires a password
  (`elliott password`). It checks the host header against DNS rebinding and locks for 15 minutes after five failed logins.
  Never expose it to the internet.
- The paper portfolios run in euro using the daily EURUSD and EURHKD closes; crypto counts as USD. Orders fill at the
  earliest on the candle after the order, stop before target, 0.1% per buy and sell.
- The live check freezes a forecast per asset every 20 trading days, so it cannot be adjusted afterwards, see
  [docs/backtest.md](docs/backtest.md).
- The learning loop re-learns the score weights monthly in shadow mode, see [docs/learning-loop.md](docs/learning-loop.md).
- After every daily run the data that cannot be downloaded again is backed up to `ELLIOTT_BACKUP_DIR` (on Windows to
  OneDrive if unset). 14 days are kept.

## Backtest by market

**Long trades make money in almost every market, short trades lose in every one. No market and no side beats dip buying with
t of 2 or more.** Closest are the long zones in the S&P 100 (+0.1%, t 1.8).

As of 2026-11-07, parameter version 3, 57,603 as-of dates from 2005 to 2026, crypto from 2018. Regenerate with
`elliott backtest --workers 12`; `elliott backtest-report` shows the tables.

Zones: the price was inside the entry zone on the as-of date.

| Market | Side | Trades | Target reached | Mean per trade | Mean days | vs. random (t) | vs. dip buying (t) |
|---|---|---:|---:|---:|---:|---:|---:|
| Indices | Long | 92 | 35% | +12.3% | 166 | +12.7% (3.2) | −2.6% (−0.9) |
| Indices | Short | 251 | 10% | −10.8% | 219 | +0.2% (−0.0) | −2.7% (−2.5) |
| S&P 100 and Dow | Long | 2,956 | 37% | +18.0% | 207 | +8.2% (6.9) | +0.1% (1.8) |
| S&P 100 and Dow | Short | 3,337 | 16% | −7.5% | 163 | +1.8% (1.9) | −1.2% (−1.3) |
| DAX | Long | 1,144 | 28% | +5.0% | 199 | +3.4% (3.0) | −0.8% (0.6) |
| DAX | Short | 1,120 | 21% | −5.4% | 155 | +1.7% (1.9) | −0.8% (0.3) |
| Hang Seng | Long | 2,868 | 26% | +8.5% | 218 | +3.6% (3.0) | −2.7% (−1.8) |
| Hang Seng | Short | 1,392 | 24% | −3.7% | 125 | +3.5% (2.9) | +0.1% (0.2) |
| Precious metals | Long | 153 | 22% | −4.1% | 240 | −1.3% (−1.2) | −3.3% (−1.8) |
| Precious metals | Short | 84 | 31% | −0.7% | 127 | +1.2% (0.9) | +1.3% (0.7) |
| Crypto | Long | 421 | 25% | +14.9% | 176 | −2.1% (0.1) | −2.7% (−0.5) |
| Crypto | Short | 107 | 32% | −4.2% | 55 | −2.1% (−0.9) | −2.5% (−1.3) |

All signals: every count with bias long or short, whether or not the price is in a zone.

| Market | Side | Trades | Target reached | Mean per trade | Mean days | vs. random (t) | vs. dip buying (t) |
|---|---|---:|---:|---:|---:|---:|---:|
| Indices | Long | 546 | 45% | +6.8% | 166 | +1.3% (1.6) | −0.6% (−0.7) |
| Indices | Short | 362 | 13% | −13.1% | 253 | −2.7% (−1.9) | −2.8% (−0.8) |
| S&P 100 and Dow | Long | 10,309 | 45% | +12.4% | 182 | +2.9% (4.3) | −0.3% (0.5) |
| S&P 100 and Dow | Short | 6,387 | 15% | −12.4% | 217 | +0.0% (0.8) | −1.4% (−1.2) |
| DAX | Long | 3,834 | 39% | +6.1% | 188 | +2.0% (3.2) | −1.3% (−0.9) |
| DAX | Short | 3,008 | 19% | −10.8% | 238 | −1.6% (−1.4) | −2.3% (−1.3) |
| Hang Seng | Long | 6,815 | 36% | +8.8% | 197 | +0.7% (1.6) | −1.5% (0.1) |
| Hang Seng | Short | 4,985 | 23% | −14.6% | 217 | −1.5% (−0.2) | −4.6% (−3.9) |
| Precious metals | Long | 384 | 38% | +3.2% | 211 | −1.6% (−0.7) | −0.6% (0.3) |
| Precious metals | Short | 279 | 19% | −3.3% | 202 | −2.3% (−2.2) | +0.6% (0.0) |
| Crypto | Long | 908 | 30% | +19.5% | 173 | −0.6% (−0.7) | −2.6% (−0.5) |
| Crypto | Short | 688 | 17% | −43.2% | 142 | +1.2% (0.8) | −15.4% (−2.3) |

- **How to read it:** "Mean per trade" is the return after 0.2% costs. "vs. random" compares with an entry on a random day,
  "vs. dip buying" with a random day after an equally deep decline. Only the latter shows whether the wave count itself
  adds anything. The t-value averages per month first, so it can have a different sign than the mean.
- **Survivors:** the universe only contains today's index members. That lifts the long figures and depresses the short
  figures, so only the two right-hand columns are comparable.
- **Buy and hold,** average after 250 trading days: indices 10.1%, S&P 100 and Dow 16.8%, DAX 10.3%, Hang Seng 17.5%,
  precious metals 9.4%, crypto 101.7%.
- **Crypto** only contains coins that are among the largest today, so a short against them loses especially heavily.
  Precious metals are only four ETFs, the case numbers there are small.

Details are in [docs/backtest.md](docs/backtest.md).

## Feedback

Ideas, bug reports and results from your own runs are welcome: please open an issue. It is interesting to see what grows
out of this.

## License

[MIT](LICENSE) for the code of this project. Third-party components keep their own licenses, see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
