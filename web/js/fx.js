// Motion and atmosphere: ambient backdrop, cursor light, loading bar, sliding nav highlight,
// card spotlight and tilt, click ripples and scroll reveal. Pure decoration: nothing here changes data or routing.
import { $, $$, REDUCED } from "./lib.js";

const FINE = matchMedia("(pointer: fine)").matches;

export function initFx() {
  ambient();
  loadbar();
  navInk();
  pointerFx();
  ripples();
  reveal();
  addEventListener("scroll", () => $(".topbar")?.classList.toggle("scrolled", scrollY > 4), { passive: true });
}

function ambient() {
  const el = document.createElement("div");
  el.className = "ambient";
  el.setAttribute("aria-hidden", "true");
  el.innerHTML = '<div class="grid"></div><i class="orb o1"></i><i class="orb o2"></i><i class="orb o3"></i><i class="cursor"></i>';
  document.body.prepend(el);
  if (REDUCED || !FINE) return;
  const c = el.querySelector(".cursor");
  let x = 0, y = 0, raf = 0;
  addEventListener("pointermove", (e) => {
    x = e.clientX; y = e.clientY;
    if (!raf) raf = requestAnimationFrame(() => { raf = 0; c.style.setProperty("--px", `${x}px`); c.style.setProperty("--py", `${y}px`); });
  }, { passive: true });
}

function loadbar() {
  const bar = document.createElement("div");
  bar.className = "loadbar";
  document.body.append(bar);
  let n = 0, t = 0;
  const set = () => { clearTimeout(t); if (n > 0) bar.classList.add("on"); else t = setTimeout(() => bar.classList.remove("on"), 250); };
  const orig = window.fetch.bind(window);
  window.fetch = (...args) => {
    n++; set();
    return orig(...args).finally(() => { n = Math.max(0, n - 1); set(); });
  };
}

function navInk() {
  const nav = $("#nav");
  if (!nav) return;
  const ink = document.createElement("div");
  ink.className = "nav-ink";
  nav.prepend(ink);
  const place = () => {
    const a = $(".nav-item.active", nav);
    if (!a) { if (ink.classList.contains("on")) ink.classList.remove("on"); return; }
    ink.style.transform = `translateY(${a.offsetTop}px)`;
    ink.style.height = `${a.offsetHeight}px`;
    if (!ink.classList.contains("on")) ink.classList.add("on");
  };
  new MutationObserver((muts) => { if (muts.some((m) => m.target !== ink)) place(); })
    .observe(nav, { attributes: true, subtree: true, attributeFilter: ["class"] });
  addEventListener("resize", place);
  place();
}

function pointerFx() {
  if (!FINE) return;
  let tilted = null;
  const untilt = () => { if (tilted) { tilted.style.removeProperty("--rx"); tilted.style.removeProperty("--ry"); tilted = null; } };
  document.addEventListener("pointermove", (e) => {
    const card = e.target.closest?.(".card");
    if (!card) { untilt(); return; }
    const r = card.getBoundingClientRect();
    const mx = e.clientX - r.left, my = e.clientY - r.top;
    card.style.setProperty("--mx", `${mx}px`);
    card.style.setProperty("--my", `${my}px`);
    if (REDUCED || !card.classList.contains("kpi")) { untilt(); return; }
    if (tilted !== card) untilt();
    tilted = card;
    card.style.setProperty("--ry", `${((mx / r.width) - 0.5) * 8}deg`);
    card.style.setProperty("--rx", `${(0.5 - (my / r.height)) * 8}deg`);
  }, { passive: true });
  document.addEventListener("pointerleave", untilt);
}

function ripples() {
  if (REDUCED) return;
  document.addEventListener("pointerdown", (e) => {
    const t = e.target.closest?.(".btn, .chip, .icon-btn, .nav-item, .search-trigger, .range button, .segmented button");
    if (!t || t.disabled) return;
    const r = t.getBoundingClientRect();
    const d = Math.max(r.width, r.height) * 2.2;
    const s = document.createElement("span");
    s.className = "ripple";
    s.style.cssText = `width:${d}px;height:${d}px;left:${e.clientX - r.left - d / 2}px;top:${e.clientY - r.top - d / 2}px`;
    t.append(s);
    s.addEventListener("animationend", () => s.remove());
  });
}

const REVEAL = ".card, .table-wrap, h2.section, .section-sub";
function reveal() {
  const view = $("#view");
  if (!view || REDUCED || !("IntersectionObserver" in window)) return;
  const io = new IntersectionObserver((entries) => {
    let i = 0;
    for (const en of entries) {
      if (!en.isIntersecting) continue;
      en.target.style.setProperty("--rd", `${Math.min(i++, 8) * 60}ms`);
      en.target.classList.add("in");
      io.unobserve(en.target);
      const el = en.target;
      const done = (ev) => {
        if (ev.target !== el || ev.propertyName !== "transform") return;
        el.removeEventListener("transitionend", done);
        el.classList.remove("rv", "in");
        el.style.removeProperty("--rd");
      };
      el.addEventListener("transitionend", done);
    }
  }, { threshold: 0.06, rootMargin: "0px 0px -4% 0px" });
  const take = (el) => {
    if (el.closest(".stagger, .rv, .drawer, .composer")) return;
    el.classList.add("rv");
    io.observe(el);
  };
  new MutationObserver((muts) => {
    for (const m of muts) for (const n of m.addedNodes) {
      if (n.nodeType !== 1) continue;
      if (n.matches(REVEAL)) take(n);
      $$(REVEAL, n).forEach(take);
    }
  }).observe(view, { childList: true, subtree: true });
}
