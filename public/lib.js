// Binders — one script, no build step. Every feature degrades to plain forms
// and links when JavaScript is off. Custom elements:
//   <omni-bar>   search-as-you-type, commands rendered inline, file drop, collapse
//   <bulk-bar>   select-all and a live count for bulk operations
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
    const slot = target || form;
    const parent = slot.parentNode;
    slot.outerHTML = html;
    toasts.lift(parent); // a note that came back belongs in the rack, not mid-page
  } catch (e) {
    btn?.removeAttribute("disabled");
  }
}

// ── Toasts ─────────────────────────────────────────────────────────────────
//    Anything the app has to say about what just happened is said off to the
//    side and then goes away on its own. The rack lives in the layout so the
//    first note can be server-rendered and arrive without this file; notes
//    that come back inside a response are moved into it rather than left
//    sitting in the middle of the page.

const TOAST_LIFE = 5200;

const toasts = {
  rack() {
    return document.querySelector("toast-rack") ||
      document.body.appendChild(Object.assign(document.createElement("toast-rack"), { ariaLive: "polite" }));
  },

  // Takes an element, so a note the server rendered, one lifted out of a
  // response and one built here are all the same thing from now on.
  add(note) {
    this.rack().append(note);
    this.wear(note);
    return note;
  },

  say(message, { tone, link, linkText = "Open →" } = {}) {
    const note = document.createElement("flash-note");
    note.setAttribute("role", tone === "error" ? "alert" : "status");
    if (tone) note.dataset.tone = tone;
    note.append(Object.assign(document.createElement("span"), { textContent: message }));
    if (link) note.append(Object.assign(document.createElement("a"), { href: link, textContent: linkText }));
    return this.add(note);
  },

  // A note that came back inside a response belongs in the rack. Anything else
  // in that response — the records a command found, say — stays where it is.
  lift(root) {
    root?.querySelectorAll?.("done-note").forEach((n) => this.add(n));
  },

  // Hovering or focusing holds it: reading one shouldn't be a race, and a note
  // with a link in it has to stay still long enough to click.
  wear(note) {
    const dismiss = () => {
      if (note.dataset.going) return;
      note.dataset.going = "1";
      const out = note.getAnimations().filter((a) => a.playState === "running");
      Promise.allSettled(out.map((a) => a.finished)).then(() => note.remove());
    };
    let timer = setTimeout(dismiss, TOAST_LIFE);
    const hold = () => clearTimeout(timer);
    const resume = () => { timer = setTimeout(dismiss, 1600); };
    note.addEventListener("pointerenter", hold);
    note.addEventListener("focusin", hold);
    note.addEventListener("pointerleave", resume);
    note.addEventListener("focusout", resume);
    note.addEventListener("click", (e) => { if (!e.target.closest("a")) dismiss(); });
  },
};

document.querySelectorAll("toast-rack > *").forEach((n) => toasts.wear(n));

// Publishing hands you a link, so it goes to the clipboard in the same click.
// Copying needs the gesture that asked for it, and by the time the page has
// come back from the server there isn't one — so it happens here, and the
// note on the other side says whether it worked.
const COPIED = "binders:copied";

document.addEventListener("click", (e) => {
  const el = e.target.closest("[data-copy]");
  if (!el?.dataset.copy) return;
  navigator.clipboard?.writeText(el.dataset.copy)
    .then(() => {
      try { sessionStorage.setItem(COPIED, "1"); } catch {}
      // A button that stays on screen says so itself; the ones that hand over a
      // link are gone by the time the page comes back, and the note covers those.
      el.dataset.copied = "";
      setTimeout(() => delete el.dataset.copied, 1600);
    })
    .catch(() => {});
});

(() => {
  let copied = null;
  try { copied = sessionStorage.getItem(COPIED); sessionStorage.removeItem(COPIED); } catch {}
  if (!copied) return;
  const note = document.querySelector("toast-rack > *");
  if (note) note.append(Object.assign(document.createElement("em"), { textContent: "Link copied" }));
  else toasts.say("Link copied");
})();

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
      const html = await res.text();
      this.uploads = [];
      this.files.innerHTML = "";
      // Results print into the page and stay there; only quick answers (a form,
      // a sentence) live in the bar. Either way the query stays selected, so a
      // follow-up such as "only the urgent ones" is one keystroke away.
      if (res.headers.get("X-Omni-Target") === "document") {
        const main = document.getElementById("main");
        main.innerHTML = html;
        toasts.lift(main);
        this.output.innerHTML = "";
        window.scrollTo({ top: 0, behavior: "smooth" });
        main.querySelector("results-view")?.focus({ preventScroll: true });
        this.input.select();
      } else {
        this.output.innerHTML = html;
        toasts.lift(this.output);
        this.output.querySelector("input, select, textarea")?.focus({ preventScroll: true });
      }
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

// ── Text edited where it is read ──────────────────────────────────────────
//    A record's name and description have no edit mode: the prose *is* the
//    editor. Bold, italic, lists and quotes come from the keys people already
//    use and from a bar that appears over a selection — nobody has to know
//    Markdown. Markdown is still what gets stored, so search, exports and
//    published pages read exactly what they always did; this turns the
//    rendered HTML back into it on the way out.

const mdInline = (node) => {
  let out = "";
  for (const n of node.childNodes) {
    if (n.nodeType === 3) { out += n.data.replace(/\s+/g, " "); continue; }
    const tag = n.tagName;
    const inner = () => mdInline(n).trim();
    if (tag === "BR") out += "\n";
    else if (tag === "STRONG" || tag === "B") out += inner() && `**${inner()}**`;
    else if (tag === "EM" || tag === "I") out += inner() && `*${inner()}*`;
    else if (tag === "DEL" || tag === "S" || tag === "STRIKE") out += inner() && `~~${inner()}~~`;
    else if (tag === "CODE") out += `\`${n.textContent}\``;
    else if (tag === "IMG") out += `![${n.alt || ""}](${n.getAttribute("src") || ""})`;
    else if (tag === "A") {
      const href = n.getAttribute("href") || "";
      const label = inner();
      out += !label || label === href ? href : `[${label}](${href})`;
    } else if (tag === "INPUT") continue; // a tick box is written as [x], below
    else out += mdInline(n);
  }
  return out;
};

const mdBlocks = (root) => {
  const out = [];
  const push = (s) => { if (s && s.trim()) out.push(s.trim()); };
  for (const n of root.childNodes) {
    if (n.nodeType === 3) { push(n.data); continue; }
    const tag = n.tagName;
    if (/^H[1-6]$/.test(tag)) push(`${"#".repeat(Math.min(4, Math.max(1, +tag[1] - 1)))} ${mdInline(n)}`);
    else if (tag === "UL" || tag === "OL") {
      push([...n.children].filter((li) => li.tagName === "LI").map((li, i) => {
        const box = li.querySelector('input[type="checkbox"]');
        return `${tag === "OL" ? `${i + 1}.` : "-"}${box ? ` [${box.checked ? "x" : " "}]` : ""} ${mdInline(li).trim()}`;
      }).join("\n"));
    } else if (tag === "BLOCKQUOTE") push(mdBlocks(n).map((line) => line.split("\n").map((l) => `> ${l}`).join("\n")).join("\n>\n"));
    else if (tag === "PRE") push("```\n" + n.textContent.replace(/\n+$/, "") + "\n```");
    else if (tag === "HR") push("---");
    else push(mdInline(n));
  }
  return out;
};

// The format bar: one for the page, shown over whatever is selected.
const formatBar = (() => {
  let bar = null;
  const BUTTONS = [
    ["bold", "Bold", '<path d="M4.5 2.5h4.2a2.75 2.75 0 0 1 0 5.5H4.5Zm0 5.5h4.9a2.75 2.75 0 0 1 0 5.5H4.5Z" fill="currentColor" stroke="none"/>'],
    ["italic", "Italic", '<path d="M6.5 2.75h5M4.5 13.25h5M9.6 2.9 7 13.1"/>'],
    ["insertUnorderedList", "Bulleted list", '<path d="M6 4h7.5M6 8h7.5M6 12h7.5"/><circle cx="3" cy="4" r="1" fill="currentColor" stroke="none"/><circle cx="3" cy="8" r="1" fill="currentColor" stroke="none"/><circle cx="3" cy="12" r="1" fill="currentColor" stroke="none"/>'],
    ["insertOrderedList", "Numbered list", '<path d="M6.5 4h7M6.5 8h7M6.5 12h7M2.2 2.9h.9V5.4M2 9.1c0-1.3 2-1.1 1.4 0L2 10.6h1.5M2 11.6h1.3L2.2 12.6c1 0 1.1 1.4-.2 1.1"/>'],
    ["blockquote", "Quote", '<path d="M3.5 12.5V8.2c0-2.3 1-3.9 3-4.7M9 12.5V8.2c0-2.3 1-3.9 3-4.7"/>'],
  ];

  const build = () => {
    bar = document.createElement("div");
    bar.className = "format-bar";
    bar.hidden = true;
    bar.innerHTML = BUTTONS.map(([cmd, label, path]) =>
      `<button type="button" data-cmd="${cmd}" title="${label}" aria-label="${label}">` +
      `<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" ` +
      `stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">${path}</svg></button>`).join("");
    // mousedown, not click: the selection has to survive the press.
    bar.addEventListener("mousedown", (e) => {
      const btn = e.target.closest("button");
      if (!btn) return;
      e.preventDefault();
      const cmd = btn.dataset.cmd;
      if (cmd === "blockquote") document.execCommand("formatBlock", false, "blockquote");
      else document.execCommand(cmd);
      bar.host?.dispatchEvent(new Event("input"));
    });
    document.body.append(bar);
  };

  return {
    show(host) {
      if (!bar) build();
      const sel = getSelection();
      if (!sel.rangeCount || sel.isCollapsed) return this.hide();
      const box = sel.getRangeAt(0).getBoundingClientRect();
      if (!box.width && !box.height) return this.hide();
      bar.host = host;
      bar.hidden = false;
      const left = box.left + box.width / 2 + scrollX;
      bar.style.top = `${Math.max(scrollY + 4, box.top + scrollY - bar.offsetHeight - 8)}px`;
      bar.style.left = `${Math.min(Math.max(left, 8 + bar.offsetWidth / 2), innerWidth - 8 - bar.offsetWidth / 2)}px`;
    },
    hide() { if (bar) { bar.hidden = true; bar.host = null; } },
  };
})();

class LiveText extends HTMLElement {
  connectedCallback() {
    if (this.wired) return;
    this.wired = true;
    this.rich = this.hasAttribute("data-rich");
    try { this.contentEditable = this.rich ? "true" : "plaintext-only"; } catch { this.contentEditable = "true"; }
    this.spellcheck = true;
    if (!this.getAttribute("role")) this.setAttribute("role", "textbox");
    if (this.rich) this.setAttribute("aria-multiline", "true");
    this.setAttribute("aria-label", this.dataset.empty || "Edit");
    // Two ways to be the editor for something. On a record it saves itself to
    // `data-url` as you type. In a form there is no record yet, so it writes
    // what it holds into the hidden input named by `data-for` and the form
    // carries it on submit.
    this.url = this.dataset.url;
    this.mirror = this.dataset.for && document.getElementById(this.dataset.for);
    this.last = this.read();

    this.addEventListener("input", () => { this.tidy(); this.mirror ? this.mirrorValue() : this.later(); });
    this.addEventListener("blur", () => { formatBar.hide(); this.save(); });
    this.addEventListener("paste", (e) => this.onPaste(e));
    this.addEventListener("keydown", (e) => this.onKey(e));
    if (this.rich) {
      this.addEventListener("mouseup", () => setTimeout(() => formatBar.show(this)));
      this.addEventListener("keyup", (e) => { if (e.shiftKey || e.key === "Escape") formatBar.show(this); });
      this.addEventListener("click", (e) => this.onClick(e));
      this.atoms();
    }
    this.tidy();
  }

  // A link to another record is a thing, not a run of text: you can't type
  // inside it, and it goes where it points. The browser won't follow a link
  // inside something editable on its own, so the click is handled here.
  atoms() {
    this.querySelectorAll("a.record-link").forEach((a) => { a.contentEditable = "false"; });
  }

  onClick(e) {
    const link = e.target.closest("a[href]");
    if (!link || !this.contains(link)) return;
    const href = link.getAttribute("href");
    if (!href || href.startsWith("#")) return;
    e.preventDefault();
    // Leaving for somewhere else shouldn't take an unsaved sentence with it.
    this.save();
    if (new URL(href, location.href).origin === location.origin) location.href = href;
    else open(href, "_blank", "noopener");
  }

  // What would be stored if it were saved right now.
  read() { return this.rich ? mdBlocks(this).join("\n\n") : this.textContent.trim(); }

  // A browser leaves a stray <br> behind when the last character goes; clearing
  // it lets the placeholder through.
  tidy() {
    if (!this.querySelector("img") && !this.textContent.trim() && this.innerHTML) this.innerHTML = "";
  }

  mirrorValue() { this.mirror.value = this.read(); }

  // Replaces what is written with Markdown, rendered. Used when picking a tag
  // on a new record brings that tag's template forward.
  async setMarkdown(markdown) {
    const body = new FormData();
    body.append("text", markdown);
    body.append("authenticity_token", csrf());
    const res = await request("/markdown", { method: "POST", body });
    this.innerHTML = res.ok ? await res.text() : "";
    this.tidy();
    if (this.rich) this.atoms();
    if (this.mirror) this.mirrorValue();
  }

  later() {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.save(), 1200);
  }

  async save() {
    clearTimeout(this.timer);
    if (!this.url) return; // a form carries its own value; there is nothing to save to yet
    const value = this.read();
    if (value === this.last) return;
    const body = new FormData();
    body.append(this.dataset.field, value);
    body.append("authenticity_token", csrf());
    this.setAttribute("data-saving", "");
    try {
      const res = await request(this.url, { method: "POST", body });
      if (!res.ok) throw new Error((await res.text()) || "Not saved");
      this.last = value;
      this.removeAttribute("data-error");
    } catch (e) {
      this.setAttribute("data-error", e.message.slice(0, 120));
    } finally {
      this.removeAttribute("data-saving");
    }
  }

  onKey(e) {
    if (e.key === "Escape") { this.blur(); return; }
    if (!this.rich && e.key === "Enter") { e.preventDefault(); this.blur(); return; }
    if (!(e.metaKey || e.ctrlKey)) return;
    const key = e.key.toLowerCase();
    const cmd = key === "b" ? "bold" : key === "i" ? "italic" : key === "u" ? "italic" : null;
    if (cmd && this.rich) { e.preventDefault(); document.execCommand(cmd); this.later(); }
    if (key === "s") { e.preventDefault(); this.save(); }
  }

  // Paste arrives as plain text so nothing foreign gets into the prose. A
  // record's address pasted in is left as it is — the server reads it back as
  // the record's name, and as the relation between the two.
  onPaste(e) {
    if (e.clipboardData?.files.length) return; // a file is the drop zone's business
    e.preventDefault();
    const text = e.clipboardData.getData("text/plain");
    document.execCommand("insertText", false, this.rich ? text : text.replace(/\s+/g, " ").trim());
  }
}
customElements.define("live-text", LiveText);

// Leaving the page mid-sentence shouldn't lose the sentence.
addEventListener("beforeunload", () => {
  document.querySelectorAll("live-text").forEach((el) => {
    if (!el.wired || !el.url || el.read() === el.last) return;
    const body = new FormData();
    body.append(el.dataset.field, el.read());
    body.append("authenticity_token", csrf());
    navigator.sendBeacon?.(el.url, body);
  });
});

document.addEventListener("selectionchange", () => {
  const sel = getSelection();
  const node = sel.anchorNode?.nodeType === 1 ? sel.anchorNode : sel.anchorNode?.parentElement;
  if (sel.isCollapsed || !node?.closest("live-text[data-rich]")) formatBar.hide();
});

// ── Section nav: every section stays on the page; the nav scrolls to them
//    and highlights whichever one you're reading. ─────────────────────────

class TabNav extends HTMLElement {
  connectedCallback() {
    this.links = [...this.querySelectorAll('a[href^="#"]')];
    this.sections = this.links.map((a) => document.getElementById(a.hash.slice(1))).filter(Boolean);
    if (!this.sections.length) return;
    this.links.forEach((a) => a.addEventListener("click", (e) => {
      const target = document.getElementById(a.hash.slice(1));
      if (!target) return;
      e.preventDefault();
      this.mark(target.id);
      this.locked = true;
      target.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
      history.replaceState(null, "", a.hash);
      clearTimeout(this.unlock);
      this.unlock = setTimeout(() => { this.locked = false; }, 700);
    }));
    const io = new IntersectionObserver((entries) => {
      if (this.locked) return;
      const visible = entries.filter((en) => en.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
      if (visible) this.mark(visible.target.id);
    }, { rootMargin: "-120px 0px -55% 0px" });
    this.sections.forEach((sec) => io.observe(sec));
    const start = location.hash.slice(1);
    const owner = start && this.sections.find((sec) => sec.id === start || sec.querySelector(`#${CSS.escape(start)}`));
    this.mark((owner || this.sections[0]).id);
  }

  mark(id) {
    this.links.forEach((a) => a.setAttribute("aria-current", String(a.hash === `#${id}`)));
    this.links.find((a) => a.hash === `#${id}`)?.scrollIntoView({ inline: "nearest", block: "nearest" });
  }
}
customElements.define("tab-nav", TabNav);

// ── Dialogs: links marked data-dialog open their form in a <dialog>. ──────
//    Saving closes it and refreshes (or opens the new record).

const dialog = (() => {
  let el;
  const ensure = () => {
    if (el) return el;
    el = document.createElement("dialog");
    el.className = "app-dialog";
    el.innerHTML = '<button type="button" class="dialog-close" aria-label="Close">×</button><div class="dialog-body"></div>';
    el.querySelector(".dialog-close").addEventListener("click", () => el.close());
    el.addEventListener("click", (e) => { if (e.target === el) el.close(); });
    el.addEventListener("submit", async (e) => {
      const form = e.target;
      if (form.method.toLowerCase() === "get") return;
      e.preventDefault();
      const btn = form.querySelector('[type="submit"], button:not([type])');
      btn?.setAttribute("disabled", "");
      const res = await request(form.action, { method: "POST", body: new FormData(form) });
      const html = await res.text();
      const wrap = document.createElement("div");
      wrap.innerHTML = html;
      const done = wrap.querySelector("done-note:not([data-tone])");
      if (res.ok && done) {
        const link = done.dataset.link;
        el.close();
        if (link && link.split("#")[0] !== location.pathname) location.href = link;
        else location.reload();
      } else {
        el.querySelector(".dialog-body").innerHTML = html;
        btn?.removeAttribute("disabled");
      }
    });
    document.body.append(el);
    return el;
  };
  return {
    async open(href) {
      const d = ensure();
      const body = d.querySelector(".dialog-body");
      body.innerHTML = '<p class="hint">Loading…</p>';
      d.showModal();
      const res = await request(href);
      body.innerHTML = await res.text();
      body.querySelector("input:not([type=hidden]), select, textarea")?.focus();
    },
  };
})();

document.addEventListener("click", (e) => {
  const link = e.target.closest("a[data-dialog]");
  if (!link || e.metaKey || e.ctrlKey || e.shiftKey) return;
  e.preventDefault();
  dialog.open(link.href);
});

// ── Drag and drop (mouse and touch) for boards and sortable lists ─────────
//    The whole card or row is the handle: with a mouse, drag past a few
//    pixels; on touch, press and hold. A plain click still opens the link.
//    Dropping posts the container's new order; moving to another column
//    also changes the status.

function sortable(root, { items, containers, statusOf }) {
  if (!root.dataset.reorder) return;
  let drag = null, press = null, justDragged = false;

  const start = () => {
    const { item, x, y } = press;
    press = null;
    const rect = item.getBoundingClientRect();
    const ghost = item.cloneNode(true);
    ghost.classList.add("drag-ghost");
    Object.assign(ghost.style, { width: `${rect.width}px`, left: `${rect.left}px`, top: `${rect.top}px` });
    document.body.append(ghost);
    item.classList.add("dragging");
    root.classList.add("is-dragging");
    navigator.vibrate?.(10);
    drag = { item, ghost, dx: x - rect.left, dy: y - rect.top, from: item.parentElement,
             startIndex: [...item.parentElement.querySelectorAll(items)].indexOf(item) };
  };

  const cancelPress = () => { if (press) { clearTimeout(press.timer); press = null; } };

  const finish = async () => {
    const { item, ghost, from, startIndex } = drag;
    drag = null;
    justDragged = true;
    setTimeout(() => { justDragged = false; }, 0);
    ghost.remove();
    item.classList.remove("dragging");
    root.classList.remove("is-dragging");
    const container = item.parentElement;
    const ids = [...container.querySelectorAll(items)].map((el) => el.dataset.id);
    if (container === from && ids.indexOf(item.dataset.id) === startIndex) return;
    const body = new FormData();
    body.append("authenticity_token", csrf());
    body.append("id", item.dataset.id);
    ids.forEach((id) => body.append("ids[]", id));
    const status = statusOf?.(container);
    if (status) body.append("status", status);
    const res = await request(root.dataset.reorder, { method: "POST", body });
    if (!res.ok) { location.reload(); return; }
    root.querySelectorAll("[data-status]").forEach((col) => {
      const count = col.querySelector(".count");
      if (count) count.textContent = col.querySelectorAll(items).length;
    });
  };

  root.addEventListener("pointerdown", (e) => {
    const item = e.target.closest(items);
    if (!item || e.button > 0 || e.target.closest("button, input, select, textarea, label, form")) return;
    press = { item, x: e.clientX, y: e.clientY, touch: e.pointerType !== "mouse" };
    if (press.touch) press.timer = setTimeout(start, 280);
  });

  root.addEventListener("pointermove", (e) => {
    if (press) {
      const moved = Math.hypot(e.clientX - press.x, e.clientY - press.y);
      if (press.touch) { if (moved > 8) cancelPress(); }   // it's a scroll
      else if (moved > 4) { start(); root.setPointerCapture?.(e.pointerId); }
      return;
    }
    if (!drag) return;
    drag.ghost.style.left = `${e.clientX - drag.dx}px`;
    drag.ghost.style.top = `${e.clientY - drag.dy}px`;
    drag.ghost.hidden = true;
    const under = document.elementFromPoint(e.clientX, e.clientY);
    drag.ghost.hidden = false;
    const container = under?.closest(containers);
    if (!container || !root.contains(container)) return;
    const siblings = [...container.querySelectorAll(items)].filter((el) => el !== drag.item);
    const next = siblings.find((el) => { const r = el.getBoundingClientRect(); return e.clientY < r.top + r.height / 2; });
    container.insertBefore(drag.item, next || null);
    // Keep the pointer's column in view on narrow, scrolling boards.
    const edge = 48, box = root.getBoundingClientRect();
    if (e.clientX > box.right - edge) root.scrollLeft += 12;
    else if (e.clientX < box.left + edge) root.scrollLeft -= 12;
  });

  ["pointerup", "pointercancel"].forEach((t) => root.addEventListener(t, () => { cancelPress(); if (drag) finish(); }));
  // Once a touch drag has started, stop the page from scrolling under it.
  root.addEventListener("touchmove", (e) => { if (drag) e.preventDefault(); }, { passive: false });
  root.addEventListener("contextmenu", (e) => { if (press || drag) e.preventDefault(); });
  root.addEventListener("dragstart", (e) => e.preventDefault());   // no native link dragging
  root.addEventListener("click", (e) => { if (justDragged) { e.preventDefault(); e.stopPropagation(); } }, true);
}

class KanbanBoard extends HTMLElement {
  connectedCallback() {
    sortable(this, { items: ".card", containers: ".cards", statusOf: (c) => c.closest("[data-status]")?.dataset.status });
  }
}
customElements.define("kanban-board", KanbanBoard);

class RecordList extends HTMLElement {
  connectedCallback() {
    if (this.dataset.reorder) sortable(this, { items: ".record-row", containers: "record-list" });
  }
}
customElements.define("record-list", RecordList);

// ── Bulk operations ───────────────────────────────────────────────────────
//    The list below is the selection. Select-all, a live count, and nothing
//    to apply until something is ticked. Without this the form still works.

class BulkBar extends HTMLElement {
  connectedCallback() {
    this.form = this.closest("form");
    if (!this.form) return;
    this.all = this.querySelector("[data-select-all]");
    this.count = this.querySelector(".bulk-count");
    this.apply = this.querySelector("[data-apply]");
    this.all?.addEventListener("change", () => {
      this.boxes().forEach((b) => { b.checked = this.all.checked; });
      this.sync();
    });
    this.form.addEventListener("change", (e) => { if (e.target.name === "ids[]") this.sync(); });
    this.sync();
  }

  boxes() { return [...this.form.querySelectorAll('input[name="ids[]"]')]; }

  sync() {
    const boxes = this.boxes(), picked = boxes.filter((b) => b.checked).length;
    this.count.textContent = picked ? `${picked} selected` : "Nothing selected";
    this.apply.disabled = !picked;
    this.toggleAttribute("data-active", picked > 0);
    if (this.all) {
      this.all.checked = picked > 0 && picked === boxes.length;
      this.all.indeterminate = picked > 0 && picked < boxes.length;
    }
  }
}
customElements.define("bulk-bar", BulkBar);

// ── The rail: menus, the filter drawer, and picking rows ──────────────────
//    Every menu and the filter drawer are <details>, so they open on their own
//    without this file. All that is added here is the manners: one open at a
//    time, Escape and a click outside close them, and focus goes back to the
//    glyph that opened it.

// A <details> hides everything inside it the instant `open` comes off, which
// leaves no frame for a closing animation to run in. So the attribute comes off
// last: `data-closing` puts the panel into its exit animation, and only when
// that has finished does the element actually close. Anything without an exit
// animation — the small menus — closes at once, as it always did.
function closePop(d, focus = true) {
  if (!d?.open || d.hasAttribute("data-closing")) return;
  const panel = d.querySelector(".drawer, .pop-panel");
  const finish = () => {
    d.removeAttribute("data-closing");
    d.open = false;
    if (focus) d.querySelector("summary")?.focus();
  };
  if (!panel) return finish();

  d.setAttribute("data-closing", "");
  // Ask what is actually running rather than what is declared: every panel
  // names an animation for the way in, and that one finished long ago. A menu
  // has nothing to play on the way out and closes in the same frame, which is
  // also what happens when motion is turned down and there are no animations
  // to run at all.
  const running = panel.getAnimations().filter((a) => a.playState === "running");
  if (!running.length) return finish();
  Promise.allSettled(running.map((a) => a.finished)).then(finish);
}

document.addEventListener("click", (e) => {
  // Hold the drawer at the edge it comes in from *before* the browser opens it.
  // The toggle event is queued rather than fired on the spot, so waiting for it
  // means the panel has already been painted several frames at its destination
  // — it appeared, sat there, then jumped back out to slide in.
  const arriving = e.target.closest("details.drawer-wrap > summary")?.parentElement;
  if (arriving && !arriving.open) arriving.setAttribute("data-arriving", "");

  const inside = e.target.closest("details.pop");
  document.querySelectorAll("details.pop[open]").forEach((d) => { if (d !== inside) closePop(d, false); });

  // Clicking the glyph of an open panel closes it, and the browser would do
  // that in one frame — so that way out goes through closePop like the others.
  const summary = e.target.closest("details.pop > summary");
  if (summary?.parentElement.open) { e.preventDefault(); closePop(summary.parentElement); return; }

  const close = e.target.closest("[data-pop-close]");
  if (close) { e.preventDefault(); closePop(close.closest("details.pop")); }
});

document.addEventListener("keydown", (e) => {
  const open = e.key === "Escape" && document.querySelector("details.pop[open]");
  if (open) closePop(open);
});

// The drawer covers the page, so the page behind it stops scrolling and the
// first thing you would type into is already focused. `toggle` doesn't bubble.
document.addEventListener("toggle", (e) => {
  if (!e.target.matches?.("details.drawer-wrap")) return;
  const wrap = e.target;
  document.body.classList.toggle("drawer-open", wrap.open);
  if (!wrap.open) return wrap.removeAttribute("data-arriving");

  wrap.removeAttribute("data-closing");
  wrap.querySelector('input[type="search"]')?.focus();
  // The panel has been held at its edge since the click. Letting go of it and
  // starting the animation in the same frame means the first thing drawn is
  // the first frame of the way in. A <details> doesn't render what is inside
  // it until it opens, so the animation can't simply be declared on the panel:
  // one that starts before its element is rendered never reaches the screen.
  requestAnimationFrame(() => {
    const panel = wrap.querySelector(".drawer");
    const done = () => wrap.removeAttribute("data-opening");
    wrap.removeAttribute("data-arriving");
    if (!wrap.open || !panel) return done();
    wrap.setAttribute("data-opening", "");
    const running = panel.getAnimations().filter((a) => a.playState === "running");
    running.length ? Promise.allSettled(running.map((a) => a.finished)).then(done) : done();
  });
}, true);

// Picking rows is a class on the form, not a round trip: the checkboxes are
// already in the page. The link still carries ?select, so a reload remembers.

document.addEventListener("click", (e) => {
  const toggle = e.target.closest("[data-select-toggle]");
  if (!toggle || e.metaKey || e.ctrlKey || e.shiftKey) return;
  const form = document.querySelector(".bulk-form");
  if (!form) return;
  e.preventDefault();
  const on = form.toggleAttribute("data-select");
  document.querySelectorAll("[data-select-toggle]").forEach((t) => {
    t.setAttribute("aria-pressed", String(on));
    t.classList.toggle("is-on", on && t.classList.contains("rail-btn"));
  });
  if (!on) form.querySelectorAll('input[name="ids[]"]:checked').forEach((b) => { b.checked = false; });
  form.querySelector("bulk-bar")?.sync();
  history.replaceState(null, "", toggle.href);
});

// ── Token fields ──────────────────────────────────────────────────────────
//    A binder's vocabulary and its workflow are both lists of words, and
//    typing them as "a, b, c" hides that they are not the same kind of list:
//    a vocabulary is a set, a workflow runs start to finish. So tags come out
//    as a loose cluster and statuses as an ordered chain you can drag.
//
//    The input that was always there keeps the value and the name; everything
//    here is drawn on top of it. Without this file it is still a text box.

class TokenField extends HTMLElement {
  connectedCallback() {
    this.input = this.querySelector("input");
    if (!this.input || this.box) return;
    this.ordered = this.hasAttribute("data-ordered");
    this.input.hidden = true;
    const id = this.input.id;
    this.input.removeAttribute("id");

    this.box = document.createElement("div");
    this.box.className = "tokens";
    this.add = document.createElement("input");
    this.add.className = "token-add";
    this.add.type = "text";
    this.add.autocomplete = "off";
    if (id) this.add.id = id;
    this.add.placeholder = this.dataset.placeholder || "Add…";
    this.append(this.box);
    this.box.append(this.add);

    this.add.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === ",") { e.preventDefault(); this.commit(); }
      else if (e.key === "Backspace" && !this.add.value) this.drop(this.values().length - 1);
    });
    this.add.addEventListener("blur", () => this.commit());
    this.box.addEventListener("click", (e) => {
      const x = e.target.closest("[data-drop]");
      if (x) { e.preventDefault(); this.drop(Number(x.dataset.drop)); }
      else if (e.target === this.box) this.add.focus();
    });
    if (this.ordered) this.draggable_();
    this.render();
  }

  // Lower case, spaces to underscores: the same shape the server stores, so
  // what you typed is what the records will be checked against.
  clean(s) { return s.trim().toLowerCase().replace(/[\s-]+/g, "_").replace(/[^a-z0-9_]/g, ""); }
  values() { return this.input.value.split(",").map((s) => s.trim()).filter(Boolean); }

  write(list) {
    this.input.value = list.join(", ");
    this.input.dispatchEvent(new Event("change", { bubbles: true }));
    this.render();
  }

  commit() {
    const words = this.add.value.split(",").map((s) => this.clean(s)).filter(Boolean);
    if (!words.length) { this.add.value = ""; return; }
    const list = this.values();
    words.forEach((w) => { if (!list.includes(w)) list.push(w); });
    this.add.value = "";
    this.write(list);
  }

  drop(i) {
    const list = this.values();
    if (i < 0 || i >= list.length) return;
    list.splice(i, 1);
    this.write(list);
    this.add.focus();
  }

  render() {
    const list = this.values();
    this.box.querySelectorAll(".token").forEach((t) => t.remove());
    list.forEach((v, i) => {
      const chip = document.createElement("span");
      chip.className = "token";
      chip.dataset.tag = v;
      if (this.ordered) chip.draggable = true;
      chip.innerHTML = `<span class="token-word"></span>` +
        `<button type="button" class="token-x" data-drop="${i}" tabindex="-1">` +
        `<svg viewBox="0 0 16 16" width="10" height="10" aria-hidden="true"><path d="m4.5 4.5 7 7m0-7-7 7" ` +
        `fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>` +
        `<span class="visually-hidden">Remove ${v}</span></button>`;
      chip.querySelector(".token-word").textContent = v.replace(/_/g, " ");
      this.box.insertBefore(chip, this.add);
    });
    this.toggleAttribute("data-empty", !list.length);
  }

  // Dragging a stage past its neighbours is how a workflow gets reordered —
  // the order is the whole point of the list, so it has to be editable.
  draggable_() {
    let from = null;
    const chips = () => [...this.box.querySelectorAll(".token")];
    this.box.addEventListener("dragstart", (e) => {
      const chip = e.target.closest(".token");
      if (!chip) return;
      from = chips().indexOf(chip);
      chip.classList.add("dragging");
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", chip.dataset.tag);
    });
    this.box.addEventListener("dragover", (e) => {
      if (from === null) return;
      e.preventDefault();
      const over = e.target.closest(".token");
      chips().forEach((c, i) => c.classList.toggle("drop-here", c === over && i !== from));
    });
    this.box.addEventListener("drop", (e) => {
      if (from === null) return;
      e.preventDefault();
      const to = chips().indexOf(e.target.closest(".token"));
      if (to >= 0 && to !== from) {
        const list = this.values();
        list.splice(to, 0, list.splice(from, 1)[0]);
        this.write(list);
      }
      from = null;
    });
    this.box.addEventListener("dragend", () => {
      from = null;
      chips().forEach((c) => c.classList.remove("dragging", "drop-here"));
    });
  }
}
customElements.define("token-field", TokenField);

// ── Drop zones for file inputs ────────────────────────────────────────────

class DropZone extends HTMLElement {
  connectedCallback() {
    // The zone usually wraps its own file input. `data-input` lets it be the
    // description instead, with the input kept out of the way elsewhere.
    const input = this.dataset.input
      ? document.getElementById(this.dataset.input)
      : this.querySelector('input[type="file"]');
    if (!input) return;
    const label = this.querySelector("label");
    const original = label?.firstChild?.textContent;
    const show = () => {
      if (!label || original == null) return;
      label.firstChild.textContent = input.files.length ? `${[...input.files].map((f) => f.name).join(", ")} ` : original;
    };
    input.addEventListener("change", show);
    // Only files are the zone's business: when the zone is a description, text
    // dragged about inside it has to keep working.
    const files = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
    ["dragenter", "dragover"].forEach((t) => this.addEventListener(t, (e) => {
      if (!files(e)) return;
      e.preventDefault();
      this.setAttribute("data-over", "");
    }));
    ["dragleave", "drop"].forEach((t) => this.addEventListener(t, () => this.removeAttribute("data-over")));
    this.addEventListener("drop", (e) => {
      if (!e.dataTransfer.files.length) return;
      e.preventDefault();
      input.files = e.dataTransfer.files;
      show();
      input.form.requestSubmit();
    });
  }
}
customElements.define("drop-zone", DropZone);

// ── Small behaviours ──────────────────────────────────────────────────────

document.addEventListener("change", (e) => {
  if (e.target.matches("[data-autosubmit]")) e.target.form.requestSubmit();
});

// Reaching for the plus on a checklist means you are about to type a step, so
// the caret is already there. `toggle` doesn't bubble — hence the capture.
document.addEventListener("toggle", (e) => {
  if (e.target.matches(".step-add[open]")) e.target.querySelector('input[name="title"]')?.focus();
}, true);

// A section that is only on the page because somebody asked for it — the tick
// or the stack in a record's rail — gets the caret too. The rail is a link to a
// hash on the page it is already on, so nothing loads and `autofocus` never
// fires; this is the same promise kept for the click as well as the load.
const focusAsked = () => {
  if (!/^#[\w-]+$/.test(location.hash)) return;
  document.querySelector(`${location.hash}.when-asked [name="title"]`)?.focus();
};
addEventListener("hashchange", focusAsked);
focusAsked();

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
      meterFor(li);
    });
  }
});

// The bar over a checklist is the list said as one number, so it moves when the
// list does rather than waiting for the next page load. Floor, like the server,
// so a refresh doesn't shift it.
function meterFor(li) {
  const list = li.closest(".checklist");
  const meter = list?.parentElement.querySelector("progress-meter");
  if (!meter) return;
  const items = list.querySelectorAll("li");
  if (!items.length) return;
  const done = list.querySelectorAll("li.done").length;
  const percent = Math.floor((100 * done) / items.length);
  meter.style.setProperty("--p", `${percent}%`);
  meter.setAttribute("aria-label", `${percent}% complete`);
}

// ── Tag templates ─────────────────────────────────────────────────────────
//    Picking a tag on a new record fills the description from that tag's
//    Markdown template, as long as nothing has been typed over it. The server
//    applies the same template on create, so this only brings it forward.

document.addEventListener("change", async (e) => {
  const form = e.target.closest("form[data-templates]");
  if (!form || !e.target.closest('[data-type="tags"]')) return;
  // The description is a <live-text> writing into a hidden input, or a plain
  // textarea where the form isn't the record-shaped one.
  const live = form.querySelector("live-text[data-for]");
  const area = live ? document.getElementById(live.dataset.for) : form.querySelector("md-editor textarea");
  const untouched = () => !area.value.trim() || area.value === form.dataset.filled;
  if (!area || !untouched()) return;
  const field = e.target.closest('[data-type="tags"]');
  const checked = [...field.querySelectorAll("input[type=checkbox]:checked")].map((i) => i.value);
  const tags = checked.length ? checked : (field.querySelector("input:not([type=hidden])")?.value || "").split(",");
  const list = tags.map((t) => t.trim()).filter(Boolean);
  const res = await request(`${form.dataset.templates}?tag=${encodeURIComponent(list.join(","))}`);
  const body = res.ok ? await res.text() : "";
  if (!untouched()) return;   // typed while we asked
  if (live) await live.setMarkdown(body); else area.value = body;
  form.dataset.filled = body;
});
