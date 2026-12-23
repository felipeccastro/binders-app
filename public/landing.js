// Binders — landing page only. Three small jobs: cycle the questions through
// the command bar, ask the AI section's questions one at a time, and reveal
// sections as they arrive. All three degrade to a static page if anything here
// is unavailable.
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

  // ── The AI section asks for itself ─────────────────────────────────────
  //    One question typed at a time, then the answer it takes: prose over
  //    records, records waiting to be confirmed, a chart, a form. Every scene
  //    is already in the page — this only types, waits, and swaps which one is
  //    showing, so with the script off the first scene is the section. It runs
  //    only while it is on screen, because nothing should animate in a tab
  //    nobody is looking at.
  const demo = document.querySelector("[data-ai-demo]");
  if (demo && !still) {
    const typed = demo.querySelector(".lp-demo-typed");
    const scenes = [...demo.querySelectorAll(".lp-scene")];
    const asks = JSON.parse(demo.dataset.aiDemo);
    const wait = (ms) => new Promise((done) => setTimeout(done, ms));
    let seen = false;
    new IntersectionObserver(([e]) => (seen = e.isIntersecting), { rootMargin: "-10% 0px" }).observe(demo);

    (async () => {
      for (let i = 0; scenes.length > 1; i = (i + 1) % asks.length) {
        while (!seen) await wait(500);
        typed.textContent = "";
        for (const ch of asks[i]) {
          typed.textContent += ch;
          await wait(ch === " " ? 44 : 26);
        }
        await wait(440);
        demo.dataset.working = "";
        await wait(820);
        delete demo.dataset.working;
        for (const [n, scene] of scenes.entries()) {
          delete scene.dataset.in;
          scene.hidden = n !== i;
        }
        scenes[i].dataset.in = "";
        await wait(4200);
      }
    })();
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
