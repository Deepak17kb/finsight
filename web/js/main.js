// App shell: hash router with view transitions, navigation, theme, time machine, command palette, API status.
import { $, $$, api, esc, h, icon, state, transition, closeDrawer, toast, REDUCED, SEG } from "./lib.js";

const ROUTES = [
  { id: "ask", label: "Ask", icon: "ask", load: () => import("./pages/ask.js") },
  { id: "companies", label: "Companies", icon: "companies", load: () => import("./pages/companies.js") },
  { id: "screener", label: "Screener", icon: "screener", load: () => import("./pages/screener.js") },
  { id: "trust", label: "Data trust", icon: "trust", load: () => import("./pages/trust.js") },
  { id: "redteam", label: "Red team", icon: "redteam", load: () => import("./pages/redteam.js") },
  { id: "about", label: "How it works", icon: "about", load: () => import("./pages/about.js") },
];
const COMPANY = { load: () => import("./pages/company.js") };
const TIME_AWARE = new Set(["ask", "companies", "company", "screener"]);

let current = null;
let renderToken = 0;

function parse() {
  const [id, arg] = location.hash.replace(/^#\/?/, "").split("/");
  if (id === "company" && arg) return { id: "company", arg: decodeURIComponent(arg) };
  return { id: ROUTES.some((r) => r.id === id) ? id : "ask", arg: null };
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
  } else c.innerHTML = `<b>${esc(r?.label || "")}</b>`;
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
  const x = e?.clientX ?? innerWidth - 40, y = e?.clientY ?? 30;
  const r = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
  document.documentElement.classList.add("vt-theme");          // one snapshot of the whole page, revealed in a circle
  const vt = document.startViewTransition(apply);
  vt.finished.finally(() => document.documentElement.classList.remove("vt-theme"));
  vt.ready.then(() => document.documentElement.animate(
    { clipPath: [`circle(0 at ${x}px ${y}px)`, `circle(${r}px at ${x}px ${y}px)`] },
    { duration: 650, easing: "cubic-bezier(.22,1,.36,1)", pseudoElement: "::view-transition-new(root)" })).catch(() => {});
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
    ? `${icon("clock", 17)} <span><b>Time machine on.</b> FinSight sees only what had been filed by <b>${esc(state.asOf)}</b>: later results, restatements and documents are invisible to every agent.</span>`
    : "";
  if (announce) {
    toast(on ? `Time machine set to ${esc(state.asOf)}` : "Back to today's data", on ? "warn" : "good", 2600);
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
  if (state.asOf) extra.push({ icon: "clock", label: "Time machine: back to today", hint: "Action", go: () => setAsOf("") });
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
    `<a class="nav-item" href="#/${r.id}" data-id="${r.id}">${icon(r.icon, 19)}<span>${esc(r.label)}</span></a>`).join("");
  setThemeIcon();
  $("#theme").addEventListener("click", toggleTheme);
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
    $("#api-status").textContent = `Live · ${health.companies} companies${health.demo ? " · demo" : ""}`;
  } catch {
    $("#api-dot").classList.add("off");
    $("#api-status").textContent = "API not reachable";
  }
  render();
}
boot();
