// App shell: hash router with view transitions, navigation, theme, time machine, command palette, API status.
import { $, $$, api, esc, h, icon, state, transition, closeDrawer, toast, REDUCED, SEG } from "./lib.js";
import { initFx } from "./fx.js";
import { initTape } from "./market.js";

const ROUTES = [
  { id: "overview", label: "Overview", group: "Research", icon: "chart", load: () => import("./pages/overview.js") },
  { id: "ask", label: "Ask", group: "Research", icon: "ask", load: () => import("./pages/ask.js") },
  { id: "companies", label: "Companies", group: "Research", icon: "companies", load: () => import("./pages/companies.js") },
  { id: "screener", label: "Screener", group: "Research", icon: "screener", load: () => import("./pages/screener.js") },
  { id: "trust", label: "Data quality", group: "Assurance", icon: "trust", load: () => import("./pages/trust.js") },
  { id: "redteam", label: "Red team", group: "Assurance", icon: "redteam", load: () => import("./pages/redteam.js") },
  { id: "about", label: "Methodology", group: "Assurance", icon: "about", load: () => import("./pages/about.js") },
];
const COMPANY = { load: () => import("./pages/company.js") };
const TIME_AWARE = new Set(["overview", "ask", "companies", "company", "screener"]);

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function longDate(iso) {
  const [y, m, d] = String(iso).split("-").map(Number);
  return y && m && d ? `${d} ${MONTHS[m - 1]} ${y}` : String(iso);
}

let current = null;
let renderToken = 0;

function parse() {
  const [id, arg] = location.hash.replace(/^#\/?/, "").split("/");
  if (id === "company" && arg) return { id: "company", arg: decodeURIComponent(arg) };
  return { id: ROUTES.some((r) => r.id === id) ? id : "overview", arg: null };
}

async function render() {
  const route = parse();
  const token = ++renderToken;
  const def = route.id === "company" ? COMPANY : ROUTES.find((r) => r.id === route.id);
  $$("#nav .nav-item").forEach((a) => a.classList.toggle("active", a.dataset.id === (route.id === "company" ? "companies" : route.id)));
  const mod = await def.load();
  if (token !== renderToken) return;
  const swap = async () => {
    if (current?.cleanup) current.cleanup();
    const view = $("#view");
    view.innerHTML = "";
    const page = h('<div class="page"></div>');
    view.append(page);
    crumbs(route);
    window.scrollTo({ top: 0, behavior: "instant" });
    current = { cleanup: await mod.render(page, route.arg) };
  };
  const vt = transition(swap);
  if (!vt) return;
  try { await vt.finished; } catch { /* a newer navigation interrupted this one */ }
}

function crumbs(route) {
  const r = ROUTES.find((x) => x.id === route.id);
  const c = $("#crumbs");
  if (route.id === "company") {
    const co = state.companies.find((x) => x.symbol === route.arg);
    c.innerHTML = `<a href="#/companies">Companies</a> ${icon("arrow", 14)} <b>${esc(co?.name || route.arg)}</b>`;
    document.title = `${co?.name || route.arg} · FinSight`;
  } else {
    c.innerHTML = "";                                         // the top bar already shows where you are
    document.title = route.id === "overview" ? "FinSight · Equity research" : `${r?.label || "Overview"} · FinSight`;
  }
  $("#timemachine").style.visibility = TIME_AWARE.has(route.id) ? "visible" : "hidden";
}

// ------------------------------------------------------------------------------------------------ theme --
function setThemeIcon() {
  $("#theme").innerHTML = icon(document.documentElement.dataset.theme === "light" ? "moon" : "sun", 17);
}
function toggleTheme(e) {
  const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  const apply = () => { document.documentElement.dataset.theme = next; localStorage.setItem("finsight-theme", next); setThemeIcon(); };
  if (!document.startViewTransition || REDUCED || document.visibilityState !== "visible") { apply(); return; }
  const r = e?.currentTarget?.getBoundingClientRect?.();       // the new theme spreads out from the toggle
  if (r) { document.documentElement.style.setProperty("--tx", `${r.left + r.width / 2}px`); document.documentElement.style.setProperty("--ty", `${r.top + r.height / 2}px`); }
  document.documentElement.classList.add("vt-theme");          // one snapshot of the whole page
  const vt = document.startViewTransition(apply);
  vt.finished.finally(() => document.documentElement.classList.remove("vt-theme")).catch(() => {});
}

// ------------------------------------------------------------------------------------------ colour themes --
const ACCENTS = [
  { id: "ledger", name: "Ledger", note: "Newsprint, ink and highlighter", sw: "linear-gradient(135deg,#f2ede2 0 50%,#14120e 50% 82%,#ffe14d 82%)" },
  { id: "iris", name: "Iris", note: "Violet and cyan glass", sw: "linear-gradient(135deg,#d9d2ff,#8b7bff,#54d0ea)" },
  { id: "lime", name: "Lime", note: "Electric lime and mint", sw: "linear-gradient(135deg,#f1ffc4,#c0f03c,#33e0b0)" },
  { id: "orchid", name: "Orchid", note: "Pink and violet", sw: "linear-gradient(135deg,#ffd6ee,#ff74b8,#a98bff)" },
  { id: "platinum", name: "Platinum", note: "Monochrome silver", sw: "linear-gradient(135deg,#ffffff,#c4c9d6,#5b6274)" },
];
const currentAccent = () => document.documentElement.dataset.accent || "iris";
function paintAccents() {
  $("#accent-pop").innerHTML = `<div class="k">Colour theme</div>${ACCENTS.map((a) => `
    <button class="accent-opt" role="menuitemradio" data-accent="${a.id}" aria-pressed="${a.id === currentAccent()}">
      <i style="background:${a.sw}"></i><span>${esc(a.name)}<small>${esc(a.note)}</small></span></button>`).join("")}`;
}
function setAccent(id) {
  const apply = () => {
    const flapNow = (id === "ledger") !== (currentAccent() === "ledger");
    if (id === "iris") delete document.documentElement.dataset.accent; else document.documentElement.dataset.accent = id;
    localStorage.setItem("finsight-accent", id);
    paintAccents();
    if (flapNow) render();                                    // numbers switch between count-up and split-flap
  };
  if (!document.startViewTransition || REDUCED || document.visibilityState !== "visible") { apply(); return; }
  const r = $("#accent").getBoundingClientRect();              // the new colours spread out from the picker
  document.documentElement.style.setProperty("--tx", `${r.left + r.width / 2}px`);
  document.documentElement.style.setProperty("--ty", `${r.top + r.height / 2}px`);
  document.documentElement.classList.add("vt-theme");
  const vt = document.startViewTransition(apply);
  vt.finished.finally(() => document.documentElement.classList.remove("vt-theme")).catch(() => {});
}
function initAccents() {
  const btn = $("#accent"), pop = $("#accent-pop");
  const open = (on) => { pop.classList.toggle("on", on); btn.setAttribute("aria-expanded", String(on)); if (on) pop.querySelector('[aria-pressed="true"]')?.focus(); };
  paintAccents();
  btn.addEventListener("click", (e) => { e.stopPropagation(); open(!pop.classList.contains("on")); });
  pop.addEventListener("click", (e) => { const b = e.target.closest("[data-accent]"); if (b) { setAccent(b.dataset.accent); open(false); btn.focus(); } });
  document.addEventListener("click", (e) => { if (!e.target.closest(".accent-wrap")) open(false); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && pop.classList.contains("on")) { open(false); btn.focus(); } });
}

// The Ledger masthead's dateline: today's date, what FinSight covers and how fresh the prices are.
function dateline(health = null) {
  const d = new Date();
  const day = d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  const n = state.companies.length || 26;
  $("#dateline").innerHTML = `<span>${esc(day)}</span><span class="mid">Equity research on ${n} listed Indian tech companies</span>
    <span>${health?.prices_through ? `Prices to ${esc(longDate(health.prices_through))}` : "NSE-listed companies"}</span>`;
}

// -------------------------------------------------------------------------------------------- time machine --
function setAsOf(v, announce = true) {
  state.asOf = v || "";
  sessionStorage.setItem("finsight-asof", state.asOf);
  const on = Boolean(state.asOf);
  $("#asof").value = state.asOf || new Date().toISOString().slice(0, 10);
  $("#timemachine").classList.toggle("on", on);
  const b = $("#tm-banner");
  b.classList.toggle("on", on);
  b.firstElementChild.innerHTML = on
    ? `${icon("clock", 17)} <span><b>Point-in-time view: ${esc(longDate(state.asOf))}.</b> Only data published by this date is used. Later results, restatements and documents are excluded.</span>`
    : "";
  dispatchEvent(new Event("finsight:asof"));
  if (announce) {
    toast(on ? `Showing data as of ${esc(longDate(state.asOf))}` : "Showing current data", on ? "warn" : "good", 2600);
    if (TIME_AWARE.has(parse().id)) render();
  }
}

// ------------------------------------------------------------------------------------------ command palette --
let palItems = [], palSel = 0;
function openPalette() {
  $("#palette").classList.add("on");
  const inp = $("#palette-input");
  inp.value = "";
  fillPalette("");
  setTimeout(() => inp.focus(), 30);
}
function closePalette() { $("#palette").classList.remove("on"); }
function fillPalette(q) {
  const ql = q.trim().toLowerCase();
  const pages = ROUTES.map((r) => ({ icon: r.icon, label: r.label, hint: "Page", go: () => (location.hash = `#/${r.id}`) }));
  const cos = state.companies.map((c) => ({
    icon: "companies", label: `${c.name}`, hint: c.symbol, color: SEG[c.segment],
    go: () => (location.hash = `#/company/${c.symbol}`),
  }));
  const extra = [{ icon: document.documentElement.dataset.theme === "light" ? "moon" : "sun", label: "Switch theme", hint: "Action", go: () => toggleTheme() }];
  for (const a of ACCENTS) if (a.id !== currentAccent()) extra.push({ icon: "spark", label: `Colour theme: ${a.name}`, hint: "Action", go: () => setAccent(a.id) });
  if (state.asOf) extra.push({ icon: "clock", label: "Return to current data", hint: "Action", go: () => setAsOf("") });
  let items = [...pages, ...cos, ...extra].filter((it) => !ql || `${it.label} ${it.hint}`.toLowerCase().includes(ql));
  if (ql.length > 3) items.unshift({ icon: "ask", label: `Ask: “${q.trim()}”`, hint: "Enter", go: () => askFromAnywhere(q.trim()) });
  palItems = items.slice(0, 40);
  palSel = 0;
  $("#palette-list").innerHTML = palItems.map((it, i) =>
    `<li data-i="${i}" class="${i === 0 ? "sel" : ""}">${it.color ? `<i class="seg-dot" style="background:${it.color}"></i>` : icon(it.icon, 17)}<span>${esc(it.label)}</span><span class="k">${esc(it.hint)}</span></li>`).join("")
    || '<li class="faint">Nothing matches.</li>';
}
function movePalette(d) {
  if (!palItems.length) return;
  palSel = (palSel + d + palItems.length) % palItems.length;
  $$("#palette-list li").forEach((li, i) => li.classList.toggle("sel", i === palSel));
  $("#palette-list li.sel")?.scrollIntoView({ block: "nearest" });
}
function runPalette(i = palSel) {
  const it = palItems[i];
  if (!it) return;
  closePalette();
  it.go();
}
export function askFromAnywhere(q) {
  sessionStorage.setItem("finsight-pending-q", q);
  if (parse().id === "ask") window.dispatchEvent(new CustomEvent("finsight:ask", { detail: q }));
  else location.hash = "#/ask";
}
window.finsightAsk = askFromAnywhere;

// -------------------------------------------------------------------------------------------------- boot --
async function boot() {
  $("#nav").innerHTML = ROUTES.map((r) =>
    `<a class="nav-item" href="#/${r.id}" data-id="${r.id}" title="${esc(r.group)}">${icon(r.icon, 15)}<span>${esc(r.label)}</span></a>`).join("");
  initFx();
  initTape();
  setThemeIcon();
  $("#theme").addEventListener("click", toggleTheme);
  initAccents();
  dateline();
  $("#asof").max = new Date().toISOString().slice(0, 10);
  $("#asof").min = "2018-04-01";
  setAsOf(state.asOf, false);
  $("#asof").addEventListener("change", (e) => {
    const v = e.target.value, today = new Date().toISOString().slice(0, 10);
    setAsOf(v && v < today ? v : "");
  });
  $("#asof-reset").addEventListener("click", () => setAsOf(""));
  $("#open-palette").addEventListener("click", openPalette);
  $("#palette").addEventListener("click", (e) => {
    const li = e.target.closest("li[data-i]");
    if (li) runPalette(Number(li.dataset.i));
    else if (!e.target.closest(".box")) closePalette();
  });
  $("#palette-input").addEventListener("input", (e) => fillPalette(e.target.value));
  $("#palette-input").addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { e.preventDefault(); movePalette(1); }
    if (e.key === "ArrowUp") { e.preventDefault(); movePalette(-1); }
    if (e.key === "Enter") { e.preventDefault(); runPalette(); }
  });
  $("#scrim").addEventListener("click", closeDrawer);
  $("#drawer-close").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openPalette(); }
    if (e.key === "Escape") { closePalette(); closeDrawer(); }
    if (e.key === "/" && !/INPUT|TEXTAREA/.test(document.activeElement.tagName)) { e.preventDefault(); openPalette(); }
  });
  window.addEventListener("hashchange", render);

  try {
    const [health, cos] = await Promise.all([api("/health"), api("/companies")]);
    state.companies = cos;
    state.demo = Boolean(health.demo);
    $("#api-status").textContent = `Connected · ${health.companies} companies${health.demo ? " · demo" : ""}`;
    const fresh = [];
    if (health.prices_through) fresh.push(`Prices to ${longDate(health.prices_through)}`);
    if (health.latest_filing) fresh.push(`Latest filing ${longDate(health.latest_filing)}`);
    $("#api-fresh").textContent = fresh.join(" · ");
    dateline(health);
    state.health = health;
    if (state.demo) {
      $(".site-foot").insertAdjacentHTML("afterbegin", `<span><b>Hosted demo:</b> a snapshot of figures, prices and
        governance data. Document search runs only in the full local system.</span>`);
      $("#api-status").textContent = `Hosted demo · ${health.companies} companies`;
    }
  } catch {
    $("#api-dot").classList.add("off");
    $("#api-status").textContent = "Server not reachable";
  }
  render();
}
boot();
