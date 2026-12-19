// Sources console: edit the list of pages to scrape and trigger a recrawl.
(() => {
  "use strict";

  const data = JSON.parse(document.getElementById("console-data").textContent);
  const $ = (id) => document.getElementById(id);
  const rowsEl = $("source-rows");
  const saveBtn = $("save-btn");
  const discardBtn = $("discard-btn");
  const crawlBtn = $("crawl-btn");
  const messageEl = $("console-message");

  const FIELDS = ["name", "url", "path", "content_selector", "exclude_selectors"];
  let saved = normalize(data.sources);
  let rows = clone(saved);
  let polling = null;

  // ------------------------------------------------------------------ helpers

  function clone(v) { return JSON.parse(JSON.stringify(v)); }

  function normalize(list) {
    return list.map((s) => ({
      name: s.name || "",
      kind: s.path ? "path" : "url",
      location: s.path || s.url || "",
      content_selector: s.content_selector || "",
      exclude_selectors: Array.isArray(s.exclude_selectors) ? s.exclude_selectors.join(", ") : (s.exclude_selectors || ""),
    }));
  }

  function toPayload(list) {
    return list
      .filter((r) => r.location.trim())
      .map((r) => ({
        name: r.name.trim() || null,
        url: r.kind === "url" ? r.location.trim() : null,
        path: r.kind === "path" ? r.location.trim() : null,
        content_selector: r.content_selector.trim() || null,
        exclude_selectors: r.exclude_selectors.split(",").map((s) => s.trim()).filter(Boolean),
      }));
  }

  const isDirty = () => JSON.stringify(toPayload(rows)) !== JSON.stringify(toPayload(saved));

  function guessKind(location) { return /^https?:\/\//i.test(location.trim()) ? "url" : "path"; }

  function blankRow(location = "") {
    return { name: "", kind: guessKind(location || "https://"), location, content_selector: "", exclude_selectors: "" };
  }

  function say(text, kind = "") {
    messageEl.textContent = text;
    messageEl.className = "console-message" + (kind ? " " + kind : "");
  }

  async function api(method, url, body) {
    const opts = { method, credentials: "same-origin", headers: { "X-Requested-With": "console" } };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const resp = await fetch(url, opts);
    let payload = null;
    try { payload = await resp.json(); } catch (_) { /* empty body */ }
    if (!resp.ok) {
      let detail = payload && payload.detail;
      if (Array.isArray(detail)) detail = detail.map((d) => d.msg).join("; ");
      if (resp.status === 401) detail = "Your sign-in expired. Reload the page and sign in again.";
      const err = new Error(detail || `Request failed (${resp.status})`);
      err.status = resp.status;
      throw err;
    }
    return payload;
  }

  // ---------------------------------------------------------------- rendering

  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "text") node.textContent = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v);
    }
    children.forEach((c) => node.append(c));
    return node;
  }

  function field(label, input, cls = "") {
    return el("label", { class: "field " + cls }, [el("span", { text: label }), input]);
  }

  function render() {
    rowsEl.replaceChildren();
    rows.forEach((row, i) => {
      const update = (key) => (e) => { row[key] = e.target.value; refreshButtons(); };

      const kind = el("select", { "aria-label": "Source type", onchange: (e) => {
        row.kind = e.target.value; render(); refreshButtons();
      } }, [
        el("option", { value: "url", text: "URL" }),
        el("option", { value: "path", text: "Local file" }),
      ]);
      kind.value = row.kind;

      const location = el("input", {
        type: row.kind === "url" ? "url" : "text",
        placeholder: row.kind === "url" ? "https://example.com/page" : `${data.localDir}/page.html`,
        oninput: update("location"),
        required: "",
      });
      if (row.kind === "path") location.setAttribute("list", "local-files");
      location.value = row.location;

      const mk = (key, placeholder) => {
        const input = el("input", { type: "text", placeholder, oninput: update(key) });
        input.value = row[key];
        return input;
      };

      const move = (delta) => () => {
        const j = i + delta;
        if (j < 0 || j >= rows.length) return;
        [rows[i], rows[j]] = [rows[j], rows[i]];
        render(); refreshButtons();
      };

      rowsEl.append(el("div", { class: "source-row" }, [
        el("span", { class: "row-num", text: String(i + 1) }),
        field("Type", kind, "f-kind"),
        field(row.kind === "url" ? "URL" : "File path", location, "f-location"),
        field("Name", mk("name", "Optional label"), "f-name"),
        field("Content selector", mk("content_selector", "e.g. main, #content"), "f-sel"),
        field("Exclude selectors", mk("exclude_selectors", "e.g. .ads, .comments"), "f-excl"),
        el("div", { class: "row-tools" }, [
          el("button", { type: "button", class: "icon-btn", title: "Move up", "aria-label": "Move up", text: "↑", onclick: move(-1) }),
          el("button", { type: "button", class: "icon-btn", title: "Move down", "aria-label": "Move down", text: "↓", onclick: move(1) }),
          el("button", { type: "button", class: "icon-btn danger", title: "Remove", "aria-label": "Remove page", text: "✕",
            onclick: () => { rows.splice(i, 1); render(); refreshButtons(); } }),
        ]),
      ]));
    });
    $("empty-rows").hidden = rows.length > 0;
  }

  function refreshButtons() {
    const dirty = isDirty();
    saveBtn.disabled = !dirty;
    discardBtn.disabled = !dirty;
    crawlBtn.textContent = dirty ? "Save & recrawl" : "Recrawl now";
    if (polling) crawlBtn.disabled = true;
  }

  function renderPages(pages) {
    const tbody = document.querySelector("#pages-table tbody");
    tbody.replaceChildren(...pages.map((p) => el("tr", {}, [
      el("td", {}, [el("a", { href: `/pages/${p.id}`, text: p.title }), el("div", { class: "muted small", text: p.url })]),
      el("td", { text: p.source_name }),
      el("td", { text: String(p.section_count) }),
      el("td", { class: "small", text: p.last_scraped_at }),
    ])));
    $("pages-table").hidden = pages.length === 0;
    $("pages-empty").hidden = pages.length > 0;
  }

  function renderRun(run) {
    const box = $("crawl-status");
    if (!run) { box.hidden = true; return; }
    box.hidden = false;
    const running = run.status === "running";
    const when = (run.finished_at || run.started_at || "").replace("T", " ").replace("+00:00", " UTC");
    $("crawl-title").textContent = running
      ? `Crawling… ${run.processed} of ${run.total || "?"} pages`
      : `Last crawl ${run.status === "finished" ? "finished" : "failed"} · ${when}`;
    $("crawl-counts").textContent =
      `${run.created} new · ${run.updated} updated · ${run.unchanged} unchanged · ${run.failed} failed` +
      (run.removed ? ` · ${run.removed} removed` : "");
    const progress = $("crawl-progress");
    progress.hidden = !running;
    progress.max = Math.max(run.total, 1);
    progress.value = run.processed;
    const errorsBox = $("crawl-errors-box");
    errorsBox.hidden = run.errors.length === 0;
    $("crawl-errors-summary").textContent = `${run.errors.length} error(s)`;
    $("crawl-errors").replaceChildren(...run.errors.map((e) => el("li", { text: e })));
    box.className = "crawl-status " + (running ? "is-running" : run.failed || run.status === "failed" ? "has-errors" : "is-ok");
  }

  // ------------------------------------------------------------------ actions

  async function save() {
    const payload = toPayload(rows);
    saveBtn.disabled = true;
    try {
      const result = await api("PUT", "/api/admin/sources", { sources: payload });
      saved = normalize(result.sources);
      rows = clone(saved);
      render();
      say(`Saved ${result.saved} source(s).`, "ok");
      return true;
    } catch (err) {
      say(err.message, "error");
      return false;
    } finally {
      refreshButtons();
    }
  }

  async function poll(runId) {
    try {
      const status = await api("GET", `/api/admin/crawl?run_id=${runId}`);
      renderRun(status.run);
      if (status.run && status.run.status === "running") {
        polling = setTimeout(() => poll(runId), 1000);
        return;
      }
      polling = null;
      renderPages(await api("GET", "/api/pages"));
      const r = status.run;
      say(r.failed ? `Crawl done with ${r.failed} failure(s).` : "Crawl done. Stored content is up to date.", r.failed ? "error" : "ok");
    } catch (err) {
      polling = null;
      say(err.message, "error");
    }
    crawlBtn.disabled = false;
    refreshButtons();
  }

  async function crawl() {
    if (isDirty() && !(await save())) return;
    crawlBtn.disabled = true;
    say("Starting crawl…");
    try {
      const run = await api("POST", "/api/admin/crawl");
      renderRun(run);
      polling = true;
      poll(run.id);
    } catch (err) {
      if (err.status === 409) {
        say("A crawl is already running; showing its progress.");
        const status = await api("GET", "/api/admin/crawl");
        polling = true;
        poll(status.run.id);
      } else {
        say(err.message, "error");
        crawlBtn.disabled = false;
      }
    }
  }

  function addLines(text) {
    const lines = text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
    const existing = new Set(rows.map((r) => r.location.trim()));
    let added = 0;
    for (const line of lines) {
      if (existing.has(line)) continue;
      rows.push(blankRow(line));
      existing.add(line);
      added++;
    }
    render(); refreshButtons();
    say(added ? `Added ${added} row(s). Press Save to keep them.` : "Nothing new to add.");
  }

  // ------------------------------------------------------------------- wiring

  saveBtn.addEventListener("click", save);
  discardBtn.addEventListener("click", () => { rows = clone(saved); render(); refreshButtons(); say("Changes discarded."); });
  crawlBtn.addEventListener("click", crawl);
  $("add-btn").addEventListener("click", () => {
    rows.push(blankRow());
    render(); refreshButtons();
    rowsEl.querySelector(".source-row:last-child .f-location input").focus();
  });
  $("bulk-btn").addEventListener("click", () => {
    const input = $("bulk-input");
    addLines(input.value);
    input.value = "";
  });
  window.addEventListener("beforeunload", (e) => { if (isDirty()) { e.preventDefault(); e.returnValue = ""; } });

  render();
  refreshButtons();
  renderRun(data.run);
  if (data.run && data.run.status === "running") { polling = true; poll(data.run.id); }
})();
