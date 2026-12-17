// Companies: all 26 as cards (latest revenue, growth and margin from the screener), filtered by segment and search.
import { $, $$, api, asOfParam, esc, h, icon, state, SEG, segmented, spotlight, crore, pct, initials } from "../lib.js";

export async function render(page) {
  page.innerHTML = `
    <span class="eyebrow">Coverage universe</span>
    <h1 class="title">Companies</h1>
    <p class="lede">26 listed companies in IT services, AI and engineering, and fintech. Financials, prices and governance
      data cover all 26. Annual reports and earnings-call transcripts cover the five marked
      <span class="pill info">${icon("doc", 12)} documents</span>; management commentary is available only for those.</p>
    <div class="toolbar">
      <div class="segmented" id="seg"><button class="active" data-v="">All</button>${Object.keys(SEG).map((s) =>
        `<button data-v="${esc(s)}"><i class="seg-dot" style="background:${SEG[s]};margin-right:6px"></i>${esc(s)}</button>`).join("")}</div>
      <input class="input" id="find" placeholder="Filter by name or symbol" aria-label="Filter companies">
      <span class="faint" id="count" style="margin-left:auto;font-size:13px"></span>
    </div>
    <div class="co-grid stagger" id="grid"></div>`;

  const grid = $("#grid", page);
  const cos = state.companies.length ? state.companies : await api("/companies");
  let stats = {};
  try {
    const [rev, margin, growth] = await Promise.all(["revenue", "operating_margin", "revenue_yoy"].map(
      (m) => api("/screener", { metric: m, ...asOfParam() })));
    const by = (d) => Object.fromEntries(d.rows.map((r) => [r.symbol, r.value]));
    const r = by(rev), m = by(margin), g = by(growth);
    stats = Object.fromEntries(cos.map((c) => [c.symbol, { rev: r[c.symbol], margin: m[c.symbol], growth: g[c.symbol] }]));
    stats._period = rev.period_label;
  } catch { /* cards still work without figures */ }

  grid.innerHTML = cos.map((c, i) => {
    const s = stats[c.symbol] || {};
    return `<a class="card hover spot co-card" style="--i:${i};text-decoration:none;color:inherit" href="#/company/${esc(c.symbol)}"
        data-seg="${esc(c.segment)}" data-key="${esc(`${c.name} ${c.symbol}`.toLowerCase())}">
      <span class="go">${icon("arrow", 18)}</span>
      <div class="co-top"><div class="avatar" style="--c:${SEG[c.segment]}">${esc(initials(c.symbol))}</div>
        <div style="min-width:0"><div class="co-name">${esc(c.name)}</div>
          <div class="co-sym"><span>${esc(c.symbol)}</span><i class="seg-dot" style="background:${SEG[c.segment]}"></i><span class="ell">${esc(c.segment)}</span></div></div></div>
      <div>${c.doc_coverage ? `<span class="pill info">${icon("doc", 12)} annual reports + calls</span>` : '<span class="pill">figures + governance</span>'}</div>
      <div class="co-stats">
        <div>Revenue ${esc(stats._period || "")}<b>${esc(s.rev !== undefined ? crore(s.rev).replace(" cr", "") : "n/a")}</b></div>
        <div>Growth<b style="color:${s.growth > 0 ? "var(--good)" : s.growth < 0 ? "var(--bad)" : "inherit"}">${esc(s.growth !== undefined ? (s.growth > 0 ? "+" : "") + pct(s.growth) : "n/a")}</b></div>
        <div>Op. margin<b>${esc(s.margin !== undefined ? pct(s.margin) : "n/a")}</b></div>
      </div></a>`;
  }).join("");
  spotlight(grid);

  let seg = "", q = "";
  const apply = () => {
    let n = 0;
    $$(".co-card", grid).forEach((card) => {
      const show = (!seg || card.dataset.seg === seg) && (!q || card.dataset.key.includes(q));
      card.classList.toggle("hide", !show);
      if (show) { card.style.setProperty("--i", n++); card.style.animation = "none"; void card.offsetWidth; card.style.animation = ""; }
    });
    $("#count", page).textContent = `${n} of ${cos.length} companies` + (stats._period ? ` · figures for ${stats._period}, revenue in ₹ crore` : "");
  };
  segmented($("#seg", page), (v) => { seg = v; apply(); });
  $("#find", page).addEventListener("input", (e) => { q = e.target.value.trim().toLowerCase(); apply(); });
  apply();
}
