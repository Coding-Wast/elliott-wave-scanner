"use strict";

const view = document.getElementById("view");
const statusText = document.getElementById("status");
const refreshButton = document.getElementById("refresh");
const dailyButton = document.getElementById("daily");
const logoutButton = document.getElementById("logout");
const POLL_MS = 3000;
const RANGES = [["1Y", 1], ["3Y", 3], ["5Y", 5], ["Max", null]];
const DIGITS = [0, 2, 4].map((digits) => new Intl.NumberFormat("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits }));
// Same decimals as report.number so that chart and Telegram show the same figures.
const price = { format: (value) => DIGITS[Math.abs(value) >= 1000 ? 0 : Math.abs(value) >= 1 ? 1 : 2].format(value) };

const state = { section: null, openOnly: false, scanner: "watchlist", wasRunning: false, prefill: null };
let chart = null;
let marketCharts = [];  // weekly charts in the outlook
let detail = null;
let quotes = {};

// Builds DOM nodes. Text goes through textContent, data never ends up as HTML in the page.
function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes)) {
    if (key === "class") node.className = value;
    else if (key === "onclick") node.addEventListener("click", value);
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((child) => child !== null));
  return node;
}

// If the login has expired, for example after a server restart, go back to the sign-in page.
function checkLogin(response) {
  if (response.status === 401) {
    location.href = "/login";
    throw new Error("Please sign in.");
  }
}

async function postJson(url, body = {}) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "X-Requested-With": "dashboard", "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  checkLogin(response);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || `Status ${response.status}`);
  return data;
}

async function getJson(url) {
  const response = await fetch(url);
  checkLogin(response);
  const body = await response.json();
  if (!response.ok) throw new Error(body.detail || `Status ${response.status}`);
  return body;
}

function assetLink(symbol) {
  return `#/asset/${encodeURIComponent(symbol)}`;
}

function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function clearChart() {
  if (chart) chart.remove();
  chart = null;
  for (const item of marketCharts) item.remove();
  marketCharts = [];
}

/* Latest quotes from the last price download: display only, count and zones keep using the close. */

function showQuotes() {
  for (const node of document.querySelectorAll("[data-live]")) {
    const quote = quotes[node.dataset.live];
    node.title = quote ? "Quote at the last download and change from the last close" : "No quote newer than the last close";
    node.replaceChildren(...(quote
      ? [`${quote.price} (${quote.change})`, el("span", { class: "muted" }, quote.time)]
      : [node.dataset.empty ?? "-"]));
  }
}

/* Outlook */

const NO_PRICES = "No prices yet. Click “Update prices” or run 'elliott fetch', the first download takes a while.";

function outlookText(data) {
  const saved = data.text;
  if (!saved) {
    return el("section", { class: "card" }, el("h2", {}, "Outlook"),
      el("p", { class: "muted" }, "No text yet. It is written after the market brief or with 'elliott outlook'."));
  }
  return el("section", { class: "card" },
    el("h2", {}, `Outlook as of the close of ${saved.day}`),
    el("p", { class: "muted" }, "AI text; figures and verdicts are in the tables."
      + (saved.stale ? " There are newer prices since then, the text is older than the tables." : "")),
    el("div", { class: "outlook-body" }, el("div", { class: "prose" }, ...(saved.text
      ? saved.text.split(/\n+/).map((part) => el("p", {}, part))
      : [el("p", {}, "No text for this day: the call failed, or it contained numbers that are not in the data.")])),
    el("div", {}, el("h3", {}, "News"),
    saved.news.length
      ? el("ul", { class: "news" }, ...saved.news.map((item) => el("li", {},
        el("b", {}, item.topic), ` ${item.text} `,
        el("a", { href: item.url, target: "_blank", rel: "noopener noreferrer" }, item.host),
        el("span", { class: "muted" }, ` ${item.day}`))))
      : el("p", { class: "muted" }, "No usable news for this day."))),
  );
}

function marketOutlook(item) {
  return el("section", { class: "card market" },
    el("div", { class: "market-head" },
      el("h2", {}, el("a", { href: assetLink(item.symbol) }, item.name)),
      el("span", { class: `verdict ${item.verdict}` }, item.label),
      el("span", { class: "muted" }, `close ${item.close} on ${item.closeDay}`),
    ),
    el("p", {}, `Trend ${item.trend} · ${item.wave || "no weekly count"}`),
    el("p", {}, item.hint, item.invalidation === null ? "" : ` Count invalid from ${price.format(item.invalidation)}.`),
    item.broken ? el("p", { class: "warn" }, "Count invalid by now: the current close is beyond the level.") : null,
    el("div", { class: "market-chart", role: "img", "aria-label": `Weekly chart of ${item.name} with wave count` }),
  );
}

function drawMarket(host, item) {
  const small = LightweightCharts.createChart(host, {
    ...chartColors(),
    autoSize: true,
    localization: { locale: "en-US", priceFormatter: (value) => price.format(value) },
    rightPriceScale: { ...chartColors().rightPriceScale, mode: 1 },
    handleScroll: false,  // otherwise the chart would capture mouse wheel and finger while scrolling the page
    handleScale: false,
    crosshair: { mode: 0 },
  });
  marketCharts.push(small);
  const candles = small.addCandlestickSeries({
    upColor: cssVar("--up"), wickUpColor: cssVar("--up"), borderUpColor: cssVar("--up"),
    downColor: cssVar("--down"), wickDownColor: cssVar("--down"), borderDownColor: cssVar("--down"),
    priceLineVisible: false,
  });
  candles.setData(item.bars);
  if (item.points.length) {
    const waves = small.addLineSeries({
      color: cssVar("--wave"), lineWidth: 2, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false,
    });
    waves.setData(item.points.map((point) => ({ time: point.time, value: point.price })));
    waves.setMarkers(item.points.map((point) => ({
      time: point.time, position: point.kind === "high" ? "aboveBar" : "belowBar", shape: "circle", size: 0.5,
      color: cssVar("--wave"), text: point.label,
    })));
    candles.createPriceLine({ price: item.invalidation, title: "", color: cssVar("--invalid"), lineStyle: 2, lineWidth: 1, axisLabelVisible: true });
  }
  small.timeScale().fitContent();
}

function renderOutlook(data) {
  const trends = [
    el("section", { class: "card" }, el("h2", {}, "Market trends"),
      reportTable([["Market", false], ["1 month", true], ["3 months", true], ["12 months", true], ["vs 200 day average", true],
        ["from the high", true]], data.trends)),
    el("section", { class: "card" }, el("h2", {}, "Market breadth"),
      el("p", { class: "muted" }, "Share of stocks above their 200 day average."),
      reportTable([["Section", false], ["today", true], ["1 month ago", true], ["stocks", true]], data.breadth)),
    el("section", { class: "card" }, el("h2", {}, "Rates, dollar, oil, gold, VIX"),
      el("p", { class: "muted" }, "Interest rates change in percentage points (pp), everything else in percent."),
      reportTable([["Series", false], ["value", true], ["1 month", true], ["12 months", true]], data.macro)),
  ];
  view.replaceChildren(
    outlookText(data),
    ...(data.ready && !data.markets.length ? [el("p", { class: "empty" }, NO_PRICES)] : data.ready
      ? [
        el("p", { class: "muted" }, "A verdict only if trend and weekly count agree, as of the last weekly close. \"Short (defensive)\" means: no new longs."),
        el("div", { class: "markets" }, ...data.markets.map(marketOutlook)),
        el("div", { class: "legend below" }, legendItem("--up", "Rising", "box"), legendItem("--down", "Falling", "box"),
          legendItem("--wave", "Wave count"), legendItem("--invalid", "Invalidation", "dash")),
        ...trends,
      ]
      : [el("p", { class: "empty" }, "Computing verdicts and trends, this takes about half a minute.")]),
    el("section", { class: "card" }, el("h2", {}, "How good was the verdict so far?"),
      el("p", { class: "muted" }, data.history.note),
      reportTable([["Verdict", false], ["Cases", true], ["Mean", true], ["Median", true]],
        data.history.rows.map((row) => [row.label, row.cases.toLocaleString("en-US"), row.mean, row.median]))),
  );
  const hosts = view.querySelectorAll(".market-chart");
  data.markets.forEach((item, index) => drawMarket(hosts[index], item));
}

/* Overview */

function tile(value, label) {
  return el("div", { class: "tile" }, el("strong", {}, String(value)), el("span", {}, label));
}

// Mini chart without axes: price history, entry zone as a band, last price as a dot.
function sparkline(symbol, spark) {
  const width = 120;
  const height = 32;
  const pad = 3;
  const svg = (tag, attributes) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
    return node;
  };
  const values = [...spark.closes, ...(spark.entry || [])];
  const low = Math.min(...values);
  const span = Math.max(...values) - low || 1;
  const x = (index) => pad + (index / Math.max(1, spark.closes.length - 1)) * (width - 2 * pad);
  const y = (value) => height - pad - ((value - low) / span) * (height - 2 * pad);
  const label = `${symbol}: ${spark.change} since ${spark.since}`;
  const root = svg("svg", { class: "spark", viewBox: `0 0 ${width} ${height}`, width, height, role: "img", "aria-label": label });
  const hint = svg("title", {});
  hint.textContent = label;
  root.append(hint);
  if (spark.entry) {
    root.append(svg("rect", { class: "spark-zone", x: 0, width, y: y(spark.entry[1]), height: y(spark.entry[0]) - y(spark.entry[1]) }));
  }
  root.append(svg("polyline", { class: "spark-line", points: spark.closes.map((value, index) => `${x(index)},${y(value)}`).join(" ") }));
  const last = spark.closes.length - 1;
  root.append(svg("circle", { class: "spark-dot", cx: x(last), cy: y(spark.closes[last]), r: 2.5 }));
  return root;
}

function watchTable(rows) {
  const head = ["Asset", "History", "Close", "Latest", "Wave", "Score", "Rating", "Potential", "Risk", "Duration", "Entry zone"];
  const numeric = new Set(["Close", "Latest", "Score", "Potential", "Risk", "Duration"]);
  return el("div", { class: "scroll" }, el("table", {},
    el("thead", {}, el("tr", {}, ...head.map((text) => el("th", { class: numeric.has(text) ? "num" : "" }, text)))),
    el("tbody", {}, ...rows.map((row) => el("tr", {},
      el("td", {}, el("a", { href: assetLink(row.symbol) }, row.symbol), el("span", { class: "muted" }, row.name)),
      el("td", { class: "spark-cell" }, sparkline(row.symbol, row.spark)),
      el("td", { class: "num" }, row.close, el("span", { class: "muted" }, row.asOf)),
      el("td", { class: "num", "data-live": row.symbol }, "-"),
      el("td", {}, row.wave),
      el("td", { class: "num" }, String(row.score)),
      el("td", {}, row.basis),
      el("td", { class: "num" }, row.potential),
      el("td", { class: "num" }, row.risk),
      el("td", { class: "num" }, row.timing),
      el("td", { class: row.open ? "open" : "muted" }, row.zone),
    ))),
  ));
}

function signalList(title, rows) {
  if (!rows.length) return null;
  return el("details", {},
    el("summary", {}, `${title} (${rows.length})`),
    el("div", { class: "scroll" }, el("table", {},
      el("thead", {}, el("tr", {}, el("th", {}, "Asset"), el("th", { class: "num" }, "Price"), el("th", {}, "Signal"))),
      el("tbody", {}, ...rows.map((row) => el("tr", {},
        el("td", {}, el("a", { href: assetLink(row.symbol) }, row.symbol), el("span", { class: "muted" }, row.name)),
        el("td", { class: "num" }, row.close),
        el("td", {}, row.text),
      ))),
    )),
  );
}

function sectionCard(section) {
  const pick = (rows) => (state.openOnly ? rows.filter((row) => row.open) : rows);
  const long = pick(section.long);
  const short = pick(section.short);
  return el("section", { class: "card" },
    el("h2", {}, section.title),
    long.length ? el("h3", {}, `Long (${long.length})`) : null,
    long.length ? watchTable(long) : null,
    short.length ? el("h3", {}, `Short (${short.length})`) : null,
    short.length ? watchTable(short) : null,
    long.length || short.length ? null : el("p", { class: "muted" }, "No candidates"),
    signalList("Price in the entry zone", section.entries),
    signalList("Price in the exit zone", section.exits),
  );
}

function positionsCard(positions) {
  return el("section", { class: "card" },
    el("h2", {}, "Your positions"),
    el("div", { class: "scroll" }, el("table", {},
      el("thead", {}, el("tr", {}, ...["Asset", "Close", "Latest", "Since entry", "Wave", "Warning"].map((text) => el("th", {}, text)))),
      el("tbody", {}, ...positions.map((row) => el("tr", {},
        el("td", {}, el("a", { href: assetLink(row.symbol) }, row.symbol)),
        el("td", {}, row.close || "-"),
        el("td", { "data-live": row.symbol }, "-"),
        el("td", {}, row.gain || "-"),
        el("td", {}, row.wave || "-"),
        el("td", { class: row.warnings.length ? "warn" : "muted" }, row.warnings.join(", ") || "none"),
      ))),
    )),
  );
}

const SCANNERS = [["watchlist", "Watchlist"], ["entry_zones", "Entry zones"], ["deep_zone", "Deep Zone"]];

function scannerChoice(data) {
  return el("div", { class: "filters", role: "group", "aria-label": "Scanner" },
    el("span", { class: "muted" }, "Scanner:"),
    ...SCANNERS.map(([name, label]) => el("button", {
      type: "button",
      "aria-pressed": String(state.scanner === name),
      onclick: () => { state.scanner = name; renderScanner(data); },
    }, label)),
  );
}

async function renderScanner(data) {
  if (state.scanner === "watchlist") { renderOverview(data); return; }
  const chosen = state.scanner;
  const label = SCANNERS.find(([name]) => name === chosen)[1];
  let body;
  try {
    const { rows } = await getJson(`/api/ideas?scanner=${chosen}`);
    body = rows.length ? ideasTable(rows, label) : el("p", { class: "muted" }, "No candidates");
  } catch (error) {
    body = el("p", { class: "error" }, error.message);
  }
  // another scanner or tab may have been chosen in the meantime
  if (state.scanner !== chosen || location.hash !== "#/scanner") return;
  view.replaceChildren(scannerChoice(data), el("section", { class: "card" },
    el("h2", {}, `Possible orders: ${label}`),
    el("p", { class: "muted" }, "As of today, regardless of whether the scanner portfolio has room. Sorted by score as in the portfolio."),
    body,
  ));
}

// Besides today's state a pending order can also be copied exactly as it sits in the scanner portfolio.
function ideaButtons(row, label) {
  const button = (text, title, fields) => el("button", {
    type: "button",
    title: `${title} The quantity matches the share the scanner portfolios use per position.`,
    onclick: () => {
      state.prefill = { ...fields, source: `Scanner: ${label}` };
      location.hash = `#/portfolio/${encodeURIComponent(row.symbol)}`;
    },
  }, text);
  return el("div", { class: "row-actions" },
    button("Copy", "Fills your order form with today's state.", row),
    row.held?.copy ? button("Copy pending order", "Fills the order form with the scanner portfolio's pending order.", row.held.copy) : null);
}

function ideasTable(rows, label) {
  const number = (value) => (value === null ? "-" : price.format(value));
  const day = (value) => (value || "-");
  const frozen = (row) => {
    const held = row.held;
    if (!held) return null;
    const same = (a, b) => (a === null || b === null ? a === b : price.format(a) === price.format(b));
    if (same(held.stopLoss, row.stopLoss) && same(held.takeProfit, row.takeProfit)
      && (row.status !== "order pending"
        || (same(held.price, row.price) && held.validUntil === row.validUntil && held.maxBars === row.maxBars))) return null;
    const entry = held.price === null ? "" : `price ${number(held.price)}, `;
    const rest = row.status === "order pending" ? `, until ${day(held.validUntil)}, ${held.maxBars} days` : "";
    return el("span", { class: "muted block" }, `there: ${entry}stop ${number(held.stopLoss)}, target ${number(held.takeProfit)}${rest}`);
  };
  return tableOf([["Asset", false], ["", false], ["Side", false], ["Order", false], ["Price", true], ["Stop", true], ["Target", true],
    ["Valid until", false], ["Max duration", true], ["Score", true], ["In scanner portfolio", false]],
  rows.map((row) => el("tr", {},
    rowLink(row),
    el("td", {}, ideaButtons(row, label)),
    el("td", {}, row.side === "long" ? "Long" : "Short"),
    el("td", {}, row.kind === "limit" ? "Limit" : "Market"),
    el("td", { class: "num" }, number(row.price)),
    el("td", { class: "num" }, number(row.stopLoss)),
    el("td", { class: "num" }, number(row.takeProfit)),
    el("td", {}, day(row.validUntil)),
    el("td", { class: "num" }, `${row.maxBars} days`),
    el("td", { class: "num" }, String(row.score)),
    el("td", {}, row.status, frozen(row)),
  )));
}

function renderOverview(data) {
  const all = data.sections.flatMap((section) => [...section.long, ...section.short]);
  const sections = data.sections.filter((section) => !state.section || section.title === state.section);
  const chip = (label, value) => el("button", {
    type: "button",
    "aria-pressed": String(state.section === value),
    onclick: () => { state.section = value; renderOverview(data); },
  }, label);
  const openOnly = el("input", { type: "checkbox", id: "open-only" });
  openOnly.checked = state.openOnly;
  openOnly.addEventListener("change", () => { state.openOnly = openOnly.checked; renderOverview(data); });
  quotes = data.quotes;

  view.replaceChildren(
    scannerChoice(data),
    data.market ? el("p", { class: "muted" }, data.market) : "",
    el("div", { class: "tiles" },
      tile(data.asOf || "-", "Prices as of"),
      tile(`${data.counted} / ${data.total}`, "assets counted"),
      tile(data.sections.reduce((sum, section) => sum + section.long.length, 0), "long candidates"),
      tile(data.sections.reduce((sum, section) => sum + section.short.length, 0), "short candidates"),
      tile(all.filter((row) => row.open).length, "price in entry zone"),
    ),
    el("div", { class: "filters" },
      chip("All", null),
      ...data.sections.map((section) => chip(section.title, section.title)),
      el("label", { for: "open-only" }, openOnly, " Only price in entry zone"),
    ),
    data.positions.length ? positionsCard(data.positions) : "",
    ...(data.counted ? sections.map(sectionCard) : [el("p", { class: "empty" }, data.step ? "Counting, this takes about half a minute." : NO_PRICES)]),
  );
  showQuotes();
}

/* Detail page */

function chartColors() {
  return {
    layout: {
      background: { color: cssVar("--surface") },
      textColor: cssVar("--text-2"),
      fontFamily: cssVar("--font"),
    },
    grid: { vertLines: { visible: false }, horzLines: { color: cssVar("--line") } },
    rightPriceScale: { borderColor: cssVar("--line") },
    timeScale: { borderColor: cssVar("--line") },
  };
}

function levels(scenario) {
  const { zone, invalidation } = scenario;
  const rows = [];
  if (zone.entry) rows.push(["Entry", zone.entry[0], "--entry", 0], ["Entry", zone.entry[1], "--entry", 0]);
  if (zone.exit) rows.push(["Exit", zone.exit[0], "--text", 0], ["Exit", zone.exit[1], "--text", 0]);
  rows.push(["Invalidation", invalidation, "--invalid", 2]);
  if (zone.stop !== invalidation) rows.push(["Stop", zone.stop, "--invalid", 1]);
  return rows;
}

function drawScenario(candles, waveLine, scenario) {
  for (const line of detail.priceLines) candles.removePriceLine(line);
  detail.priceLines = [];
  waveLine.setData([]);
  waveLine.setMarkers([]);
  if (!scenario) return;

  const lines = levels(scenario);
  detail.priceLines = lines.map(([title, value, color, lineStyle]) => candles.createPriceLine({
    price: value, title, color: cssVar(color), lineStyle, lineWidth: 1, axisLabelVisible: true,
  }));
  waveLine.setData(scenario.points.map((point) => ({ time: point.time, value: point.price })));
  waveLine.setMarkers(scenario.points.map((point) => ({
    time: point.time,
    position: point.kind === "high" ? "aboveBar" : "belowBar",
    shape: "circle",
    size: 0.5,
    color: cssVar("--wave"),
    text: point.label,
  })));
  // the scale should also show zones far from the price
  const values = lines.map((line) => line[1]);
  candles.applyOptions({
    autoscaleInfoProvider: (original) => {
      const range = original();
      if (!range || !range.priceRange) return range;
      return {
        ...range,
        priceRange: {
          minValue: Math.min(range.priceRange.minValue, ...values),
          maxValue: Math.max(range.priceRange.maxValue, ...values),
        },
      };
    },
  });
}

function showRange(data, years) {
  const scale = chart.timeScale();
  if (years === null) { scale.fitContent(); return; }
  const last = data.bars[data.bars.length - 1].time;
  const from = new Date(last);
  from.setFullYear(from.getFullYear() - years);
  scale.setVisibleRange({ from: from.toISOString().slice(0, 10), to: last });
}

function defaultYears(data, scenario) {
  // shows at least the whole count
  if (!scenario || !scenario.points.length) return 3;
  const age = (new Date(data.bars[data.bars.length - 1].time) - new Date(scenario.points[0].time)) / 31557600000;
  return Math.max(1, Math.ceil(age * 1.15));
}

function readoutFor(bar) {
  const cell = (label, value) => [label + " ", el("b", {}, price.format(value))];
  return [...cell("O", bar.open), ...cell("H", bar.high), ...cell("L", bar.low), ...cell("C", bar.close)];
}

function buildChart(data, scenario, logScale) {
  clearChart();
  const host = document.getElementById("chart");
  chart = LightweightCharts.createChart(host, {
    ...chartColors(),
    autoSize: true,
    localization: { locale: "en-US", priceFormatter: (value) => price.format(value) },
    rightPriceScale: { ...chartColors().rightPriceScale, mode: logScale ? 1 : 0 },
    timeScale: { ...chartColors().timeScale, rightOffset: 6 },
    crosshair: { mode: 0 },
  });
  const candles = chart.addCandlestickSeries({
    upColor: cssVar("--up"), wickUpColor: cssVar("--up"), borderUpColor: cssVar("--up"),
    downColor: cssVar("--down"), wickDownColor: cssVar("--down"), borderDownColor: cssVar("--down"),
    priceLineVisible: false,
  });
  candles.setData(data.bars);
  const waveLine = chart.addLineSeries({
    color: cssVar("--wave"), lineWidth: 2, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false,
  });

  const readout = document.getElementById("readout");
  const last = data.bars[data.bars.length - 1];
  readout.replaceChildren(...readoutFor(last));
  chart.subscribeCrosshairMove((param) => {
    const bar = param.seriesData && param.seriesData.get(candles);
    readout.replaceChildren(...readoutFor(bar || last));
  });

  detail.priceLines = [];
  drawScenario(candles, waveLine, scenario);
  showRange(data, defaultYears(data, scenario));
  detail.candles = candles;
  detail.waveLine = waveLine;
}

function levelsTable(scenario) {
  const rows = levels(scenario).sort((a, b) => b[1] - a[1]);
  return el("table", { class: "levels" },
    el("tbody", {}, ...rows.map(([title, value]) => el("tr", {}, el("td", {}, title), el("td", {}, price.format(value))))));
}

function scenarioCard(scenario) {
  if (!scenario) return el("section", { class: "card" }, el("p", { class: "muted" }, "No count for this asset."));
  const facts = [
    ["Score", String(scenario.score)],
    ["Bias", scenario.bias],
    ["Potential", scenario.potential || "-"],
    ["Risk", scenario.risk || "-"],
    ["Horizon", `${scenario.horizonDays} days`],
    ["Entry zone", scenario.zone.position],
    ["Targets", scenario.zone.exitState],
  ];
  return el("section", { class: "card" },
    el("h2", {}, scenario.title),
    el("p", { class: "scenario-text" }, scenario.text),
    el("table", { class: "levels" }, el("tbody", {}, ...facts.map(([label, value]) => el("tr", {}, el("td", {}, label), el("td", {}, value))))),
    scenario.timing ? el("p", { class: "muted" }, scenario.timing) : null,
    proposalBlock(scenario),
    el("h3", {}, "Levels in the chart"),
    levelsTable(scenario),
  );
}

function proposalText(proposal) {
  const side = proposal.side === "long" ? "Long" : "Short";
  const entry = proposal.kind === "limit" ? `Limit ${price.format(proposal.price)}` : "Market";
  return `${side} ${entry}, stop ${price.format(proposal.stopLoss)}, target ${price.format(proposal.takeProfit)}`;
}

// Pre-fills the order form in the portfolio. The order is only placed there, after a look at quantity and prices.
function proposalBlock(scenario) {
  const proposal = scenario.proposal;
  if (!proposal || !detail) return el("p", { class: "muted small" }, "No order suggestion: target or stop are already behind the price.");
  const symbol = detail.data.symbol;
  return el("div", { class: "proposal" },
    el("p", { class: "small" }, `Suggestion: ${proposalText(proposal)}. ${proposal.basis}.`),
    el("button", {
      type: "button",
      onclick: () => {
        state.prefill = { ...proposal, symbol, source: scenario.title };
        location.hash = `#/portfolio/${encodeURIComponent(symbol)}`;
      },
    }, "Use as order"),
  );
}

function fundamentalsCard(data) {
  if (!data.fundamentals) {
    return el("section", { class: "card" }, el("h2", {}, "Fundamentals"), el("p", { class: "muted" }, "There are none for this asset."));
  }
  const { rows, comment, fetched } = data.fundamentals;
  const text = el("p", { class: "scenario-text" }, comment || "Writing comment …");
  if (!comment) {
    const query = new URLSearchParams({ symbol: data.symbol });
    fetch(`/api/comment?${query}`, { method: "POST", headers: { "X-Requested-With": "dashboard" } })
      .then((response) => response.json())
      .then((body) => { text.textContent = body.comment || "No comment available."; })
      .catch(() => { text.textContent = "No comment available."; });
  }
  return el("section", { class: "card" },
    el("h2", {}, "Fundamentals"),
    text,
    el("table", { class: "levels" }, el("tbody", {}, ...rows.map(([label, value]) => el("tr", {}, el("td", {}, label), el("td", {}, value))))),
    el("p", { class: "muted small" }, `As of ${fetched}. Rule based, not tested against prices. Comment by an AI, from these figures alone.`),
  );
}

function legendItem(color, label, extra = "") {
  const key = el("i", { class: extra, style: `border-color:${cssVar(color)};background:${extra.includes("box") ? cssVar(color) : "none"}` });
  return el("span", {}, key, label);
}

function legendItems(scenario) {
  const items = [legendItem("--up", "Rising", "box"), legendItem("--down", "Falling", "box")];
  if (!scenario) return items;
  items.push(legendItem("--wave", "Wave count"));
  if (scenario.zone.entry) items.push(legendItem("--entry", "Entry"));
  if (scenario.zone.exit) items.push(legendItem("--text", "Exit"));
  items.push(legendItem("--invalid", "Invalidation", "dash"));
  if (scenario.zone.stop !== scenario.invalidation) items.push(legendItem("--invalid", "Stop", "dot"));
  return items;
}

function renderDetail(data) {
  detail = { data, index: 0, logScale: true, priceLines: [] };
  const scenarios = data.scenarios;
  const current = () => scenarios[detail.index] || null;
  const side = el("div", {}, scenarioCard(current()));
  const legend = el("div", { class: "legend" }, ...legendItems(current()));

  const pressed = (group, active) => {
    for (const button of group.children) button.setAttribute("aria-pressed", String(button === active));
  };
  const buttonGroup = (items, onPick) => {
    const group = el("div", { class: "group" });
    for (const [label, value, active] of items) {
      const button = el("button", { type: "button", "aria-pressed": String(Boolean(active)) }, label);
      button.addEventListener("click", () => { pressed(group, button); onPick(value); });
      group.append(button);
    }
    return group;
  };

  const frames = buttonGroup(
    [["Day", "1d", data.timeframe === "1d"], ["Week", "1w", data.timeframe === "1w"]],
    (frame) => loadDetail(data.symbol, frame),
  );
  const ranges = buttonGroup(RANGES.map(([label, years]) => [label, years, false]), (years) => showRange(data, years));
  const scale = buttonGroup([["Log", true, true], ["Linear", false, false]], (logScale) => {
    detail.logScale = logScale;
    chart.priceScale("right").applyOptions({ mode: logScale ? 1 : 0 });
  });
  const picker = scenarios.length > 1
    ? buttonGroup(scenarios.map((item, index) => [item.title, index, index === 0]), (index) => {
      detail.index = index;
      drawScenario(detail.candles, detail.waveLine, current());
      side.replaceChildren(scenarioCard(current()));
      legend.replaceChildren(...legendItems(current()));
    })
    : null;

  view.replaceChildren(
    el("div", { class: "detail-head" },
      el("a", { class: "back", href: "#/scanner" }, "← Overview"),
      el("h1", {}, data.symbol),
      el("span", { class: "muted" }, `${data.name} · ${data.section} · close ${data.close} on ${data.asOf}`),
      el("span", { "data-live": data.symbol, "data-empty": "" }),
      el("a", { class: "order-link", href: `#/portfolio/${encodeURIComponent(data.symbol)}` }, "Order in paper portfolio"),
    ),
    el("div", { class: "layout" },
      el("section", { class: "card" },
        el("div", { class: "controls" }, frames, ranges, scale, picker),
        el("div", { id: "readout" }),
        el("div", { id: "chart" }),
        legend,
      ),
      el("div", {}, side, fundamentalsCard(data)),
    ),
  );
  buildChart(data, current(), detail.logScale);
  quotes = data.quotes;
  showQuotes();
}

async function loadDetail(symbol, timeframe) {
  const at = location.hash;
  const query = new URLSearchParams({ symbol });
  if (timeframe) query.set("timeframe", timeframe);
  try {
    const data = await getJson(`/api/asset?${query}`);
    if (location.hash === at) renderDetail(data);
  } catch (error) {
    clearChart();
    view.replaceChildren(el("p", { class: "empty" }, error.message), el("p", { class: "empty" }, el("a", { href: "#/scanner" }, "To the overview")));
  }
}

/* Evaluation */

function reportTable(heads, rows) {
  return el("div", { class: "scroll" }, el("table", {},
    el("thead", {}, el("tr", {}, ...heads.map(([label, numeric]) => el("th", numeric ? { class: "num" } : {}, label)))),
    el("tbody", {}, ...rows.map((cells) => el("tr", {}, ...cells.map((cell, i) =>
      el("td", heads[i][1] ? { class: "num" } : {}, cell ?? "–"))))),
  ));
}

const RESULT_HEADS = [["Trades", true], ["Target hit", true], ["Avg per trade", true], ["vs dip buying", true], ["t", true]];

function resultCells(row) {
  return [row.rated, row.target, row.ret, row.dip, row.t];
}

function liveCard(data) {
  const heads = [["Candidate", false], ["Signals", true], ...RESULT_HEADS, ["Status", false]];
  const rows = data.candidates.map((row) =>
    [row.name, row.signals, ...resultCells(row), row.passed ? "passed" : "open"]);
  return el("section", { class: "card" },
    el("h2", {}, `Live check version ${data.version}`),
    el("p", { class: "muted" }, `Bar: ${data.hurdle}. A trade only counts once its maximum duration of 40 to 500 trading days is over; figures appear from 30 trades.`),
    rows.length ? reportTable(heads, rows) : el("p", { class: "muted" }, "No as-of dates yet."),
  );
}

function versionsCard(data) {
  const heads = [["Version", true], ["Learned on", false], ["Walk-forward: trades", true], ["Months", true],
    ["better than reference", true], ["t", true], ["Bar", false], ["Live: as-of dates", true], ["scored", true],
    ["better than reference", true], ["t", true], ["Status", false]];
  const rows = data.versions.map((row) => [row.version, row.created, row.walk.trades, row.walk.months, row.walk.better,
    row.walk.t, row.walk.passed ? "passed" : "not passed", row.live.frozen, row.live.rated, row.live.better,
    row.live.t, row.live.state]);
  const changes = data.versions.filter((row) => row.changes.length).map((row) => el("details", {},
    el("summary", {}, `Weights of version ${row.version}: ${row.changes.length} changed`),
    reportTable([["Weight", false], ["Reference", true], ["learned", true]],
      row.changes.map((change) => [change.name, change.before, change.after])),
  ));
  return el("section", { class: "card" },
    el("h2", {}, "Learning loop"),
    el("p", { class: "muted" }, `Learned anew every month, every version runs in shadow mode. Telegram and scanner stay on the reference. Bars: walk-forward ${data.walkHurdle}, live ${data.liveHurdle}.`),
    rows.length ? reportTable(heads, rows) : el("p", { class: "muted" }, "No learned version yet. The first one is created in the next daily run."),
    ...changes,
  );
}

function marketCard(title, note, rows) {
  const heads = [["Market and side", false], ["Signals", true], ...RESULT_HEADS];
  return el("section", { class: "card" }, el("h2", {}, title), el("p", { class: "muted" }, note),
    reportTable(heads, rows.map((row) => [row.name, row.signals, ...resultCells(row)])));
}

function renderReport(data) {
  const progress = data.progress;
  view.replaceChildren(
    el("div", { class: "tiles" },
      tile(data.version, "reference version"),
      tile(data.since ?? "–", "live since"),
      tile(progress?.frozen ?? 0, "as-of dates frozen"),
      tile(progress?.rated ?? 0, "trades scored"),
      tile(progress ? `${progress.targets} / ${progress.stops}` : "–", "early target / stop, not scored yet"),
      tile(data.versions.length, "learned versions"),
    ),
    liveCard(data),
    versionsCard(data),
    data.markets.length ? marketCard("Live by market", "The same split as in the backtest, from the frozen as-of dates.", data.markets) : null,
    data.backtest ? marketCard("Backtest by market", `Reference, ${data.backtest.from} to ${data.backtest.to}, ${data.backtest.days.toLocaleString("en-US")} as-of dates. Survivors only; the column against dip buying is what counts.`, data.backtest.markets) : null,
  );
}

async function loadReport() {
  const at = location.hash;
  view.replaceChildren(el("p", { class: "empty" }, "Computing evaluation …"));
  try {
    const data = await getJson("/api/report");
    if (location.hash === at) renderReport(data);
  } catch (error) {
    view.replaceChildren(el("p", { class: "empty" }, error.message));
  }
}

/* Paper portfolio */

const DEPOT_COLORS = Object.fromEntries(["you", "watchlist", "entry_zones", "trend", "strength", "deep_zone"].map((name) => [name, `--depot-${name}`]));

function field(label, control) {
  return el("label", {}, label, control);
}

function input(name, attributes = {}) {
  return el("input", { name, type: "number", step: "any", min: "0", ...attributes });
}

function select(name, options) {
  return el("select", { name }, ...options.map(([key, label]) => el("option", { value: key }, label)));
}

async function depotCall(url, body, message) {
  try {
    await postJson(url, body);
    await loadDepot(null);
  } catch (error) {
    message.textContent = error.message;
  }
}

function startCard() {
  const capital = input("capital", { value: "100000", min: "1" });
  const message = el("p", { class: "error", role: "alert" });
  const form = el("form", { class: "order-form" },
    field("Starting capital in euro", capital),
    el("div", { class: "form-actions" }, el("button", { type: "submit" }, "Create paper portfolio")),
  );
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    depotCall("/api/depot/start", { capital: capital.value }, message);
  });
  return el("section", { class: "card" },
    el("h2", {}, "No paper portfolio yet"),
    el("p", { class: "muted" }, "One click creates six portfolios with the same starting capital: yours, three in which the scanner trades by the Elliott count (watchlist, entry zones and Deep Zone) and two with simple rules without a count as a yardstick (trend following and relative strength). Then the order form, the portfolios and their history appear here. No real money. After creating it, click “Start daily run” once: only then do the scanner portfolios place their first orders."),
    form,
    message,
  );
}

// shown until the first position exists: an empty portfolio does not explain by itself what has to happen next
function nextStepsCard(depots) {
  if (depots.some((depot) => depot.positions.length || depot.closed.length)) return "";
  const waiting = depots.some((depot) => depot.orders.length);
  return el("section", { class: "card" },
    el("h2", {}, waiting ? "Orders are waiting to be filled" : "Next step: start the daily run"),
    el("ol", {},
      el("li", {}, waiting
        ? "Done: the daily run has placed the orders, you find them below."
        : "Click “Start daily run” at the top. It places the first orders of the scanner and rule portfolios. This takes a few minutes; the first run of a month also learns the score weights and takes much longer. Reload the page to see the orders."),
      el("li", {}, "An order is filled at the earliest with the next day's candle. Once that trading day has closed, click “Update prices” or run the daily run again. Weekends and holidays delay this."),
      el("li", {}, "From then on the positions, their results and the curves appear here. Schedule the daily run so that it happens by itself, see the README."),
    ),
    el("p", { class: "muted" }, "Your own portfolio (“You”) only gets what you order yourself: use “New order” below or the “Copy” buttons in the Scanner tab."),
  );
}

function orderCard(data, symbol) {
  const known = new Map(data.assets.map((asset) => [asset.symbol, asset]));
  const symbolInput = el("input", { name: "symbol", type: "text", list: "depot-assets", value: symbol || "", required: "", autocomplete: "off" });
  const kind = select("kind", [["market", "Market (next open)"], ["limit", "Limit"], ["stop", "Stop"]]);
  const priceInput = input("price");
  const hint = el("span", { class: "muted small-hint" });
  const message = el("p", { class: "error", role: "alert" });

  const update = () => {
    priceInput.disabled = kind.value === "market";
    const asset = known.get(symbolInput.value.trim());
    hint.textContent = asset && asset.close !== null ? `${asset.symbol}: close ${price.format(asset.close)} ${asset.currency}` : "";
  };
  symbolInput.addEventListener("input", update);
  kind.addEventListener("change", update);

  const form = el("form", { class: "order-form" },
    el("datalist", { id: "depot-assets" }, ...data.assets.map((asset) => el("option", { value: asset.symbol }, asset.name))),
    field("Asset", symbolInput),
    field("Direction", select("side", [["long", "Buy (long)"], ["short", "Sell short"]])),
    field("Order type", kind),
    field("Limit or stop price", priceInput),
    field("Quantity", input("quantity", { required: "" })),
    field("Stop loss", input("stopLoss")),
    field("Price target", input("takeProfit")),
    field("Valid until (empty: unlimited)", el("input", { name: "validUntil", type: "date" })),
    field("Max duration in trading days (empty: none)", el("input", { name: "maxBars", type: "number", min: "1", step: "1" })),
    el("label", { class: "check" }, el("input", { name: "partial", type: "checkbox" }),
      " At +10% sell half and move the stop to entry"),
    el("fieldset", {},
      el("legend", {}, "Your count, for comparison with the scanner"),
      field("Current wave", select("wave", [["", "–"], ...data.waves.map((wave) => [wave, wave])])),
      field("Invalidation", input("invalidation")),
      field("Target", input("target")),
      field("Note", el("input", { name: "note", type: "text", maxlength: "500" })),
    ),
    el("div", { class: "form-actions" }, el("button", { type: "submit" }, "Place order"), hint),
  );
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    depotCall("/api/depot/order", Object.fromEntries(new FormData(form)), message);
  });
  const adopted = applyPrefill(form, data);
  update();
  if (adopted) form.append(adopted);
  return el("section", { class: "card", id: "order" },
    el("h2", {}, "New order"),
    el("p", { class: "muted" }, `Orders are filled in the daily run and on price download, at the earliest with the candle after today. Prices in the asset's currency, costs ${data.fees} per buy and sell. If stop and target are touched on the same day, the stop counts.`),
    form,
    message,
  );
}

// Input fields with at most 2 decimals. Below 1 it stays 4, otherwise DOGE 0.0513 would become a stop at 0.05.
function fieldNumber(value) {
  return value === null || value === undefined ? value : Number(value.toFixed(Math.abs(value) >= 1 ? 2 : 4));
}

function roundQuantity(value) {
  return value >= 10 ? Math.floor(value) : fieldNumber(value);
}

// Copies a suggestion into the form. Without a quantity the same share of the portfolio as in the scanner ones applies.
function applyPrefill(form, data) {
  const prefill = state.prefill;
  state.prefill = null;
  if (!prefill) return null;
  const asset = data.assets.find((item) => item.symbol === prefill.symbol);
  const own = data.depots.find((depot) => depot.name === "you");
  let quantity = prefill.quantity;
  const reference = prefill.price || prefill.reference || (asset && asset.close);
  if (!quantity && own && asset && reference) quantity = own.amount * data.rates[asset.currency] / reference;
  const values = { symbol: prefill.symbol, side: prefill.side, kind: prefill.kind, price: fieldNumber(prefill.price),
    stopLoss: fieldNumber(prefill.stopLoss), takeProfit: fieldNumber(prefill.takeProfit), quantity: quantity && roundQuantity(quantity),
    validUntil: prefill.validUntil, maxBars: prefill.maxBars };
  for (const [name, value] of Object.entries(values)) {
    if (value !== null && value !== undefined) form.elements[name].value = value;
  }
  form.elements.partial.checked = Boolean(prefill.partial);
  const source = el("input", { type: "hidden", name: "source", value: prefill.source });
  const drop = el("button", { type: "button" }, "Count as my own order");
  const note = el("div", { class: "form-actions adopted" },
    source,
    el("span", {}, `Copied from: ${prefill.source}. Evaluated separately from your own orders.`),
    drop,
  );
  drop.addEventListener("click", () => note.remove());
  return note;
}

function copyButton(row, depot) {
  return el("button", {
    type: "button",
    title: "Fills the order form with asset, direction, stop, target and quantity. Filled at the next open.",
    onclick: () => {
      state.prefill = { ...row.copy, source: depot.label };
      loadDepot(row.symbol);
    },
  }, "Copy");
}

function sourcesTable(depot) {
  if (!depot.sources.length) return null;
  return el("details", {},
    el("summary", {}, "By origin"),
    el("p", { class: "muted small" }, "Executed trades, open ones at the last close, after costs in the asset's currency."),
    tableOf([["Origin", false], ["Trades", true], ["closed", true], ["winners", true], ["Avg per trade", true]],
      depot.sources.map((row) => el("tr", {}, el("td", {}, row.source), el("td", { class: "num" }, String(row.trades)),
        el("td", { class: "num" }, String(row.done)), el("td", { class: "num" }, row.hitRate), el("td", { class: "num" }, row.average)))),
  );
}

function tableOf(heads, rows) {
  return el("div", { class: "scroll" }, el("table", {},
    el("thead", {}, el("tr", {}, ...heads.map(([label, numeric]) => el("th", numeric ? { class: "num" } : {}, label)))),
    el("tbody", {}, ...rows),
  ));
}

function rowLink(row) {
  return el("td", {}, el("a", { href: assetLink(row.symbol) }, row.symbol), el("span", { class: "muted" }, row.name));
}

// Hint for your own orders: the level from back then fell or the count turned against it. Nothing is sold by it.
function trendCell(row) {
  if (!row.trend) return el("td", {}, "-");
  return el("td", { class: row.trend.warn ? "warn trend" : "muted trend" },
    ...row.trend.states.map((text) => el("div", {}, text)),
    ...row.trend.details.map((text) => el("span", { class: "muted" }, text)));
}

function positionsTable(depot, message) {
  const own = depot.name === "you";
  const showSource = own;
  const heads = [["Asset", false], ...(own ? [["Trend", false]] : []), ["Side", false], ["Quantity", true], ["Entry", true], ["Close", true], ["Latest", true],
    ["Result", true], ["Value in €", true], ["Profit in €", true], ["Stop loss", true], ["Price target", true],
    ...(showSource ? [["Origin", false]] : []), ["", false]];
  return tableOf(heads, depot.positions.map((row) => {
    const cells = [
      rowLink(row),
      own ? trendCell(row) : null,
      el("td", {}, row.side),
      el("td", { class: "num" }, row.quantity, row.partial ? el("span", { class: "muted" }, row.partial) : null),
      el("td", { class: "num" }, `${row.entry} ${row.currency}`, el("span", { class: "muted" }, row.entryDate)),
      el("td", { class: "num" }, row.close || "-"),
      el("td", { class: "num", "data-live": row.symbol }, "-"),
      el("td", { class: "num" }, row.gain || "-"),
      el("td", { class: "num" }, row.value || "-"),
      el("td", { class: "num" }, row.pnl || "-"),
    ];
    if (!own) {
      return el("tr", {}, ...cells, el("td", { class: "num" }, row.stopText || "-"), el("td", { class: "num" }, row.targetText || "-"),
        showSource ? el("td", {}, row.source) : null, el("td", {}, copyButton(row, depot)));
    }
    const stop = input("stopLoss", { value: fieldNumber(row.stopLoss) ?? "", "aria-label": `Stop loss ${row.symbol}` });
    const target = input("takeProfit", { value: fieldNumber(row.takeProfit) ?? "", "aria-label": `Price target ${row.symbol}` });
    const save = el("button", {
      type: "button",
      onclick: () => depotCall(`/api/depot/modify?id=${row.id}`, { stopLoss: stop.value, takeProfit: target.value }, message),
    }, "Change");
    const sell = row.closeRequested
      ? el("span", { class: "muted" }, "Selling at the next open")
      : el("button", { type: "button", onclick: () => depotCall(`/api/depot/close?id=${row.id}`, {}, message) }, "Sell");
    return el("tr", {}, ...cells, el("td", { class: "num" }, stop), el("td", { class: "num" }, target),
      el("td", {}, row.source), el("td", {}, el("div", { class: "row-actions" }, save, sell)));
  }));
}

function ordersTable(depot, message) {
  const own = depot.name === "you";
  const showSource = own;
  const heads = [["Asset", false], ...(own ? [["Trend", false]] : []), ["Side", false], ["Type", false], ["Price", true], ["Quantity", true], ["Stop loss", true],
    ["Price target", true], ["Placed", false], ["Valid until", false], ...(showSource ? [["Origin", false]] : []), ["", false]];
  return tableOf(heads, depot.orders.map((row) => el("tr", {},
    rowLink(row),
    own ? trendCell(row) : null,
    el("td", {}, row.side),
    el("td", {}, row.kind),
    el("td", { class: "num" }, row.price ? `${row.price} ${row.currency}` : "-"),
    el("td", { class: "num" }, row.quantity),
    el("td", { class: "num" }, row.stopText || "-"),
    el("td", { class: "num" }, row.targetText || "-"),
    el("td", {}, row.placed),
    el("td", {}, row.validUntil || "unlimited"),
    showSource ? el("td", {}, row.source) : null,
    el("td", {}, own
      ? el("button", { type: "button", onclick: () => depotCall(`/api/depot/cancel?id=${row.id}`, {}, message) }, "Cancel")
      : copyButton(row, depot)),
  )));
}

function closedTable(depot) {
  const heads = [["Asset", false], ["Side", false], ["Entry", true], ["Exit", true], ["Reason", false], ["Result", true], ["Profit in €", true]];
  return tableOf(heads, depot.closed.map((row) => el("tr", {},
    rowLink(row),
    el("td", {}, row.side),
    el("td", { class: "num" }, row.entry || "-", el("span", { class: "muted" }, row.entryDate || "")),
    el("td", { class: "num" }, row.exit || "-", el("span", { class: "muted" }, row.exitDate || "")),
    el("td", {}, row.reason, row.partial ? el("span", { class: "muted" }, row.partial) : null),
    el("td", { class: "num" }, row.ret || "-"),
    el("td", { class: "num" }, row.pnl || "-"),
  )));
}

function depotCard(depot) {
  const message = el("p", { class: "error", role: "alert" });
  const busy = depot.positions.length || depot.orders.length;
  return el("section", { class: "card" },
    el("h2", {}, el("i", { class: "swatch", style: `background:${cssVar(DEPOT_COLORS[depot.name])}` }), depot.label),
    depot.note ? el("p", { class: "muted" }, depot.note) : null,
    el("p", { class: "muted" }, `Since ${depot.started}. Value ${depot.value}, of which free ${depot.cash}. Closed ${depot.trades}, of which winners ${depot.hitRate}, average ${depot.average} per trade.`),
    message,
    depot.positions.length ? el("h3", {}, `Positions (${depot.positions.length})`) : null,
    depot.positions.length ? positionsTable(depot, message) : null,
    depot.orders.length ? el("h3", {}, `Open orders (${depot.orders.length})`) : null,
    depot.orders.length ? ordersTable(depot, message) : null,
    busy ? null : el("p", { class: "muted" }, "No positions and no open orders."),
    depot.closed.length ? el("details", {}, el("summary", {}, `Closed (${depot.closed.length})`), closedTable(depot)) : null,
    sourcesTable(depot),
  );
}

function countsCard(counts) {
  const who = "Your count";
  const withDay = (text, day) => [text, day ? el("span", { class: "muted" }, day) : null];
  const empty = "No count of your own yet. Enter it with invalidation and target in your next order.";
  const body = counts.rows.length
    ? [
      tableOf([["", false], ["Cases", true], [who, false], ["Scanner", false]], counts.summary.map((row) => el("tr", {},
        el("td", {}, row.title), el("td", { class: "num" }, String(row.n)), el("td", {}, row.own), el("td", {}, row.scanner)))),
      el("details", {}, el("summary", {}, `All counts (${counts.rows.length})`),
        tableOf([["Asset", false], ["Day", false], [who, false], ["Levels", false], ["Result", false],
          ["Scanner", false], ["Levels", false], ["Result", false], ["Agree", false], ["Note", false]],
        counts.rows.map((row) => el("tr", {},
          rowLink(row),
          el("td", {}, row.day),
          el("td", {}, row.own),
          el("td", {}, row.ownLevels),
          el("td", {}, ...withDay(row.ownResult, row.ownDay)),
          el("td", {}, row.scanner),
          el("td", {}, row.scannerLevels),
          el("td", {}, ...withDay(row.scannerResult, row.scannerDay)),
          el("td", {}, row.agree ? "yes" : "no"),
          el("td", {}, row.note || ""),
        )))),
    ]
    : [el("p", { class: "muted" }, empty)];
  return el("section", { class: "card" },
    el("h2", {}, "Counts compared"),
    el("p", { class: "muted" }, "Confirmed means: the count's target came before the invalidation, counted from the day of the order, whether or not it was filled. Agree means: same direction and, if given, same wave."),
    ...body,
  );
}

function strengthCard(data) {
  if (!data.strength.length) return null;
  return el("section", { class: "card" },
    el("h2", {}, "Relative strength ranking"),
    el("p", { class: "muted" }, `The strongest stocks by return from 12 months to 1 month ago, without wave count. The portfolio "Rule: Relative strength" buys the first ${data.rules.buy} and holds them until below rank ${data.rules.hold}. A comparison to the watchlist, not a buy list.`),
    tableOf([["Rank", true], ["Asset", false], ["12-1 months", true], ["Trend", false]],
      data.strength.map((row) => el("tr", {}, el("td", { class: "num" }, String(row.rank)), rowLink(row),
        el("td", { class: "num" }, row.momentum), el("td", {}, row.trend)))),
  );
}

function buildCurves(curves) {
  clearChart();
  const percent = (value) => `${value >= 0 ? "+" : ""}${DIGITS[1].format(value)}%`;
  chart = LightweightCharts.createChart(document.getElementById("depot-chart"), {
    ...chartColors(),
    autoSize: true,
    localization: { locale: "en-US", priceFormatter: percent },
    crosshair: { mode: 0 },
  });
  for (const [name, points] of Object.entries(curves)) {
    chart.addLineSeries({ color: cssVar(DEPOT_COLORS[name]), lineWidth: 2, priceLineVisible: false }).setData(points);
  }
  chart.timeScale().fitContent();
}

function renderDepot(data, symbol) {
  if (!data.depots.length) {
    view.replaceChildren(startCard());
    return;
  }
  view.replaceChildren(
    el("div", { class: "tiles" }, ...data.depots.map((depot) => tile(depot.return, `${depot.label}: ${depot.value}`))),
    nextStepsCard(data.depots),
    el("section", { class: "card" },
      el("h2", {}, "History since the start"),
      el("p", { class: "muted" }, `Started on ${data.started} with ${data.capital} each. Portfolio value in euro at the last close, in percent of the starting capital. The scanner portfolios use ${data.size} of the portfolio value per position, stop and target come from the count.`),
      el("div", { id: "depot-chart" }),
      el("div", { class: "legend" }, ...data.depots.map((depot) => legendItem(DEPOT_COLORS[depot.name], depot.label))),
    ),
    orderCard(data, symbol),
    ...data.depots.map(depotCard),
    strengthCard(data),
    countsCard(data.counts),
  );
  buildCurves(data.curves);
  showQuotes();
  if (symbol) document.getElementById("order").scrollIntoView();
}

async function loadDepot(symbol) {
  const at = location.hash;
  try {
    const data = await getJson("/api/depot");
    if (location.hash !== at) return;
    quotes = data.quotes;
    renderDepot(data, symbol);
  } catch (error) {
    clearChart();
    view.replaceChildren(el("p", { class: "empty" }, error.message));
  }
}

/* Compare */

const COMPARED = [["watchlist", "Watchlist"], ["entry_zones", "Entry zones"], ["deep_zone", "Deep Zone"]];

function compareIdeas(rows) {
  return el("section", { class: "card" },
    el("h2", {}, "Today's ideas"),
    el("p", { class: "muted" }, "Direction per scanner, regardless of free cash in the portfolios. Agree means: at least two on the same side."),
    rows.length
      ? tableOf([["Asset", false], ...COMPARED.map(([, label]) => [label, false]), ["Verdict", false]], rows.map((row) => el("tr", {},
        rowLink(row),
        ...COMPARED.map(([name]) => el("td", {}, row[name] ? (row[name] === "long" ? "Long" : "Short") : "-")),
        el("td", { class: row.verdict === "conflict" ? "warn" : "" }, row.verdict))))
      : el("p", { class: "muted" }, "No ideas"),
  );
}

function comparePerformance(performance) {
  const percent = (value) => (value === null ? "-" : `${value > 0 ? "+" : ""}${DIGITS[1].format(value * 100)}%`);
  const card = (...children) => el("section", { class: "card" }, el("h2", {}, "Performance so far"), ...children);
  if (!performance.since) return card(el("p", { class: "muted" }, "Nothing to compare yet: Deep Zone has not placed an order."));
  const since = performance.since;
  return card(
    el("p", { class: "muted" }, `Since ${since}. Older positions count in return and drawdown. Closed, winners and average per trade only for entries from this day on.`),
    tableOf([["Portfolio", false], ["Return", true], ["max drawdown", true], ["closed", true], ["winners", true], ["Avg per trade", true], ["", false]],
      performance.rows.map((row) => el("tr", {},
        el("td", {}, el("i", { class: "swatch", style: `background:${cssVar(DEPOT_COLORS[row.name])}` }), row.label),
        el("td", { class: "num" }, percent(row.return)),
        el("td", { class: "num" }, percent(row.drawdown)),
        el("td", { class: "num" }, String(row.closed)),
        el("td", { class: "num" }, row.hitRate === null ? "-" : `${DIGITS[0].format(row.hitRate * 100)}%`),
        el("td", { class: "num" }, percent(row.average)),
        el("td", { class: "muted" }, row.enough ? "" : "too few to judge")))),
  );
}

async function loadCompare() {
  try {
    const data = await getJson("/api/compare");
    if (location.hash !== "#/compare") return;
    view.replaceChildren(compareIdeas(data.ideas), comparePerformance(data.performance));
  } catch (error) {
    view.replaceChildren(el("p", { class: "empty" }, error.message));
  }
}

/* Flow */

function markTab(id) {
  for (const tab of ["tab-outlook", "tab-scanner", "tab-depot", "tab-compare", "tab-report"]) document.getElementById(tab).classList.toggle("active", tab === id);
}

async function route() {
  const match = location.hash.match(/^#\/asset\/(.+)$/);
  const depot = location.hash.match(/^#\/portfolio(?:\/(.+))?$/);
  const scanner = location.hash === "#/scanner";
  markTab(location.hash === "#/evaluation" ? "tab-report" : location.hash === "#/compare" ? "tab-compare" : depot ? "tab-depot" : scanner || match ? "tab-scanner" : "tab-outlook");
  if (match) { await loadDetail(decodeURIComponent(match[1])); return; }
  clearChart();
  detail = null;
  if (location.hash === "#/evaluation") { await loadReport(); return; }
  if (location.hash === "#/compare") { await loadCompare(); return; }
  if (depot) { await loadDepot(depot[1] ? decodeURIComponent(depot[1]) : null); return; }
  const at = location.hash;
  const data = await getJson(scanner ? "/api/overview" : "/api/outlook");
  if (location.hash !== at) return;
  document.getElementById("footnote").textContent = data.footnote;
  document.getElementById("search-list").replaceChildren(
    ...data.assets.map((asset) => el("option", { value: asset.symbol }, asset.name)));
  if (scanner) await renderScanner(data); else renderOutlook(data);
}

function dailyText(run) {
  if (!run || !run.state) return "";
  if (run.state === "running") return `Daily run since ${run.started} …`;
  if (run.state === "done") return `Daily run of ${run.started} done`;
  return `Daily run of ${run.started} failed, see ${run.log}`;
}

async function pollStatus() {
  const { step, error, daily, login } = await getJson("/api/status").catch(() => ({ step: null, error: "Server not reachable" }));
  const dailyRunning = daily?.state === "running";
  logoutButton.hidden = !login;
  statusText.textContent = [step ? `${step} …` : error ? `Error: ${error}` : "", dailyText(daily)].filter(Boolean).join(" · ");
  refreshButton.disabled = Boolean(step);
  dailyButton.disabled = dailyRunning;
  const busy = Boolean(step) || dailyRunning;
  if (state.wasRunning && !busy && !detail) route();
  state.wasRunning = busy;
}

refreshButton.addEventListener("click", async () => {
  refreshButton.disabled = true;
  await postJson("/api/refresh").catch(() => null);  // if one is already running, the status shows it anyway
  pollStatus();
});

logoutButton.addEventListener("click", async () => {
  await fetch("/logout", { method: "POST" });
  location.href = "/login";
});

dailyButton.addEventListener("click", async () => {
  const question = "Start the daily run now? Like the scheduled ones: load prices, count, send the Telegram message, "
    + "book the paper portfolio and back up. Takes a few minutes.";
  if (!window.confirm(question)) return;
  dailyButton.disabled = true;
  try {
    await postJson("/api/daily");
  } catch (error) {
    statusText.textContent = error.message;
  }
  pollStatus();
});

document.getElementById("search").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = document.getElementById("search-input");
  const query = input.value.trim();
  if (query) location.hash = `#/asset/${encodeURIComponent(query)}`;
  input.value = "";
});

window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", route);

// Appearance per device. Charts read the colors when drawing, so the view is rebuilt.
const themeSelect = document.getElementById("theme");
themeSelect.value = document.documentElement.dataset.theme || "";
themeSelect.addEventListener("change", () => {
  const theme = themeSelect.value;
  if (theme) document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
  try { localStorage.setItem("theme", theme); } catch { /* then applies until reload only */ }
  route();
});
window.addEventListener("hashchange", route);
route();
pollStatus();
setInterval(pollStatus, POLL_MS);
