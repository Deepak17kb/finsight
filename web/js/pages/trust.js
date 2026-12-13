// Data trust: what FinSight's own checks found. Counters, the errors caught in companies' filings (XBRL value struck
// through next to the audited PDF value), FinSight's own mistake, explained differences and a restatement timeline.
import { $, api, esc, h, icon, indian, animateCounters, showPage, parseCitation, stagger } from "../lib.js";
import { ring } from "../charts.js";

const KIND_ICON = { classification: "🔀", regrouping: "🔁", restatement: "✏️", explained: "ℹ️" };

function money(metric, v) {
  if (v === null || v === undefined) return "n/a";
  if (metric.startsWith("eps")) return `₹${v.toFixed(2)}`;
  return `₹${indian(v / 1e7, Math.abs(v) < 1e9 ? 1 : 0)} cr`;
}
const pretty = (m) => m.replace(/_/g, " ");

function caughtCard(i, n) {
  const ex = i.examples?.[0];
  const cite = ex?.citation || i.citation;
  const c = parseCitation(cite || "");
  return `<div class="card caught" style="--i:${n}">
    <div class="caught-head"><span class="pill bad">${icon("alert", 13)} ${esc(i.kind === "our_extraction" ? "FinSight's own mistake" : "filing error")}</span>
      <b style="font-size:16px">${esc(i.symbol)}</b><span class="muted">${esc(i.period)}</span>
      <span class="faint" style="font-size:12.5px">${esc(i.metrics.slice(0, 3).map(pretty).join(", "))}${i.metrics.length > 3 ? ` and ${i.metrics.length - 3} more` : ""}</span></div>
    ${ex ? `<div class="vs"><div class="side bad"><small>Exchange XBRL filing</small><b>${esc(money(ex.metric, ex.xbrl))}</b></div><span class="arrow">${icon("arrow", 20)}</span>
      <div class="side good"><small>Audited PDF</small><b>${esc(money(ex.metric, ex.other))}</b></div></div>` : ""}
    <p class="muted" style="font-size:14px;margin:8px 0">${esc(i.note)}</p>
    <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;font-size:12.5px">
      <span class="pill info">${icon("search", 12)} found by ${esc(i.found_by)}</span><span class="pill good wrap">${icon("check", 12)} ${esc(i.action)}</span>
      ${c ? `<button class="btn" style="padding:4px 10px;font-size:12px;margin-left:auto" data-path="${esc(c.path)}" data-p="${esc(c.page || 1)}" data-v="${esc(ex && ex.other ? String(Math.abs(ex.metric.startsWith("eps") ? ex.other : ex.other / 1e7)) : "")}">${icon("doc", 13)} Evidence${c.page ? `, p.${esc(c.page)}` : ""}</button>` : ""}</div></div>`;
}

export async function render(page) {
  page.innerHTML = '<div class="skeleton" style="height:420px;margin-top:20px"></div>';
  const t = await api("/trust");
  const cc = t.crosscheck, issues = t.issues;
  const caught = issues.filter((i) => i.kind === "filing_error"), ours = issues.filter((i) => i.kind === "our_extraction");
  const rest = issues.filter((i) => !["filing_error", "our_extraction"].includes(i.kind));

  page.innerHTML = `
    <span class="eyebrow">${icon("trust", 14)} Data trust</span>
    <h1 class="title">FinSight checks <span class="grad-text">its own numbers</span></h1>
    <p class="lede">Every figure that can be is loaded twice, from the exchange's XBRL filing and from the annual report or results PDF.
      The two are compared, quarters must add up to the year, and an anomaly model looks for strange movements. Values are never edited by hand.</p>
    <div class="grid" style="grid-template-columns:auto 1fr;gap:16px;margin-top:26px;align-items:stretch">
      <div class="card" style="display:grid;place-items:center;padding:24px 34px" id="ring"></div>
      <div class="grid g3 stagger" id="stats">
        <div class="card kpi big-stat" style="--kpi-c:var(--accent)"><div class="label">Fact versions stored</div><div class="value"><span data-count="${t.facts.total}">0</span></div>
          <div class="foot">${esc(indian(t.facts.by_source.xbrl || 0))} XBRL · ${esc(indian(t.facts.by_source.pdf || 0))} PDF · ${esc(t.facts.companies)} companies</div></div>
        <div class="card kpi big-stat" style="--kpi-c:var(--bad)"><div class="label">Errors caught in companies' own filings</div><div class="value"><span data-count="${caught.length}">0</span></div>
          <div class="foot">kept out of every answer</div></div>
        <div class="card kpi big-stat" style="--kpi-c:var(--good)"><div class="label">Open data-quality flags</div><div class="value"><span data-count="${t.flags.open}">0</span></div>
          <div class="foot">${t.flags.open ? "need review" : "nothing unexplained"}</div></div>
      </div></div>

    <h2 class="section">${icon("alert", 20)} Errors caught in the companies' own filings</h2>
    <p class="section-sub">Mistakes in what the companies filed with the exchange. FinSight uses the audited PDF figure, or leaves the period out; it never rescales or patches a value.</p>
    <div class="grid g2 stagger" id="caught">${caught.map(caughtCard).join("")}</div>
    ${ours.length ? `<h2 class="section">${icon("pen", 20)} FinSight's own mistake, caught by the same checks</h2><div class="grid g2">${ours.map(caughtCard).join("")}</div>` : ""}

    <h2 class="section">${icon("check", 20)} Differences that are not errors</h2>
    <p class="section-sub">Both values are right; the company presents them differently. FinSight keeps both and never mixes versions within a period.</p>
    <div>${rest.map((i) => `<details class="acc"><summary><span>${KIND_ICON[i.kind] || "ℹ️"}</span><b>${esc(i.symbol)}</b>
        <span class="muted" style="font-weight:500">${esc(i.metrics.slice(0, 3).map(pretty).join(", "))}${i.metrics.length > 3 ? " …" : ""} · ${esc(i.period)}</span>
        <span class="pill">${esc(i.kind_label)}</span><span class="chev">${icon("arrow", 16)}</span></summary>
        <div class="acc-body"><p>${esc(i.note)}</p>
        ${i.examples?.length ? `<div class="table-wrap"><table class="t"><thead><tr><th>Figure</th><th>Period</th><th class="r">XBRL</th><th class="r">PDF</th><th class="r">Gap</th></tr></thead><tbody>
          ${i.examples.map((e) => `<tr><td>${esc(pretty(e.metric))}</td><td>${esc(e.period)}</td><td class="r">${esc(money(e.metric, e.xbrl))}</td><td class="r">${esc(money(e.metric, e.other))}</td>
            <td class="r">${esc(e.gap_pct === null ? "n/a" : `${e.gap_pct > 0 ? "+" : ""}${e.gap_pct.toFixed(1)}%`)}</td></tr>`).join("")}</tbody></table></div>` : ""}</div></details>`).join("")}</div>

    <h2 class="section">${icon("clock", 20)} Restatements: what was known, and when</h2>
    <p class="section-sub">Every version of a figure is stored with the date it became public. Set the time machine before the second date and FinSight answers with the first value.</p>
    <div class="card"><div class="timeline">${t.restatements.map((r, n) => `<div class="tl-item" style="animation-delay:${n * 70}ms">
      <div><b>${esc(r.symbol)}</b> · ${esc(pretty(r.metric))} · ${esc(r.period)} <span class="pill">${esc(r.source)}</span></div>
      <div class="muted num" style="font-size:14px;margin-top:4px">${esc(money(r.metric, r.first_value))} <span class="faint">known from ${esc(r.first_known)}</span>
        → <b style="color:var(--text)">${esc(money(r.metric, r.new_value))}</b> <span class="faint">from ${esc(r.new_known)}</span>
        ${r.change_pct !== null ? `<span class="delta ${r.change_pct >= 0 ? "up" : "down"}" style="margin-left:6px">${esc(`${r.change_pct > 0 ? "+" : ""}${r.change_pct.toFixed(2)}%`)}</span>` : ""}</div></div>`).join("")}</div></div>

    ${t.price_anomalies.length ? `<h2 class="section">${icon("chart", 20)} Price checks</h2><div class="grid g2">${t.price_anomalies.map((a) => `<div class="card"><b>${esc(a.symbol)}</b> · ${esc(a.date)}
      <span class="pill ${a.exclude ? "warn" : "good"}">${a.exclude ? "excluded from returns" : "kept: genuine"}</span><p class="muted" style="font-size:14px;margin-bottom:0">${esc(a.detail)}</p></div>`).join("")}</div>` : ""}
    <p class="faint" style="font-size:12.5px;margin-top:26px">${esc(t.note)}</p>`;

  $("#ring", page).append(ring(cc.matched / cc.compared, { size: 170, stroke: 14, center: `${cc.matched}/${cc.compared}`, sub: "XBRL = PDF", color: "var(--good)" }));
  $("#ring", page).append(h(`<div class="muted" style="font-size:12.5px;text-align:center;max-width:200px;margin-top:10px">${esc(cc.mismatched)} differences, every one explained below</div>`));
  stagger($("#caught", page));
  animateCounters(page);
  page.addEventListener("click", (e) => {
    const b = e.target.closest("[data-p]");
    if (b) showPage(b.dataset.path, Number(b.dataset.p), (b.dataset.v || "").split(",").filter(Boolean).map((v) => String(Math.round(Number(v) * 100) / 100)));
  });
}
