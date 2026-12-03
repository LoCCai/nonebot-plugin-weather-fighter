"use strict";

const byId = (id) => document.getElementById(id);
const market = byId("province");
const compare = byId("compare");
const scope = byId("scope");
const recentProvinces = new Map();
const apiBase = new URL("./api/", location.href);
const money = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 0 });
const dateTime = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});
let chart;
let quoteRequest;
let weatherRequest;
let account = null;
let writing = false;
let exporting = false;

function temp(value) {
  return Number.isFinite(value) ? value.toFixed(1) + "℃" : "—";
}

function signed(value, format) {
  return (value > 0 ? "+" : "") + format(value);
}

function showNotice(id, message, error = false) {
  const node = byId(id);
  node.textContent = message;
  node.classList.toggle("error", error);
  node.hidden = !message;
}

async function readJson(url, options) {
  const response = await fetch(url, {
    credentials: "same-origin",
    cache: "no-store",
    ...options,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    let message = typeof data.detail === "string" ? data.detail : data.detail?.[0]?.msg;
    if (!message) {
      message = response.status === 401 ? "请返回 QWeb 重新登录。" : "请求失败，请稍后再试。";
    }
    throw new Error(message);
  }
  return data;
}

function api(path, options) {
  return readJson(new URL(path, apiBase), options);
}

function updateButtons() {
  const locked = writing || !account;
  scope.disabled = writing;
  market.disabled = writing || !market.options.length;
  byId("refresh").disabled = writing || !market.options.length;
  byId("recent-provinces").inert = writing;
  byId("export-trades").disabled = locked || exporting;
  const closing = document.querySelector('input[name=direction]:checked').value === "close";
  const missingPosition = closing && account && !account.positions.some(item => item.province === market.value);
  byId("position-hint").hidden = !missingPosition;
  byId("submit-trade").disabled = locked || !!missingPosition;
  byId("submit-leverage").disabled = locked || !!(account?.positions.length || account?.orders.length);
  byId("close-all").disabled = locked || !account?.positions.length;
  byId("cancel").disabled = locked || !account?.orders.length;
  for (const button of document.querySelectorAll("[data-close-province]")) {
    button.disabled = locked;
  }
}

function scopedUrl(path) {
  const url = new URL(path, apiBase);
  if (scope.value) url.searchParams.set("group_id", scope.value);
  return url;
}

function ticketValues() {
  const direction = document.querySelector("input[name=direction]:checked").value;
  const scheduled = document.querySelector("input[name=timing]:checked").value === "at";
  const action = direction === "close" ? (scheduled ? "place_close" : "close") : (scheduled ? "place" : "open");
  return {direction, scheduled, action};
}

function syncTicket() {
  showNotice("trade-result", "");
  const {direction, scheduled} = ticketValues();
  byId("amount-field").hidden = direction === "close";
  byId("amount-presets").hidden = direction === "close";
  byId("price-field").hidden = !scheduled;
  byId("price").required = scheduled;
  const operation = {long: "买入", short: "卖出", close: "平仓"}[direction];
  byId("submit-trade").textContent = (scheduled ? "提交到价" : "确认") + operation;
  for (const button of document.querySelectorAll("[data-amount]")) {
    button.setAttribute("aria-pressed", String(button.dataset.amount === (byId("amount").value || "20%")));
  }
  updateButtons();
}

function textNode(tag, value, className) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.textContent = value;
  return node;
}

function renderRows(id, rows, length, empty) {
  const body = byId(id);
  body.replaceChildren();
  if (!rows.length) {
    const cell = body.insertRow().insertCell();
    cell.colSpan = length;
    cell.textContent = empty;
    return;
  }
  for (const values of rows) {
    const row = body.insertRow();
    for (const value of values) {
      const cell = row.insertCell();
      if (value instanceof HTMLElement) cell.append(value);
      else cell.textContent = value;
    }
  }
}

function sideName(side) {
  return side === "long" ? "做多" : "做空";
}

function pnl(value) {
  return textNode("span", signed(value, (number) => money.format(number)),
    value > 0 ? "gain" : value < 0 ? "loss" : "");
}

function closeButton(province) {
  const button = textNode("button", "平仓");
  button.type = "button";
  button.dataset.closeProvince = province;
  button.addEventListener("click", () => {
    const changed = market.value !== province;
    market.value = province;
    const close = document.querySelector('input[name=direction][value=close]');
    close.checked = true;
    document.querySelector('input[name=timing][value=now]').checked = true;
    syncTicket();
    if (changed) loadSelection();
    byId("trade-panel").scrollIntoView({ block: "start" });
    close.focus({ preventScroll: true });
  });
  return button;
}

function renderPortfolio(data) {
  const player = data.account;
  byId("cash").textContent = money.format(player.cash);
  byId("equity").textContent = money.format(player.equity);
  byId("position-pnl").replaceChildren(pnl(player.position_pnl));
  byId("leverage").value = player.leverage;
  const grant = byId("grant");
  grant.hidden = !(player.safety_grant > 0);
  grant.textContent = player.safety_grant > 0 ? "本次补充虚拟余额 " + money.format(player.safety_grant) : "";
  renderRows("positions", player.positions.map((item) => [
    item.province, sideName(item.side), money.format(item.stake), temp(item.price),
    temp(item.current), pnl(item.pnl), closeButton(item.province),
  ]), 7, "当前无持仓");
  renderRows("orders", player.orders.map((item) => [
    item.province, item.kind === "close" ? "到价平仓" : "到价" + sideName(item.side),
    temp(item.price), item.kind === "close" ? "—" : money.format(item.stake),
  ]), 4, "当前无到价单");
  renderRows("history", data.trades.map((item) => [
    dateTime.format(new Date(item.time)), item.province, item.action, sideName(item.side),
    money.format(item.stake), temp(item.price), pnl(item.pnl),
  ]), 7, "暂无成交");
}

function renderMarket(data) {
  const quote = data.quote;
  const change = byId("price-change");
  byId("market-title").textContent = data.province + " · 气温 K 线";
  byId("quote-time").textContent = data.city + " · " + quote.time_label + " (UTC+8)";
  byId("last-price").textContent = temp(quote.price);
  change.textContent = signed(quote.change, temp);
  change.classList.toggle("gain", quote.change > 0);
  change.classList.toggle("loss", quote.change < 0);
  byId("ticket-place").textContent = data.province + " · " + data.city;
  renderPortfolio(data);

  if (!window.echarts) {
    byId("chart").textContent = "图表组件未载入。";
    return;
  }
  if (!chart) {
    chart = window.echarts.init(byId("chart"), null, { renderer: "canvas" });
    new ResizeObserver(() => chart.resize()).observe(byId("chart"));
  }
  const option = data.chart;
  option.series[0].name = "气温";
  option.tooltip = { trigger: "axis", confine: true, axisPointer: { type: "cross" } };
  option.axisPointer = { link: [{ xAxisIndex: "all" }] };
  chart.setOption(option, { notMerge: true });
}

async function loadQuote() {
  quoteRequest?.abort();
  const request = new AbortController();
  quoteRequest = request;
  account = null;
  updateButtons();
  showNotice("status", "正在载入 " + market.value + " 行情…");
  const params = new URLSearchParams({ province: market.value });
  try {
    const data = await readJson(scopedUrl("workbench?" + params), { signal: request.signal });
    if (request.signal.aborted) return;
    renderMarket(data);
    account = data.account;
    showNotice("status", "");
  } catch (error) {
    if (!request.signal.aborted) {
      showNotice("status", error.message, true);
      byId("ticket-place").textContent = "行情未载入";
      byId("market-title").textContent = market.selectedOptions[0].textContent;
      byId("last-price").textContent = byId("price-change").textContent = "—";
      byId("quote-time").textContent = "";
      chart?.clear();
    }
  } finally {
    if (!request.signal.aborted) updateButtons();
  }
}

function weatherCard(label, result) {
  const card = document.createElement("article");
  card.className = "weather-card";
  if (result.status === "rejected") {
    card.append(textNode("h3", label), textNode("p", result.reason.message));
    return card;
  }
  const report = result.value.weather;
  const line = document.createElement("p");
  line.append(textNode("strong", temp(report.temp)),
    document.createTextNode("今日 " + temp(report.low) + " 至 " + temp(report.high)));
  card.append(textNode("h3", report.province.name + " · " + report.province.capital), line);
  if (result.value.condition) line.append(textNode("span", result.value.condition, "weather-condition"));
  if (report.next_bars.length) {
    const next = report.next_bars.map(([time, value]) => time + " " + temp(value)).join(" · ");
    card.append(textNode("p", next, "next"));
  }
  card.append(textNode("small", report.observed_at + " (UTC+8)"));
  const details = document.createElement("details");
  details.append(textNode("summary", "天气详情"), textNode("pre", result.value.text));
  const {city_id, cma_station, coords} = report.province;
  details.append(textNode("p", `代表站点 ${cma_station || "—"} · 城市代码 ${city_id}`));
  if (Array.isArray(coords)) details.append(textNode("p", "坐标 " + coords.join(", ")));
  card.append(details);
  return card;
}

async function loadWeather() {
  weatherRequest?.abort();
  const request = new AbortController();
  weatherRequest = request;
  const selections = [...new Set([market.value, compare.value].filter(Boolean))];
  const cards = byId("weather-cards");
  cards.replaceChildren(textNode("p", "正在载入天气…"));
  const results = await Promise.allSettled(selections.map((province) => {
    const params = new URLSearchParams({ province });
    return api("weather?" + params, { signal: request.signal });
  }));
  if (!request.signal.aborted) {
    cards.replaceChildren(...results.map((result, index) => weatherCard(selections[index], result)));
  }
}

function loadSelection() {
  showNotice("trade-result", "");
  const url = new URL(location.href);
  url.searchParams.set("province", market.value);
  history.replaceState(null, "", url);
  recentProvinces.delete(market.value);
  recentProvinces.set(market.value, market.selectedOptions[0].textContent.split(" · ")[0]);
  if (recentProvinces.size > 4) recentProvinces.delete(recentProvinces.keys().next().value);
  const recent = byId("recent-provinces");
  recent.hidden = recentProvinces.size < 2;
  recent.replaceChildren(textNode("small", "最近行情"), ...Array.from(recentProvinces, ([name, short]) => {
    const button = textNode("button", short);
    button.type = "button";
    button.dataset.province = name;
    button.setAttribute("aria-pressed", String(market.value === name));
    return button;
  }));
  loadQuote();
  loadWeather();
}

async function submitTrade(payload) {
  if (writing || !account) return;
  writing = true;
  updateButtons();
  showNotice("trade-result", "正在提交…");
  try {
    const session = await readJson("/qweb/api/v1/auth/session");
    if (!session.csrf_token) throw new Error("会话已失效，请重新登录 QWeb。");
    const result = await readJson(scopedUrl("trade"), {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": session.csrf_token },
      body: JSON.stringify(payload),
    });
    showNotice("trade-result", result.message);
  } catch (error) {
    showNotice("trade-result", error.message, true);
  } finally {
    await loadQuote();
    writing = false;
    updateButtons();
  }
}

function addOptions(select, provinces) {
  for (const province of provinces) {
    select.add(new Option(province.short + " · " + province.city, province.name));
  }
  select.disabled = false;
}

let groupsLoaded = false;
let groupsPending = false;
async function loadGroups() {
  if (groupsLoaded || groupsPending) return;
  groupsPending = true;
  try {
    const {groups} = await api("groups");
    for (const group of groups) scope.add(new Option(group.name || group.id, group.id));
    groupsLoaded = true;
  } catch (error) {
    showNotice("trade-result", error.message, true);
  } finally {
    groupsPending = false;
  }
}

async function start() {
  try {
    const data = await api("provinces");
    addOptions(market, data.provinces);
    addOptions(compare, data.provinces);
    const selected = new URLSearchParams(location.search).get("province");
    if (data.provinces.some((province) => province.name === selected)) market.value = selected;
    byId("refresh").disabled = false;
    byId("amount-hint").textContent = "最少 " + money.format(data.min_stake) + "，支持 1000、1万、20% 或 全。";
    byId("leverage").max = data.max_leverage;
    byId("leverage-hint").textContent = "1–" + data.max_leverage + " 倍。空仓且无到价单时可调整。";
    loadSelection();
    void loadGroups();
  } catch (error) {
    showNotice("status", error.message, true);
  }
}

market.addEventListener("change", loadSelection);
compare.addEventListener("change", loadWeather);
byId("refresh").addEventListener("click", loadSelection);
byId("export-trades").addEventListener("click", async () => {
  if (!account || exporting) return;
  exporting = true;
  showNotice("export-result", "");
  updateButtons();
  try {
    const response = await fetch(scopedUrl("trades.csv"), {credentials:"same-origin", cache:"no-store"});
    if (!response.ok || !response.headers.get("content-type")?.startsWith("text/csv")) {
      const data = await response.json().catch(() => ({}));
      throw new Error(typeof data.detail === "string" ? data.detail : "成交记录导出失败，请重试。");
    }
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = "weather-fighter-trades.csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) {
    showNotice("export-result", error.message, true);
  } finally {
    exporting = false;
    updateButtons();
  }
});
scope.addEventListener("focus", loadGroups);
scope.addEventListener("change", () => {
  byId("account-caption").textContent = scope.value ? scope.selectedOptions[0].textContent + " · 我的群内账户" : "个人账户 · 与私聊共用";
  for (const id of ["cash", "equity", "position-pnl"]) byId(id).textContent = "—";
  for (const [id, columns] of [["positions", 7], ["orders", 4], ["history", 7]]) renderRows(id, [], columns, "等待核验账户");
  byId("grant").hidden = true;
  showNotice("export-result", "");
  byId("leverage").value = "";
  showNotice("trade-result", "");
  loadQuote();
});
byId("recent-provinces").addEventListener("click", event => {
  const button = event.target.closest("button[data-province]");
  if (!button || market.value === button.dataset.province) return;
  market.value = button.dataset.province;
  loadSelection();
});
byId("amount-presets").addEventListener("click", event => {
  const button = event.target.closest("button[data-amount]");
  if (button) { byId("amount").value = button.dataset.amount; syncTicket(); }
});
byId("amount").addEventListener("input", syncTicket);
byId("trade-form").addEventListener("change", syncTicket);
byId("trade-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const {action, direction} = ticketValues();
  const payload = { action, province: market.value };
  if (action === "open" || action === "place") {
    payload.side = direction;
    payload.amount = byId("amount").value.trim();
  }
  if (action === "place" || action === "place_close") payload.price = byId("price").valueAsNumber;
  submitTrade(payload);
});
byId("leverage-form").addEventListener("submit", (event) => {
  event.preventDefault();
  submitTrade({ action: "leverage", leverage: byId("leverage").valueAsNumber });
});
byId("close-all").addEventListener("click", () => {
  if (window.confirm("平掉当前账户的全部持仓？")) submitTrade({ action: "close_all" });
});
byId("cancel").addEventListener("click", () => {
  if (window.confirm("撤销当前账户的全部到价单？")) submitTrade({ action: "cancel" });
});

syncTicket();
start();
