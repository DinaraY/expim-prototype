"use strict";
// Весь пользовательский текст выводится через textContent (без innerHTML).

const state = { meta: null, data: null, defaults: { from: "", to: "" } };
const $ = (sel) => document.querySelector(sel);
const rubFmt = new Intl.NumberFormat("ru-RU", { minimumFractionDigits: 0, maximumFractionDigits: 2 });
const pctFmt = new Intl.NumberFormat("ru-RU", { minimumFractionDigits: 0, maximumFractionDigits: 2 });
const EXPENSE_TYPES = [
  ["commission_kop", "Комиссия", "commission"],
  ["logistics_kop", "Логистика", "logistics"],
  ["advertising_kop", "Реклама", "advertising"],
];

// ---------- форматирование ----------
const money = (kop) => (kop === null || kop === undefined ? "—" : `${rubFmt.format(kop / 100)} ₽`);
const pct = (v) => (v === null || v === undefined ? "—" : `${pctFmt.format(v)} %`);
const dmy = (iso) => (iso ? `${iso.slice(8, 10)}.${iso.slice(5, 7)}.${iso.slice(0, 4)}` : "");
const dm = (iso) => (iso ? `${iso.slice(8, 10)}.${iso.slice(5, 7)}` : "");
const asOfText = (s) => (s.as_of ? `на ${dmy(s.as_of)}` : "по всем операциям (без конечной даты)");
const capitalize = (t) => t.charAt(0).toUpperCase() + t.slice(1);
const sourceName = (s) => ({ api: "API площадки", manual: "вручную", erp: "учётная система" }[s] || s);

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "text") node.textContent = v;
    else if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) if (c !== null && c !== undefined) node.append(c instanceof Node ? c : String(c));
  return node;
}

// columns: [{title, value(row) -> string|Node, cls?(row), text?: bool}], footer: массив значений
function table(columns, rows, { footer, onRow, empty = "Нет данных за выбранный период" } = {}) {
  if (!rows.length) return el("p", { class: "sub", text: empty });
  const head = el("tr", {}, columns.map((c) => el("th", { class: c.text ? "text" : null, text: c.title })));
  const body = rows.map((r) =>
    el("tr", { class: onRow ? "clickable" : null, onclick: onRow ? () => onRow(r) : null, tabindex: onRow ? 0 : null },
      columns.map((c) => el("td", { class: [c.text ? "text" : "", c.cls ? c.cls(r) : ""].join(" ").trim() || null }, c.value(r)))));
  const foot = footer ? el("tfoot", {}, el("tr", {}, footer.map((v) => el("td", {}, v ?? "")))) : null;
  return el("table", {}, el("thead", {}, head), el("tbody", {}, body), foot);
}

// ---------- API ----------
async function api(path, options = {}) {
  const resp = await fetch(path, options);
  let body;
  try { body = await resp.json(); } catch { body = {}; }
  if (!resp.ok) throw new Error(body.error || `Ошибка ${resp.status}`);
  return body;
}
const post = (path, payload) => api(path, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload || {}),
});

function toast(text) {
  const t = $("#toast");
  t.textContent = text;
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { t.hidden = true; }, 6000);
}

// ---------- фильтры ----------
function filters() {
  const f = new FormData($("#filters"));
  return Object.fromEntries([...f.entries()].filter(([, v]) => v !== ""));
}

function filterDescription() {
  const f = filters();
  const mp = state.meta.marketplaces.find((m) => m.code === f.marketplace);
  const pr = state.meta.products.find((p) => String(p.id) === f.product_id);
  return `Фильтры экрана: период ${f.from ? dmy(f.from) : "с начала"} – ${f.to ? dmy(f.to) : "без ограничения (все операции)"} · ` +
    `площадка: ${mp ? mp.name : "все"} · товар: ${pr ? pr.name : "все"}`;
}

async function loadMeta() {
  state.meta = await api("/api/meta");
  const prev = { ...state.defaults };
  state.defaults = { from: state.meta.date_min || "", to: state.meta.date_max || "" };
  const form = $("#filters");
  // если пользователь не менял период — расширяем его вместе с данными
  if ((form.from.value === prev.from && form.to.value === prev.to) || (!form.from.value && !form.to.value)) {
    form.from.value = state.defaults.from;
    form.to.value = state.defaults.to;
  }
  fillSelect(form.marketplace, state.meta.marketplaces.map((m) => [m.code, m.name]), "Все");
  fillSelect(form.product_id, state.meta.products.map((p) => [p.id, p.name]), "Все");
  for (const dlg of ["#receiptDialog", "#saleDialog"]) {
    const f = $(dlg).querySelector("form");
    fillSelect(f.product_id, state.meta.products.map((p) => [p.id, p.name]));
    if (f.marketplace) fillSelect(f.marketplace, state.meta.marketplaces.map((m) => [m.code, m.name]));
  }
}

function fillSelect(select, options, allLabel) {
  const current = select.value;
  select.replaceChildren(...(allLabel ? [el("option", { value: "", text: allLabel })] : []),
    ...options.map(([v, t]) => el("option", { value: v, text: t })));
  if ([...select.options].some((o) => o.value === current)) select.value = current;
}

let refreshSeq = 0;
async function refresh() {
  const seq = ++refreshSeq;               // применяем только ответ на последний запрос
  let data;
  try {
    data = await api(`/api/dashboard?${new URLSearchParams(filters())}`);
  } catch (e) {
    if (seq !== refreshSeq) return;
    document.body.classList.add("stale");
    $("#stale").textContent = `Данные не обновлены: ${e.message}. Ниже — цифры для предыдущих фильтров.`;
    $("#stale").hidden = false;
    return;
  }
  if (seq !== refreshSeq) return;
  document.body.classList.remove("stale");
  $("#stale").hidden = true;
  state.data = data;
  render();
}

// ---------- отрисовка ----------
function render() {
  const d = state.data;
  renderWarnings(d.warnings);
  renderKpis(d);
  $("#byProduct").replaceChildren(profitTable(d.by_product, "Товар",
    (g) => openSalesDetail("profit", d.sales.filter((s) => s.product_id === g.key), g, `${g.name}: из чего сложилась прибыль`, g.name)));
  $("#byMarketplace").replaceChildren(profitTable(d.by_marketplace, "Площадка",
    (g) => openSalesDetail("profit", d.sales.filter((s) => s.marketplace === g.key), g, `${g.name}: из чего сложилась прибыль`, g.name)));
  $("#byProductMarketplace").replaceChildren(table([
    { title: "Товар", value: (g) => g.product_name, text: true },
    { title: "Площадка", value: (g) => g.marketplace_name, text: true },
    { title: "Выручка", value: (g) => money(g.revenue_kop) },
    { title: "Прибыль", value: (g) => (g.profit_kop === null ? `≤ ${money(g.profit_upper_bound_kop)}` : money(g.profit_kop)),
      cls: (g) => ((g.profit_kop ?? 0) < 0 ? "neg" : "") },
    { title: "Маржа", value: (g) => pct(g.margin_pct) },
    { title: "Расходы, % выручки", value: (g) => pct(g.expenses_share_pct) },
  ], d.by_product_marketplace, {
    onRow: (g) => openSalesDetail("profit",
      d.sales.filter((s) => s.product_id === g.product_id && s.marketplace === g.marketplace), g,
      `${g.product_name} на ${g.marketplace_name}: из чего сложилась прибыль`, `${g.product_name} на ${g.marketplace_name}`),
  }));
  renderExpenses(d);
  renderStock(d.stock);
  renderOperations(d);
}

function renderWarnings(list) {
  const box = $("#warnings");
  box.replaceChildren(...list.map((w) => el("p", { text: `⚠ ${w}` })));
  box.hidden = list.length === 0;
}

function kpi(label, value, note, onClick, incomplete) {
  return el("button", { type: "button", class: `kpi${incomplete ? " incomplete" : ""}`, onclick: onClick },
    el("div", { class: "label", text: label }), el("div", { class: "value", text: value }), el("div", { class: "note", text: note }));
}

function renderKpis(d) {
  const t = d.totals;
  const s = d.stock;
  const complete = t.cost_complete;
  $("#kpis").replaceChildren(
    kpi("Выручка", money(t.revenue_kop), `${t.sales_count} продаж · ${t.units} шт.`,
      () => openSalesDetail("revenue", d.sales, t, "Выручка: продажи периода")),
    kpi("Себестоимость (FIFO)", money(t.cogs_kop), complete ? "по партиям закупки" : "известная часть: не хватило товара",
      () => openSalesDetail("cogs", d.sales, t, "Себестоимость: какие партии списаны"), !complete),
    kpi("Расходы площадок", money(t.expenses_kop), `${pct(t.expenses_share_pct)} от выручки`,
      () => openSalesDetail("expenses", d.sales, t, "Расходы площадок по продажам")),
    kpi("Прибыль", complete ? money(t.profit_kop) : "не рассчитана полностью",
      complete ? "выручка − себестоимость − расходы" : `не более ${money(t.profit_upper_bound_kop)}`,
      () => openSalesDetail("profit", d.sales, t, "Прибыль: расчёт по каждой продаже"), !complete),
    kpi("Маржинальность", complete ? pct(t.margin_pct) : "—", "прибыль / выручка",
      () => openSalesDetail("margin", d.sales, t, "Маржинальность"), !complete),
    kpi("Товарные остатки", money(s.value_kop), `${s.qty} шт. ${asOfText(s)} · по себестоимости`,
      () => openStockDetail(s)),
  );
}

function barCell(value, max) {
  if (value === null) return el("span", { class: "muted", text: "не рассчитана" });
  const width = max ? Math.max(1, Math.round((Math.abs(value) / max) * 100)) : 0;
  return el("div", { class: "bar-track", title: `Прибыль: ${money(value)}` },
    el("div", { class: `bar${value < 0 ? " loss" : ""}`, style: `left:0;width:${width}%` }));
}

function profitTable(groups, title, onRow) {
  const max = Math.max(0, ...groups.map((g) => Math.abs(g.profit_kop ?? g.profit_upper_bound_kop)));
  return table([
    { title, value: (g) => g.name, text: true },
    { title: "Выручка", value: (g) => money(g.revenue_kop) },
    { title: "Себест.", value: (g) => money(g.cogs_kop) },
    { title: "Расходы", value: (g) => money(g.expenses_kop) },
    { title: "Прибыль", value: (g) => (g.profit_kop === null ? `≤ ${money(g.profit_upper_bound_kop)}` : money(g.profit_kop)),
      cls: (g) => ((g.profit_kop ?? 0) < 0 ? "neg" : "") },
    { title: "Маржа", value: (g) => pct(g.margin_pct) },
    { title: "", value: (g) => barCell(g.profit_kop, max), cls: () => "bar-cell" },
  ], groups, { onRow });
}

function renderExpenses(d) {
  const groups = d.by_marketplace;
  $("#expensesCaption").textContent = groups.length
    ? `В выбранном периоде доля расходов в выручке: ${groups.map((g) => `${g.name} — ${pct(g.expenses_share_pct)}`).join(", ")}.`
    : "";
  $("#expensesLegend").replaceChildren(...EXPENSE_TYPES.map(([, name, cls]) =>
    el("span", {}, el("i", { class: `seg ${cls}` }), name)));
  const max = Math.max(0, ...groups.map((g) => g.expenses_kop));
  const rows = groups.map((g) => el("div", { class: "stack-row" },
    el("div", { text: g.name }),
    el("div", { class: "stack", style: `width:${max ? (g.expenses_kop / max) * 100 : 0}%` },
      EXPENSE_TYPES.filter(([k]) => g[k] > 0).map(([k, name, cls]) =>
        el("div", { class: `seg ${cls}`, style: `flex:${g[k]}`, title: `${g.name} · ${name}: ${money(g[k])}` }))),
    el("div", { class: "muted", text: `${money(g.expenses_kop)} · ${pct(g.expenses_share_pct)}` })));
  const tbl = table([
    { title: "Площадка", value: (g) => g.name, text: true },
    ...EXPENSE_TYPES.map(([k, name]) => ({ title: name, value: (g) => money(g[k]) })),
    { title: "Итого", value: (g) => money(g.expenses_kop) },
    { title: "% выручки", value: (g) => pct(g.expenses_share_pct) },
  ], groups, {
    onRow: (g) => openSalesDetail("expenses", d.sales.filter((s) => s.marketplace === g.key), g, `${g.name}: расходы по продажам`, g.name),
  });
  $("#expenses").replaceChildren(...rows, tbl);
}

function layersText(layers) {
  return layers.map((l) => `${l.remaining_qty} шт. × ${money(l.unit_cost_kop)} (партия от ${dm(l.doc_date)})`).join("; ");
}

function renderStock(s) {
  $("#stockCaption").textContent =
    `${capitalize(asOfText(s))}, по себестоимости FIFO. Склад общий для Ozon и WB — фильтр площадки к остаткам не применяется.`;
  $("#stock").replaceChildren(table([
    { title: "Товар", value: (p) => p.name, text: true },
    { title: "Кол-во", value: (p) => `${p.qty} шт.` },
    { title: "Стоимость", value: (p) => money(p.value_kop) },
    { title: "Партии", value: (p) => el("span", { class: "layers", text: layersText(p.layers) }), text: true },
  ], s.products, {
    footer: ["Итого", `${s.qty} шт.`, money(s.value_kop), ""],
    onRow: () => openStockDetail(s),
    empty: "Остатков нет",
  }));
}

function salesProfitColumns() {
  return [
    { title: "Дата", value: (s) => dmy(s.sale_date), text: true },
    { title: "Площадка", value: (s) => s.marketplace_name, text: true },
    { title: "Товар", value: (s) => s.product_name, text: true },
    { title: "Кол-во", value: (s) => s.qty },
    { title: "Выручка", value: (s) => money(s.revenue_kop) },
    { title: "Себестоимость", value: (s) => money(s.cogs_kop), cls: (s) => (s.cost_complete ? "" : "neg") },
    { title: "Расходы", value: (s) => money(s.expenses_kop) },
    { title: "Прибыль", value: (s) => (s.profit_kop === null ? "не рассчитана" : money(s.profit_kop)),
      cls: (s) => (s.profit_kop === null || s.profit_kop < 0 ? "neg" : "") },
    { title: "Маржа", value: (s) => pct(s.margin_pct) },
  ];
}

function renderOperations(d) {
  $("#salesTab").replaceChildren(table([
    ...salesProfitColumns(),
    { title: "Источник", value: (s) => sourceName(s.source), text: true },
  ], d.sales, {
    onRow: (s) => openSalesDetail("profit", [s], s, `Продажа ${dmy(s.sale_date)} · ${s.marketplace_name} · ${s.product_name}`, "эта продажа"),
  }));
  const r = d.receipts;
  $("#receiptsTab").replaceChildren(table([
    { title: "Дата", value: (x) => dmy(x.doc_date), text: true },
    { title: "Товар", value: (x) => x.product_name, text: true },
    { title: "Кол-во", value: (x) => `${x.qty} шт.` },
    { title: "Цена закупки", value: (x) => money(x.unit_cost_kop) },
    { title: "Сумма", value: (x) => money(x.amount_kop) },
    { title: "Источник", value: (x) => sourceName(x.source), text: true },
  ], r, { footer: ["Итого", "", `${r.reduce((a, x) => a + x.qty, 0)} шт.`, "", money(r.reduce((a, x) => a + x.amount_kop, 0)), ""] }));
  $("#importTab").replaceChildren(
    el("p", { class: "sub", text: "Повторная загрузка не создаёт дублей: операция ищется по ключу площадки и обновляется. Сверка: выручка в источнике против принятой." }),
    table([
      { title: "Время (UTC)", value: (x) => x.started_at, text: true },
      { title: "Площадка", value: (x) => x.marketplace, text: true },
      { title: "Статус", value: (x) => ({ ok: "успешно", partial: "частично", failed: "ошибка" }[x.status] || x.status), text: true },
      { title: "Получено", value: (x) => x.received },
      { title: "Новых", value: (x) => x.inserted },
      { title: "Обновлено", value: (x) => x.updated },
      { title: "Без изменений", value: (x) => x.unchanged },
      { title: "Отклонено", value: (x) => x.rejected, cls: (x) => (x.rejected ? "neg" : "") },
      { title: "Выручка в источнике", value: (x) => (x.source_revenue_kop === null ? "определена не полностью" : money(x.source_revenue_kop)) },
      { title: "Принято", value: (x) => money(x.accepted_revenue_kop),
        cls: (x) => (x.source_revenue_kop !== x.accepted_revenue_kop ? "neg" : "") },
      { title: "Ошибки", value: (x) => el("span", { class: "layers", text: x.errors.join("; ") }), text: true },
    ], state.meta.import_runs, { empty: "Загрузок ещё не было" }));
}

// ---------- детализация ----------
function openDialog(title, formula, content) {
  $("#detailTitle").textContent = title;
  $("#detailFormula").textContent = formula;
  $("#detailBody").replaceChildren(content);
  $("#detailDialog").showModal();
}

function allocationsText(s) {
  const parts = s.allocations.map((a) => `партия от ${dm(a.receipt_date)}: ${a.qty} × ${money(a.unit_cost_kop)} = ${money(a.cost_kop)}`);
  if (s.shortage_qty) parts.push(`не хватило ${s.shortage_qty} шт. — себестоимость неизвестна`);
  return parts.join("\n");
}

function openSalesDetail(kind, lines, t, title, subset) {
  const scope = filterDescription() + (subset ? `\nВ расшифровке: только ${subset}` : "");
  const complete = t.cost_complete;
  const totalsRow = (cells) => ["Итого", "", "", ...cells];
  let columns;
  let footer;
  let formula;
  if (kind === "revenue") {
    formula = `Выручка = Σ (количество × цена) = ${money(t.revenue_kop)}`;
    columns = [...salesProfitColumns().slice(0, 4),
      { title: "Цена", value: (s) => money(s.unit_price_kop) },
      { title: "Выручка", value: (s) => money(s.revenue_kop) }];
    footer = totalsRow([t.units, "", money(t.revenue_kop)]);
  } else if (kind === "cogs") {
    formula = "Себестоимость FIFO = Σ по списанным партиям (кол-во × цена закупки).\n" +
      "Партии списываются в порядке поступления, очередь общая для Ozon и WB." +
      ` Итого: ${money(t.cogs_kop)}${complete ? "" : " (известная часть)"}`;
    columns = [...salesProfitColumns().slice(0, 4),
      { title: "Списанные партии (FIFO)", value: (s) => el("span", { class: "layers", style: "white-space:pre-line", text: allocationsText(s) }), text: true },
      { title: "Себестоимость", value: (s) => money(s.cogs_kop), cls: (s) => (s.cost_complete ? "" : "neg") }];
    footer = totalsRow([t.units, "", money(t.cogs_kop)]);
  } else if (kind === "expenses") {
    formula = "Расходы = комиссия + логистика + реклама. Относятся к периоду по дате продажи, введены на всю продажу.\n" +
      `Итого: ${money(t.expenses_kop)} — ${pct(t.expenses_share_pct)} от выручки ${money(t.revenue_kop)}`;
    columns = [...salesProfitColumns().slice(0, 3),
      ...EXPENSE_TYPES.map(([k, name]) => ({ title: name, value: (s) => money(s[k]) })),
      { title: "Итого", value: (s) => money(s.expenses_kop) },
      { title: "% выручки", value: (s) => pct(s.expenses_share_pct) }];
    footer = ["Итого", "", "", ...EXPENSE_TYPES.map(([k]) => money(t[k])), money(t.expenses_kop), pct(t.expenses_share_pct)];
  } else {
    const profitText = complete ? money(t.profit_kop) : `не рассчитана полностью (не более ${money(t.profit_upper_bound_kop)})`;
    formula = `Прибыль = выручка − себестоимость FIFO − расходы площадок = ` +
      `${money(t.revenue_kop)} − ${money(t.cogs_kop)} − ${money(t.expenses_kop)} = ${profitText}.\n` +
      "Налоги и общехозяйственные расходы не учитываются (по условию задания).";
    if (kind === "margin") {
      formula = `Маржинальность = прибыль / выручка = ${complete ? money(t.profit_kop) : "—"} / ${money(t.revenue_kop)} = ${pct(t.margin_pct)}\n` +
        `Валовая маржа (без расходов площадок) = (выручка − себестоимость) / выручка = ${pct(t.gross_margin_pct)}\n` +
        "Итог — отношение сумм, а не среднее процентов по продажам.";
    }
    columns = [...salesProfitColumns().slice(0, 7), salesProfitColumns()[7], salesProfitColumns()[8]];
    columns.splice(6, 0, { title: "Партии FIFO", value: (s) => el("span", { class: "layers", style: "white-space:pre-line", text: allocationsText(s) }), text: true });
    footer = totalsRow([t.units, money(t.revenue_kop), money(t.cogs_kop), "", money(t.expenses_kop),
      complete ? money(t.profit_kop) : "не рассчитана", pct(t.margin_pct)]);
  }
  openDialog(title, `${formula}\n${scope}`, table(columns, lines, { footer }));
}

function openStockDetail(s) {
  const rows = s.products.flatMap((p) => p.layers);
  const r = s.reconciliation;
  const formula = `Остатки ${asOfText(s)} = поступило − списано продажами${s.as_of ? " (до этой даты)" : ""}. ` +
    "Оценка — по цене закупки оставшихся партий (FIFO).\n" +
    "Склад общий для Ozon и WB: фильтр площадки к остаткам не применяется, фильтр товара — применяется.\n" +
    `Сверка: закуплено ${money(r.purchased_kop)} = списано в себестоимость ${money(r.written_off_kop)} + остаток ${money(r.stock_kop)} ${r.ok ? "✓" : "✗ расхождение"}`;
  openDialog("Деньги в товарных остатках: партии", formula, table([
    { title: "Товар", value: (l) => l.product_name, text: true },
    { title: "Партия от", value: (l) => dmy(l.doc_date), text: true },
    { title: "Поступило", value: (l) => `${l.received_qty} шт.` },
    { title: "Осталось", value: (l) => `${l.remaining_qty} шт.` },
    { title: "Цена закупки", value: (l) => money(l.unit_cost_kop) },
    { title: "Стоимость", value: (l) => money(l.value_kop) },
  ], rows, { footer: ["Итого", "", "", `${s.qty} шт.`, "", money(s.value_kop)], empty: "Остатков нет" }));
}

// ---------- формы и действия ----------
function setupForms() {
  document.querySelectorAll("[data-open]").forEach((b) => b.addEventListener("click", () => {
    const dlg = document.getElementById(b.dataset.open);
    const form = dlg.querySelector("form");
    form.querySelector(".form-error").hidden = true;
    if (!form.date.value) form.date.value = filters().to || state.defaults.to || new Date().toISOString().slice(0, 10);
    dlg.showModal();
  }));
  document.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => b.closest("dialog").close()));
  document.querySelectorAll(".op-form").forEach((form) => form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const err = form.querySelector(".form-error");
    const payload = Object.fromEntries(new FormData(form).entries());
    try {
      await post(form.dataset.endpoint, payload);
    } catch (e) {
      err.textContent = e.message;
      err.hidden = false;
      return;
    }
    form.closest("dialog").close();
    form.reset();
    await loadMeta();
    await refresh();
    const f = filters();
    const outside = (f.from && payload.date < f.from) || (f.to && payload.date > f.to);
    toast(`${form.dataset.endpoint === "/api/sales" ? "Продажа добавлена" : "Поступление добавлено"}. FIFO и показатели пересчитаны.` +
      (outside ? "\nОперация вне выбранного периода — расширьте период, чтобы её увидеть." : ""));
  }));
}

function setupActions() {
  $("#filters").addEventListener("change", refresh);
  $("#allPeriod").addEventListener("click", () => {
    $("#filters").from.value = state.defaults.from;
    $("#filters").to.value = state.defaults.to;
    refresh();
  });
  $("#importBtn").addEventListener("click", async () => {
    try {
      const res = await post("/api/import");
      await loadMeta();
      await refresh();
      toast(res.runs.map((r) => `${r.marketplace}: получено ${r.received}, новых ${r.inserted}, обновлено ${r.updated}, ` +
        `без изменений ${r.unchanged}, отклонено ${r.rejected}`).join("\n"));
    } catch (e) { toast(e.message); }
  });
  $("#resetBtn").addEventListener("click", async () => {
    if (!confirm("Вернуть исходные данные задания? Все внесённые операции будут удалены.\n" +
      "Файлы data/mock_api не меняются: если вы их правили, кнопка «Загрузить из API» снова применит правки.")) return;
    try {
      await post("/api/reset", { confirm: true });
      state.defaults = { from: "", to: "" };
      $("#filters").reset();
      await loadMeta();
      await refresh();
      toast("Исходные данные задания восстановлены");
    } catch (e) { toast(e.message); }
  });
  document.querySelectorAll("[data-tab]").forEach((tab) => tab.addEventListener("click", () => {
    document.querySelectorAll("[data-tab]").forEach((t) => {
      t.setAttribute("aria-selected", String(t === tab));
      document.getElementById(t.dataset.tab).hidden = t !== tab;
    });
  }));
}

(async function init() {
  setupForms();
  setupActions();
  try {
    await loadMeta();
  } catch (e) {
    toast(e.message);
    return;
  }
  await refresh();
})();
