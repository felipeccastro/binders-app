// Binders — landing page only. Two small jobs: cycle the questions through
// the command bar, and reveal sections as they arrive. Both degrade to a
// static page if anything here is unavailable.
(() => {
  "use strict";

  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;

  // ── The command bar reads the brief's own questions, one at a time ──────
  const q = document.querySelector("[data-questions]");
  if (q && !still) {
    const text = q.querySelector(".lp-q-text");
    const asks = JSON.parse(q.dataset.questions);
    let i = 0;
    setInterval(() => {
      q.dataset.swap = "";
      setTimeout(() => {
        i = (i + 1) % asks.length;
        text.textContent = asks[i];
        delete q.dataset.swap;
      }, 340);
    }, 3400);
  }

  if (!("IntersectionObserver" in window)) return;

  // ── The header grows a hairline once you've left the top ───────────────
  const head = document.querySelector(".lp-head");
  const top = document.querySelector("#top");
  if (head && top) {
    new IntersectionObserver(
      ([e]) => (e.isIntersecting ? delete head.dataset.stuck : (head.dataset.stuck = "")),
      { rootMargin: "-62px 0px 0px 0px" }
    ).observe(top);
  }

  // ── Sections arrive rather than appear ─────────────────────────────────
  const reveals = [...document.querySelectorAll(".lp-reveal")];
  if (reveals.length && !still) {
    document.documentElement.dataset.reveal = "";
    const show = new IntersectionObserver(
      (entries, obs) => {
        for (const e of entries) {
          if (!e.isIntersecting) continue;
          e.target.dataset.shown = "";
          obs.unobserve(e.target);
        }
      },
      { rootMargin: "0px 0px -12% 0px" }
    );
    for (const el of reveals) show.observe(el);
  }
})();
