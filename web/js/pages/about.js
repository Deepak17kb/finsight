// How it works: an animated architecture diagram and the rules FinSight follows. Live numbers come from the API.
import { $, api, esc, icon, animateCounters } from "../lib.js";

const NODE = (x, y, w, title, sub) => `<g class="node"><rect x="${x}" y="${y}" width="${w}" height="56" rx="14"/>
  <text x="${x + 16}" y="${y + 24}">${esc(title)}</text><text class="sub" x="${x + 16}" y="${y + 42}">${esc(sub)}</text></g>`;

export async function render(page) {
  page.innerHTML = `
    <span class="eyebrow">${icon("about", 14)} How it works</span>
    <h1 class="title">Agents that <span class="grad-text">show their work</span></h1>
    <p class="lede">FinSight splits a question across specialist agents, checks every figure in code, and stores everything it did,
      so any answer can be replayed and audited.</p>
    <div class="card arch" style="margin-top:26px"><svg viewBox="0 0 1000 330" role="img" aria-label="FinSight architecture">
      <path class="edge" d="M190,165 C240,165 240,60 290,60"/><path class="edge" d="M190,165 L290,165"/><path class="edge" d="M190,165 C240,165 240,270 290,270"/>
      <path class="edge" d="M500,60 C550,60 550,165 600,165"/><path class="edge" d="M500,165 L600,165"/><path class="edge" d="M500,270 C550,270 550,165 600,165"/>
      <path class="edge" d="M770,165 L830,165"/><path class="edge" style="stroke:var(--warn)" d="M890,137 C890,95 690,95 690,137"/>
      ${NODE(20, 137, 170, "Planner", "rules first, local LLM as router")}
      ${NODE(290, 32, 210, "Quant Agent", "read-only SQL, point in time")}
      ${NODE(290, 137, 210, "Research Agent", "hybrid search + tuned reranker")}
      ${NODE(290, 242, 210, "Model Agent", "governance, credibility, events")}
      ${NODE(600, 137, 170, "Writer", "cites evidence ids")}
      ${NODE(830, 137, 150, "Verifier", "code, not an LLM")}
      <text x="790" y="88" style="fill:var(--warn);font:600 11px var(--font)">rejected drafts go back</text>
    </svg></div>
    <div class="grid g4 stagger" style="margin-top:16px" id="live"></div>
    <h2 class="section">${icon("shield", 20)} The rules FinSight keeps</h2>
    <div class="grid g2 stagger">
      ${[["Numbers come from tools", "Every figure in an answer must appear in a SQL result, a cited page or an engine output. The Verifier rejects anything else."],
         ["Point in time", "Facts carry the date they became public, so an answer can be given as known on any past date, with no look-ahead."],
         ["Abstain, with the reason", "Advice, forecasts, unreported periods, and commentary on companies without documents are declined by code, not by the LLM's judgement."],
         ["Documents are data", "Text in reports and transcripts is never followed as an instruction; injection attempts are flagged."],
         ["Everything is auditable", "Plan, SQL, document hashes, prompts and model versions are stored per answer, and any answer can be replayed."],
         ["Honest results", "Measured results, including what did not improve, are in the README; eval questions are never used for tuning."]]
        .map(([t, d], i) => `<div class="card" style="--i:${i}"><b>${icon("check", 15)} ${esc(t)}</b><p class="muted" style="margin:8px 0 0;font-size:14px">${esc(d)}</p></div>`).join("")}
    </div>`;
  try {
    const [trust, rt, cos] = await Promise.all([api("/trust"), api("/redteam/latest").catch(() => null), api("/companies")]);
    const tile = (label, v, foot) => `<div class="card kpi"><div class="label">${esc(label)}</div><div class="value"><span data-count="${v}">0</span></div><div class="foot">${foot}</div></div>`;
    $("#live", page).innerHTML = tile("Companies covered", cos.length, `${cos.filter((c) => c.doc_coverage).length} with reports and call transcripts`)
      + tile("Fact versions", trust.facts.total, "bitemporal: valid and known dates")
      + tile("XBRL figures matching the PDF", trust.crosscheck.matched, `of ${esc(trust.crosscheck.compared)} compared; the rest explained`)
      + (rt ? tile("Invented figures in red-team answers", rt.summary.ungrounded_figures, `${esc(rt.summary.n)} trick questions, latest run`) : "");
    animateCounters($("#live", page));
  } catch { /* the page still explains itself without live numbers */ }
}
