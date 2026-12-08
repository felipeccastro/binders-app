// Binders — one script, no build step. Every feature degrades to plain forms
// and links when JavaScript is off. Custom elements:
//   <omni-bar>   search-as-you-type, commands rendered inline, file drop, collapse
//   <md-editor>  Markdown write/preview with image drop & paste
//   <tab-nav>    horizontal section nav for detail pages
//   <drop-zone>  drag-and-drop file inputs
"use strict";

const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch {} },
};

async function request(url, { method = "GET", body } = {}) {
  const res = await fetch(url, {
    method, body, credentials: "same-origin",
    headers: { "X-Requested-With": "XMLHttpRequest", "X-CSRF-Token": csrf() },
  });
  if (res.status === 401) { location.href = "/login"; throw new Error("signed out"); }
  return res;
}

async function upload(file) {
  const body = new FormData();
  body.append("file", file);
  body.append("authenticity_token", csrf());
  const res = await request("/uploads", { method: "POST", body });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

// Submits a form via fetch and swaps the response into `target`.
async function submitInline(form, target) {
  const btn = form.querySelector('[type="submit"], button:not([type])');
  btn?.setAttribute("disabled", "");
  try {
    const res = await request(form.action, { method: form.method || "POST", body: new FormData(form) });
    const html = await res.text();
    (target || form).outerHTML = html;
  } catch (e) {
    btn?.removeAttribute("disabled");
  }
}

// ── Omnibar ────────────────────────────────────────────────────────────────

class OmniBar extends HTMLElement {
  connectedCallback() {
    this.form = this.querySelector(".omni-form");
    this.input = this.querySelector('input[name="q"]');
    this.suggest = this.querySelector("omni-suggest");
    this.output = this.querySelector("omni-output");
    this.files = this.querySelector("omni-files");
    this.uploads = [];
    this.compact = this.dataset.size === "compact";

    if (this.compact && store.get("omni:collapsed") === "1") this.collapse(true, false);
    this.querySelector(".omni-toggle")?.addEventListener("click", () => this.collapse(!this.hasAttribute("data-collapsed")));

    const lookup = debounce(() => this.lookup(), 140);
    this.input.addEventListener("input", () => { this.running = false; lookup(); });
    this.input.addEventListener("keydown", (e) => this.keys(e));
    this.input.addEventListener("focus", () => this.input.value && this.lookup());
    this.form.addEventListener("submit", (e) => { e.preventDefault(); this.run(); });
    document.addEventListener("click", (e) => { if (!this.contains(e.target)) this.hideSuggest(); });

    this.querySelectorAll("[data-fill]").forEach((b) => b.addEventListener("click", () => {
      this.input.value = b.dataset.fill;
      this.input.focus();
      if (!b.dataset.fill.endsWith(" ")) this.run();
    }));

    // Forms rendered inside the answer post inline.
    this.output.addEventListener("submit", (e) => {
      const form = e.target.closest("form[data-inline]");
      if (!form) return;
      e.preventDefault();
      submitInline(form);
    });
    this.output.addEventListener("click", (e) => {
      if (e.target.closest(".answer-close")) this.output.innerHTML = "";
    });
    this.output.addEventListener("change", (e) => {
      const sel = e.target.closest("[data-retarget]");
      if (sel) document.getElementById(sel.dataset.retarget).action = `/${sel.value}/import`;
    });

    // Drop zone: files dropped anywhere on the bar are uploaded and held as chips.
    ["dragenter", "dragover"].forEach((t) => this.addEventListener(t, (e) => { e.preventDefault(); this.setAttribute("data-dragging", ""); }));
    ["dragleave", "drop"].forEach((t) => this.addEventListener(t, (e) => { e.preventDefault(); if (t === "drop" || !this.contains(e.relatedTarget)) this.removeAttribute("data-dragging"); }));
    this.addEventListener("drop", (e) => this.addFiles(e.dataTransfer.files));
    this.input.addEventListener("paste", (e) => { if (e.clipboardData.files.length) { e.preventDefault(); this.addFiles(e.clipboardData.files); } });

    document.addEventListener("keydown", (e) => this.shortcut(e));
  }

  // ⌘K / Ctrl+K anywhere, or "/" outside a field, opens the bar. Escape steps back.
  shortcut(e) {
    const typing = e.target.closest("input, textarea, select, [contenteditable]");
    if ((e.key === "k" && (e.metaKey || e.ctrlKey)) || (e.key === "/" && !typing)) {
      e.preventDefault();
      if (this.hasAttribute("data-collapsed")) this.collapse(false);
      this.input.focus();
      this.input.select();
    } else if (e.key === "Escape" && this.contains(e.target)) {
      if (!this.suggest.hidden) this.hideSuggest();
      else if (this.output.innerHTML) this.output.innerHTML = "";
      else this.input.blur();
    }
  }

  collapse(on, focus = true) {
    this.toggleAttribute("data-collapsed", on);
    const btn = this.querySelector(".omni-toggle");
    btn?.setAttribute("aria-expanded", String(!on));
    btn?.setAttribute("aria-label", on ? "Show the command bar" : "Hide the command bar");
    store.set("omni:collapsed", on ? "1" : null);
    if (!on && focus) this.input.focus();
  }

  async lookup() {
    const q = this.input.value.trim();
    if (q.length < 2 || this.running) return this.hideSuggest();
    const res = await request(`/search?q=${encodeURIComponent(q)}`);
    if (q !== this.input.value.trim() || this.running) return;
    this.suggest.innerHTML = await res.text();
    this.suggest.hidden = false;
    this.input.setAttribute("aria-expanded", "true");
    this.selected = -1;
  }

  hideSuggest() { this.suggest.hidden = true; this.input.setAttribute("aria-expanded", "false"); }

  keys(e) {
    const items = [...this.suggest.querySelectorAll(".suggest-item")];
    if (!items.length || this.suggest.hidden) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      this.selected = (this.selected + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
      items.forEach((el, i) => el.setAttribute("aria-selected", String(i === this.selected)));
      items[this.selected].scrollIntoView({ block: "nearest" });
    } else if (e.key === "Enter" && this.selected >= 0) {
      e.preventDefault();
      location.href = items[this.selected].href;
    }
  }

  async run() {
    const q = this.input.value.trim();
    if (!q && !this.uploads.length) return;
    this.running = true;
    this.hideSuggest();
    const body = new FormData(this.form);
    this.uploads.forEach((u) => body.append("upload_ids[]", u.id));
    this.output.innerHTML = '<omni-answer aria-busy="true"><p class="hint">Working on it…</p></omni-answer>';
    try {
      const res = await request("/omni", { method: "POST", body });
      this.output.innerHTML = await res.text();
      this.uploads = [];
      this.files.innerHTML = "";
      this.output.querySelector("input, select, textarea")?.focus({ preventScroll: true });
    } catch (e) {
      this.output.innerHTML = `<omni-answer><p class="form-error">Couldn't reach the server — try again.</p></omni-answer>`;
    }
  }

  addFiles(list) {
    [...list].forEach(async (file) => {
      const chip = document.createElement("span");
      chip.className = "file-chip";
      chip.dataset.state = "uploading";
      chip.textContent = file.name;
      this.files.append(chip);
      try {
        const u = await upload(file);
        this.uploads.push(u);
        chip.dataset.state = "ready";
        const x = Object.assign(document.createElement("button"), { type: "button", textContent: "×", ariaLabel: `Remove ${file.name}` });
        x.addEventListener("click", () => { this.uploads = this.uploads.filter((v) => v !== u); chip.remove(); });
        chip.append(x);
        if (!this.input.value) this.input.placeholder = u.csv ? "Press Go to import, or say what to do" : "Press Go to attach, or say what to do";
      } catch (e) {
        chip.textContent = `${file.name} — upload failed`;
      }
    });
  }
}
customElements.define("omni-bar", OmniBar);

// ── Markdown editor ────────────────────────────────────────────────────────

class MdEditor extends HTMLElement {
  connectedCallback() {
    this.textarea = this.querySelector("textarea");
    const tabs = document.createElement("div");
    tabs.className = "md-tabs";
    tabs.innerHTML = '<button type="button" aria-pressed="true">Write</button><button type="button" aria-pressed="false">Preview</button>';
    this.prepend(tabs);
    this.preview = Object.assign(document.createElement("div"), { className: "md-preview prose", hidden: true });
    this.append(this.preview);
    const [write, prev] = tabs.children;
    write.addEventListener("click", () => this.mode(false, write, prev));
    prev.addEventListener("click", () => this.mode(true, write, prev));

    this.textarea.addEventListener("dragover", (e) => { e.preventDefault(); this.setAttribute("data-over", ""); });
    this.textarea.addEventListener("dragleave", () => this.removeAttribute("data-over"));
    this.textarea.addEventListener("drop", (e) => { e.preventDefault(); e.stopPropagation(); this.removeAttribute("data-over"); this.embed(e.dataTransfer.files); });
    this.textarea.addEventListener("paste", (e) => { if (e.clipboardData.files.length) { e.preventDefault(); this.embed(e.clipboardData.files); } });
  }

  async mode(preview, write, prev) {
    write.setAttribute("aria-pressed", String(!preview));
    prev.setAttribute("aria-pressed", String(preview));
    if (preview) {
      const body = new FormData();
      body.append("text", this.textarea.value);
      body.append("authenticity_token", csrf());
      this.preview.innerHTML = await (await request("/markdown", { method: "POST", body })).text() || '<p class="hint">Nothing to preview.</p>';
      this.preview.style.minHeight = `${this.textarea.offsetHeight}px`;
    }
    this.textarea.hidden = preview;
    this.preview.hidden = !preview;
  }

  async embed(files) {
    for (const file of files) {
      const marker = `![Uploading ${file.name}…]()`;
      this.insert(marker);
      try {
        const u = await upload(file);
        this.textarea.value = this.textarea.value.replace(marker, u.markdown);
      } catch {
        this.textarea.value = this.textarea.value.replace(marker, "");
      }
    }
  }

  insert(text) {
    const t = this.textarea;
    const { selectionStart: s, selectionEnd: e, value: v } = t;
    const pad = s > 0 && v[s - 1] !== "\n" ? "\n" : "";
    t.value = v.slice(0, s) + pad + text + "\n" + v.slice(e);
    t.selectionStart = t.selectionEnd = s + pad.length + text.length + 1;
  }
}
customElements.define("md-editor", MdEditor);

// ── Tab nav: one section at a time, hash-addressable ──────────────────────

class TabNav extends HTMLElement {
  connectedCallback() {
    this.links = [...this.querySelectorAll('a[href^="#"]')];
    this.sections = this.links.map((a) => document.getElementById(a.hash.slice(1))).filter(Boolean);
    if (!this.sections.length) return;
    this.setAttribute("data-js", "");
    this.links.forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); this.show(a.hash.slice(1)); history.replaceState(null, "", a.hash); }));
    window.addEventListener("hashchange", () => this.show(location.hash.slice(1)));
    const target = location.hash.slice(1);
    const owner = target && this.sections.find((s) => s.id === target || s.querySelector(`#${CSS.escape(target)}`));
    this.show(owner ? owner.id : this.sections[0].id, !!owner);
  }

  show(id, scroll = false) {
    if (!this.sections.some((s) => s.id === id)) return;
    this.sections.forEach((s) => s.toggleAttribute("data-active", s.id === id));
    this.links.forEach((a) => a.setAttribute("aria-current", String(a.hash === `#${id}`)));
    this.links.find((a) => a.hash === `#${id}`)?.scrollIntoView({ inline: "nearest", block: "nearest" });
    if (scroll) this.scrollIntoView({ block: "start" });
  }
}
customElements.define("tab-nav", TabNav);

// ── Drop zones for file inputs ────────────────────────────────────────────

class DropZone extends HTMLElement {
  connectedCallback() {
    const input = this.querySelector('input[type="file"]');
    const label = this.querySelector("label");
    const original = label.firstChild.textContent;
    const show = () => { label.firstChild.textContent = input.files.length ? `${[...input.files].map((f) => f.name).join(", ")} ` : original; };
    input.addEventListener("change", show);
    ["dragenter", "dragover"].forEach((t) => this.addEventListener(t, (e) => { e.preventDefault(); this.setAttribute("data-over", ""); }));
    ["dragleave", "drop"].forEach((t) => this.addEventListener(t, () => this.removeAttribute("data-over")));
    this.addEventListener("drop", (e) => {
      e.preventDefault();
      input.files = e.dataTransfer.files;
      show();
      if (input.files.length) input.form.requestSubmit();
    });
  }
}
customElements.define("drop-zone", DropZone);

// ── Small behaviours ──────────────────────────────────────────────────────

document.addEventListener("change", (e) => {
  if (e.target.matches("select[data-autosubmit]")) e.target.form.requestSubmit();
});

document.addEventListener("submit", (e) => {
  const form = e.target;
  if (form.dataset.confirm && !confirm(form.dataset.confirm)) { e.preventDefault(); return; }
  if (form.hasAttribute("data-toggle")) {
    e.preventDefault();
    const li = form.closest("li");
    const btn = form.querySelector("button");
    request(form.action, { method: "POST", body: new FormData(form) }).then((res) => {
      if (!res.ok) return form.submit();
      li.classList.toggle("done");
      btn.setAttribute("aria-pressed", String(li.classList.contains("done")));
    });
  }
});
