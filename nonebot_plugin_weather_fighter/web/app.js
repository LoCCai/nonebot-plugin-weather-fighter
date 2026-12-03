"use strict";

const byId = (id) => document.getElementById(id);
const market = byId("province");
const compare = byId("compare");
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
  byId("submit-trade").disabled = locked;
  byId("submit-leverage").disabled = locked || !!(account?.positions.length || account?.orders.length);
  byId("close-all").disabled = locked || !account?.positions.length;
  byId("cancel").disabled = locked || !account?.orders.length;
  for (const button of document.querySelectorAll("[data-close-province]")) {
    button.disabled = locked;
  }
}

function syncTicket() {
  const action = byId("action").value;
  const opening = action === "open" || action === "place";
  const scheduled = action === "place" || action === "place_close";
  byId("side-field").hidden = !opening;
  byId("amount-field").hidden = !opening;
  byId("price-field").hidden = !scheduled;
  byId("price").required = scheduled;
  byId("submit-trade").textContent = {
    open: "提交即时开仓",
    place: "提交到价开仓",
    close: "确认平掉本省持仓",
    place_close: "提交到价平仓",
  }[action];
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
    market.value = province;
    byId("action").value = "close";
    syncTicket();
    loadSelection();
    byId("trade-panel").scrollIntoView({ block: "start" });
    byId("action").focus({ preventScroll: true });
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
    const data = await api("workbench?" + params, { signal: request.signal });
    if (request.signal.aborted) return;
    renderMarket(data);
    account = data.account;
    showNotice("status", "");
  } catch (error) {
    if (!request.signal.aborted) showNotice("status", error.message, true);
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
  if (report.next_bars.length) {
    const next = report.next_bars.map(([time, value]) => time + " " + temp(value)).join(" · ");
    card.append(textNode("p", next, "next"));
  }
  card.append(textNode("small", report.observed_at + " (UTC+8) · Open-Meteo"));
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
  const url = new URL(location.href);
  url.searchParams.set("province", market.value);
  history.replaceState(null, "", url);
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
    const result = await api("trade", {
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
  } catch (error) {
    showNotice("status", error.message, true);
  }
}

market.addEventListener("change", loadSelection);
compare.addEventListener("change", loadWeather);
byId("refresh").addEventListener("click", loadSelection);
byId("action").addEventListener("change", syncTicket);
byId("trade-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const action = byId("action").value;
  const payload = { action, province: market.value };
  if (action === "open" || action === "place") {
    payload.side = byId("side").value;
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
  if (window.confirm("平掉个人账户的全部持仓？")) submitTrade({ action: "close_all" });
});
byId("cancel").addEventListener("click", () => {
  if (window.confirm("撤销个人账户的全部到价单？")) submitTrade({ action: "cancel" });
});

syncTicket();
start();
