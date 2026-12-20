(() => {
  "use strict";

  const META_FIELDS = [
    { key: "Department Name", full: false },
    { key: "Sub Department Name", full: false },
    { key: "Folder Name", full: false },
    { key: "FILE NAME", full: false },
    { key: "File No", full: false },
    { key: "Year", full: false },
    { key: "Page No", full: false },
    { key: "RECORD NO", full: false },
    { key: "Category Name", full: true },
    { key: "Keyword", full: true },
    { key: "additional key words", full: true },
  ];

  const INBOX_MAX = 15;
  const SESSION_MS = 8 * 60 * 60 * 1000;
  const POLL_MS = 5000;
  const UPLOAD_GAP_MS = 1000;
  const STORAGE_KEY = "metafile.session.v1";

  const state = {
    apiKey: "",
    expiresAt: 0,
    page: "upload",
    filesFilter: "all",
    jobs: [],
    counts: { all: 0, processing: 0, completed: 0, failed: 0, inbox: 0, inbox_max: INBOX_MAX },
    healthOk: false,
    pollTimer: null,
    sessionTimer: null,
    activeJobId: null,
    lastUploadAt: 0,
  };

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

  function toast(message, type = "ok") {
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = message;
    $("#toasts").appendChild(el);
    setTimeout(() => el.remove(), 3200);
  }

  function loadSession() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return null;
      return JSON.parse(raw);
    } catch {
      return null;
    }
  }

  function saveSession(apiKey, expiresAt) {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ apiKey, expiresAt }));
  }

  function clearSession() {
    localStorage.removeItem(STORAGE_KEY);
    state.apiKey = "";
    state.expiresAt = 0;
  }

  function headers(json = false) {
    const h = {};
    if (state.apiKey) h["X-API-Key"] = state.apiKey;
    if (json) h["Content-Type"] = "application/json";
    return h;
  }

  async function api(path, options = {}) {
    const res = await fetch(path, {
      ...options,
      headers: { ...headers(options.json), ...(options.headers || {}) },
    });
    let data = null;
    const text = await res.text();
    try { data = text ? JSON.parse(text) : null; } catch { data = { detail: text }; }
    if (!res.ok) {
      const msg = (data && (data.detail || data.message)) || `HTTP ${res.status}`;
      const err = new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
      err.status = res.status;
      throw err;
    }
    return data;
  }

  function formatRemain(ms) {
    const total = Math.max(0, Math.floor(ms / 1000));
    const h = String(Math.floor(total / 3600)).padStart(2, "0");
    const m = String(Math.floor((total % 3600) / 60)).padStart(2, "0");
    const s = String(total % 60).padStart(2, "0");
    return `${h}:${m}:${s}`;
  }

  function setAuthUI(unlocked) {
    $("#authLocked").classList.toggle("hidden", unlocked);
    $("#authUnlocked").classList.toggle("hidden", !unlocked);
    $$("#mainNav .nav-item, #chooseFilesBtn, #downloadAllExcelBtn").forEach((el) => {
      if (el.id === "chooseFilesBtn" || el.id === "downloadAllExcelBtn") return;
    });
  }

  function tickSession() {
    const remain = state.expiresAt - Date.now();
    if (remain <= 0) {
      logout(true);
      return;
    }
    $("#sessionTimer").textContent = formatRemain(remain);
  }

  async function unlock(apiKey, { silent = false } = {}) {
    const key = (apiKey || "").trim();
    // Allow empty key when server has API_KEY unset
    state.apiKey = key;
    try {
      await api("/api/auth/verify");
      state.expiresAt = Date.now() + SESSION_MS;
      saveSession(state.apiKey, state.expiresAt);
      setAuthUI(true);
      tickSession();
      if (state.sessionTimer) clearInterval(state.sessionTimer);
      state.sessionTimer = setInterval(tickSession, 1000);
      await refreshAll();
      if (!silent) toast("Unlocked", "ok");
    } catch (err) {
      clearSession();
      setAuthUI(false);
      if (!silent) toast(err.message || "Unlock failed", "error");
      throw err;
    }
  }

  function logout(expired = false) {
    clearSession();
    setAuthUI(false);
    stopPolling();
    if (state.sessionTimer) clearInterval(state.sessionTimer);
    state.jobs = [];
    renderCounts();
    renderFiles();
    renderExcel();
    toast(expired ? "Session expired" : "Logged out", expired ? "error" : "ok");
  }

  function showPage(page) {
    state.page = page;
    const isFiles = ["all", "processing", "completed", "failed"].includes(page);
    $$(".page").forEach((p) => p.classList.remove("active"));
    if (page === "upload") $("#page-upload").classList.add("active");
    else if (page === "excel") $("#page-excel").classList.add("active");
    else $("#page-files").classList.add("active");

    $$(".nav-item").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.page === page);
    });

    if (isFiles) {
      state.filesFilter = page;
      const titles = {
        all: ["All files", "Every uploaded PDF job."],
        processing: ["Processing", "Queued and in-progress jobs."],
        completed: ["Completed", "Ready for review and Excel export."],
        failed: ["Failed", "Jobs that need retry or cleanup."],
      };
      $("#filesTitle").textContent = titles[page][0];
      $("#filesSubtitle").textContent = titles[page][1];
      renderFiles();
    }
    if (page === "excel") renderExcel();
  }

  function renderCounts() {
    const c = state.counts;
    $("#countAll").textContent = c.all || 0;
    $("#countProcessing").textContent = c.processing || 0;
    $("#countCompleted").textContent = c.completed || 0;
    $("#countFailed").textContent = c.failed || 0;
    $("#countExcel").textContent = c.completed || 0;
    const inbox = c.inbox || 0;
    const max = c.inbox_max || INBOX_MAX;
    $("#inboxLabel").textContent = `${inbox} / ${max}`;
    $("#inboxBar").style.width = `${Math.min(100, (inbox / max) * 100)}%`;
  }

  function filteredJobs() {
    const f = state.filesFilter;
    return state.jobs.filter((j) => {
      if (f === "all") return true;
      if (f === "processing") return j.status === "queued" || j.status === "processing";
      return j.status === f;
    });
  }

  function renderFiles() {
    const grid = $("#fileGrid");
    const empty = $("#filesEmpty");
    const jobs = filteredJobs();
    grid.innerHTML = "";
    empty.classList.toggle("hidden", jobs.length > 0);
    jobs.forEach((job) => {
      const card = document.createElement("article");
      card.className = "file-card";
      card.dataset.jobId = job.job_id;
      const pct = job.progress ?? 0;
      const stage = job.stage || job.status || "—";
      const retryBtn =
        job.status === "failed"
          ? `<button type="button" class="btn btn-accent" data-act="retry">Retry</button>`
          : "";
      card.innerHTML = `
        <h4>${escapeHtml(job.filename || "document.pdf")}</h4>
        <div class="file-meta">
          <span class="status-pill ${escapeHtml(job.status || "")}">
            <i class="sdot"></i>${escapeHtml(job.status || "unknown")}
          </span>
          <span>${pct}%</span>
          <span>${escapeHtml(stage)}</span>
          <span>${escapeHtml(job.folder_name || "—")}</span>
        </div>
        ${job.status === "failed" && job.error ? `<div class="card-error">${escapeHtml(job.error)}</div>` : ""}
        <div class="card-actions">
          ${retryBtn}
          <button type="button" class="btn btn-danger" data-act="delete">Delete</button>
        </div>
      `;
      card.addEventListener("click", (ev) => {
        const act = ev.target.closest("[data-act]")?.dataset.act;
        if (act === "retry") {
          ev.stopPropagation();
          retryJob(job.job_id);
          return;
        }
        if (act === "delete") {
          ev.stopPropagation();
          deleteJob(job.job_id);
          return;
        }
        if (job.status === "completed") openModal(job.job_id);
      });
      grid.appendChild(card);
    });
  }

  function emptyMeta() {
    const o = {};
    META_FIELDS.forEach((f) => { o[f.key] = null; });
    return o;
  }

  function renderExcel() {
    const head = $("#excelHead");
    const body = $("#excelBody");
    const empty = $("#excelEmpty");
    const completed = state.jobs
      .filter((j) => j.status === "completed")
      .sort((a, b) => String(a.created_at).localeCompare(String(b.created_at)));

    head.innerHTML =
      `<th>#</th>` +
      META_FIELDS.map((f) => `<th>${escapeHtml(f.key)}</th>`).join("") +
      `<th class="col-actions">Actions</th>`;
    body.innerHTML = "";
    empty.classList.toggle("hidden", completed.length > 0);

    completed.forEach((job, idx) => {
      const meta = { ...emptyMeta(), ...(job.metadata || {}) };
      const tr = document.createElement("tr");
      tr.dataset.jobId = job.job_id;
      tr.innerHTML =
        `<td>${idx + 1}</td>` +
        META_FIELDS.map((f) => `<td title="${escapeAttr(meta[f.key] ?? "")}">${escapeHtml(meta[f.key] ?? "")}</td>`).join("") +
        `<td class="col-actions"><button type="button" class="btn btn-danger btn-sm" data-act="delete">Delete</button></td>`;
      tr.addEventListener("click", (ev) => {
        if (ev.target.closest("[data-act=delete]")) {
          ev.stopPropagation();
          deleteJob(job.job_id);
          return;
        }
        openModal(job.job_id);
      });
      body.appendChild(tr);
    });
  }

  function openModal(jobId) {
    const job = state.jobs.find((j) => j.job_id === jobId);
    if (!job || job.status !== "completed") return;
    state.activeJobId = jobId;
    const meta = { ...emptyMeta(), ...(job.metadata || {}) };
    $("#modalTitle").textContent = job.filename || "Edit metadata";
    const form = $("#metaForm");
    form.innerHTML = "";
    META_FIELDS.forEach((f) => {
      const wrap = document.createElement("div");
      wrap.className = `field${f.full ? " full" : ""}`;
      wrap.innerHTML = `
        <label for="mf-${cssId(f.key)}">${escapeHtml(f.key)}</label>
        <input id="mf-${cssId(f.key)}" name="${escapeAttr(f.key)}" value="${escapeAttr(meta[f.key] ?? "")}" />
      `;
      form.appendChild(wrap);
    });
    $("#modalBackdrop").classList.remove("hidden");
  }

  function closeModal() {
    state.activeJobId = null;
    $("#modalBackdrop").classList.add("hidden");
  }

  function readFormMeta() {
    const data = emptyMeta();
    const fd = new FormData($("#metaForm"));
    META_FIELDS.forEach((f) => {
      const v = fd.get(f.key);
      data[f.key] = v === null || String(v).trim() === "" ? null : String(v).trim();
    });
    if (data["Page No"] != null) {
      const n = parseInt(data["Page No"], 10);
      data["Page No"] = Number.isFinite(n) ? n : null;
    }
    return data;
  }

  async function saveModal() {
    if (!state.activeJobId) return;
    const metadata = readFormMeta();
    try {
      await api(`/api/metadata/${state.activeJobId}`, {
        method: "PUT",
        json: true,
        body: JSON.stringify({ metadata }),
      });
      toast("Metadata saved", "ok");
      closeModal();
      await refreshJobs();
    } catch (err) {
      toast(err.message || "Save failed", "error");
    }
  }

  async function deleteJob(jobId, { confirm: ask = true } = {}) {
    if (ask && !window.confirm("Delete this job and its files?")) return false;
    try {
      await api(`/api/jobs/${jobId}`, { method: "DELETE" });
      if (ask) toast("Deleted", "ok");
      if (state.activeJobId === jobId) closeModal();
      if (ask) await refreshJobs();
      return true;
    } catch (err) {
      toast(err.message || "Delete failed", "error");
      return false;
    }
  }

  async function deleteJobsBulk(jobs, label) {
    if (!jobs.length) {
      toast("Nothing to delete", "error");
      return;
    }
    const msg = `Delete ${jobs.length} job(s)${label ? ` (${label})` : ""} and their files?`;
    if (!window.confirm(msg)) return;
    let ok = 0;
    for (const job of jobs) {
      const done = await deleteJob(job.job_id, { confirm: false });
      if (done) ok += 1;
    }
    toast(`Deleted ${ok}/${jobs.length}`, ok === jobs.length ? "ok" : "error");
    await refreshJobs();
  }

  async function retryJob(jobId) {
    try {
      await api(`/api/retry/${jobId}`, { method: "POST" });
      toast("Re-queued", "ok");
      await refreshJobs();
      ensurePolling();
    } catch (err) {
      toast(err.message || "Retry failed", "error");
    }
  }

  function metaToSheetRows(jobs) {
    const rows = jobs.map((job, idx) => {
      const meta = { ...emptyMeta(), ...(job.metadata || {}) };
      const row = { "#": idx + 1 };
      META_FIELDS.forEach((f) => { row[f.key] = meta[f.key] ?? ""; });
      return row;
    });
    return rows;
  }

  function downloadExcel(jobs, filename) {
    if (typeof XLSX === "undefined") {
      toast("Excel library not loaded", "error");
      return;
    }
    const rows = metaToSheetRows(jobs);
    if (!rows.length) {
      toast("No completed rows", "error");
      return;
    }
    const sheet = XLSX.utils.json_to_sheet(rows);
    const book = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(book, sheet, "Metadata");
    XLSX.writeFile(book, filename);
  }

  async function checkHealth() {
    try {
      const data = await fetch("/api/health").then((r) => r.json());
      state.healthOk = data.status === "ok";
      const pill = $("#healthPill");
      pill.classList.toggle("ok", state.healthOk);
      pill.classList.toggle("bad", !state.healthOk);
      $("#healthText").textContent = state.healthOk
        ? (data.claude_configured ? "API healthy" : "API up · Claude key missing")
        : "API down";
    } catch {
      state.healthOk = false;
      $("#healthPill").classList.add("bad");
      $("#healthPill").classList.remove("ok");
      $("#healthText").textContent = "API unreachable";
    }
  }

  async function refreshJobs() {
    if (!state.expiresAt || Date.now() > state.expiresAt) return;
    try {
      const data = await api("/api/jobs?status=all");
      state.jobs = data.jobs || [];
      state.counts = data.counts || state.counts;
      renderCounts();
      if (["all", "processing", "completed", "failed"].includes(state.page)) renderFiles();
      if (state.page === "excel") renderExcel();
      ensurePolling();
    } catch (err) {
      if (err.status === 401) logout(true);
    }
  }

  async function refreshAll() {
    await checkHealth();
    await refreshJobs();
  }

  function needsPolling() {
    return state.jobs.some((j) => j.status === "queued" || j.status === "processing");
  }

  function ensurePolling() {
    if (needsPolling()) {
      if (!state.pollTimer) {
        state.pollTimer = setInterval(refreshJobs, POLL_MS);
      }
    } else {
      stopPolling();
    }
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  async function uploadFiles(fileList) {
    const files = [...fileList].filter((f) => f.type === "application/pdf" || f.name.toLowerCase().endsWith(".pdf"));
    if (!files.length) {
      toast("PDF files only", "error");
      return;
    }
    if (!state.expiresAt || Date.now() > state.expiresAt) {
      toast("Unlock with API key first", "error");
      return;
    }

    let inbox = state.counts.inbox || 0;
    const folder = ($("#folderName").value || "").trim() || null;

    for (const file of files) {
      if (inbox >= INBOX_MAX) {
        toast("Inbox full (max 15)", "error");
        break;
      }
      const wait = UPLOAD_GAP_MS - (Date.now() - state.lastUploadAt);
      if (wait > 0) await sleep(wait);

      const fd = new FormData();
      fd.append("file", file);
      if (folder) fd.append("folder_name", folder);

      try {
        await fetch("/api/metadata", {
          method: "POST",
          headers: headers(),
          body: fd,
        }).then(async (res) => {
          const data = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(data.detail || `Upload failed (${res.status})`);
          return data;
        });
        state.lastUploadAt = Date.now();
        inbox += 1;
        toast(`Queued ${file.name}`, "ok");
      } catch (err) {
        toast(err.message || `Failed: ${file.name}`, "error");
      }
    }
    await refreshJobs();
    ensurePolling();
  }

  function sleep(ms) {
    return new Promise((r) => setTimeout(r, ms));
  }

  function escapeHtml(v) {
    return String(v ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }
  function escapeAttr(v) {
    return escapeHtml(v).replace(/'/g, "&#39;");
  }
  function cssId(key) {
    return key.replace(/[^a-z0-9]+/gi, "-");
  }

  function bind() {
    $("#unlockBtn").addEventListener("click", () => unlock($("#apiKeyInput").value));
    $("#apiKeyInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") unlock($("#apiKeyInput").value);
    });
    $("#logoutBtn").addEventListener("click", () => logout(false));
    $("#refreshSessionBtn").addEventListener("click", async () => {
      try {
        await unlock(state.apiKey, { silent: true });
        toast("Session refreshed", "ok");
      } catch {
        /* toast already shown */
      }
    });

    $$(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => showPage(btn.dataset.page));
    });

    const dz = $("#dropzone");
    const input = $("#fileInput");
    $("#chooseFilesBtn").addEventListener("click", (e) => {
      e.stopPropagation();
      input.click();
    });
    dz.addEventListener("click", () => input.click());
    dz.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") input.click();
    });
    input.addEventListener("change", () => {
      uploadFiles(input.files);
      input.value = "";
    });
    ["dragenter", "dragover"].forEach((ev) => {
      dz.addEventListener(ev, (e) => {
        e.preventDefault();
        dz.classList.add("dragover");
      });
    });
    ["dragleave", "drop"].forEach((ev) => {
      dz.addEventListener(ev, (e) => {
        e.preventDefault();
        dz.classList.remove("dragover");
      });
    });
    dz.addEventListener("drop", (e) => uploadFiles(e.dataTransfer.files));

    $("#downloadAllExcelBtn").addEventListener("click", () => {
      const completed = state.jobs
        .filter((j) => j.status === "completed")
        .sort((a, b) => String(a.created_at).localeCompare(String(b.created_at)));
      downloadExcel(completed, "metafile-metadata.xlsx");
    });

    $("#deleteAllFilesBtn").addEventListener("click", () => {
      deleteJobsBulk(filteredJobs(), state.filesFilter === "all" ? "all files" : state.filesFilter);
    });
    $("#deleteAllExcelBtn").addEventListener("click", () => {
      const completed = state.jobs.filter((j) => j.status === "completed");
      deleteJobsBulk(completed, "completed");
    });

    $("#modalCloseBtn").addEventListener("click", closeModal);
    $("#modalBackdrop").addEventListener("click", (e) => {
      if (e.target === $("#modalBackdrop")) closeModal();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeModal();
    });
    $("#metaForm").addEventListener("submit", (e) => {
      e.preventDefault();
      saveModal();
    });
    $("#modalDeleteBtn").addEventListener("click", () => {
      if (state.activeJobId) deleteJob(state.activeJobId);
    });
    $("#modalExcelBtn").addEventListener("click", () => {
      const job = state.jobs.find((j) => j.job_id === state.activeJobId);
      if (!job) return;
      const name = (job.filename || "row").replace(/\.pdf$/i, "");
      downloadExcel([job], `${name}-metadata.xlsx`);
    });
  }

  async function boot() {
    bind();
    setAuthUI(false);
    showPage("upload");
    await checkHealth();

    const saved = loadSession();
    if (saved && saved.expiresAt > Date.now()) {
      try {
        await unlock(saved.apiKey || "", { silent: true });
      } catch {
        setAuthUI(false);
      }
    } else if (saved) {
      clearSession();
    }

    // If server has no API_KEY, allow silent unlock with empty key for local use
    if (!state.expiresAt) {
      try {
        const probe = await fetch("/api/auth/verify");
        if (probe.ok) {
          await unlock("", { silent: true });
        }
      } catch {
        /* stay locked */
      }
    }

    setInterval(checkHealth, 30000);
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
