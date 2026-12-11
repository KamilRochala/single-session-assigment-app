"use strict";

/* Aimomo Assignments — simple IP version.
   No login: the server tells us our role ("host" or "student") and our IP. */

const MAX_FILE = 50 * 1024 * 1024;
let state = null;          // {role, ip, tasks, submissions:[{ip, files}]}
let pendingUpload = null;  // {kind: 'tasks'|'submissions'}

function $(id) { return document.getElementById(id); }

function esc(s) {
  return String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function fmtSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function fmtDate(iso) {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? esc(iso)
    : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

function fileTag(name) {
  const parts = String(name).split(".");
  const ext = parts.length > 1 ? parts.pop().toUpperCase() : "";
  return esc(ext && ext.length <= 5 ? ext : "FILE");
}

function toast(msg, type = "") {
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  $("toasts").appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

function fileRow(f, href, { ip = null, showUploaderName = true } = {}) {
  const meta = `${fmtSize(f.size)} · ${fmtDate(f.modified)}` +
    (showUploaderName && f.uploader_name ? ` · Entered name: ${esc(f.uploader_name)}` : "") +
    (ip ? ` · IP: ${esc(ip)}` : "");
  return `<li>
    <span class="file-icon">${fileTag(f.name)}</span>
    <span class="file-info">
      <span class="file-name">${esc(f.name)}</span><br>
      <span class="file-meta">${meta}</span>
    </span>
    <a class="btn small" href="${href}">Download</a>
  </li>`;
}

function dropzoneHtml(kind, title, subtitle) {
  return `<div class="dropzone" data-kind="${kind}" tabindex="0" role="button" aria-label="${esc(title)}">
    <div class="dz-title">${esc(title)}</div>
    <div class="dz-sub">${esc(subtitle)}</div>
    <span class="btn small dz-btn">Choose files</span>
    <div class="progress" data-progress-for="${kind}"><div class="progress-bar"></div></div>
  </div>`;
}

/* ---------------- loading + rendering ---------------- */

async function loadState() {
  const res = await fetch("/api/state");
  if (!res.ok) throw new Error(`Server error (${res.status})`);
  state = await res.json();
  render();
}

function render() {
  const isHost = state.role === "host";

  $("who").innerHTML = isHost
    ? `You are the <strong>teacher (host)</strong> <span class="badge host">HOST</span>`
    : `Student · IP <strong>${esc(state.ip)}</strong>`;

  // --- Task shelf ---
  $("tasksTitle").textContent = isHost ? "Your tasks" : "Task";
  $("tasksHint").textContent = isHost
    ? "Drop files here — every student can download them."
    : "Files from your teacher.";
  $("taskUpload").innerHTML = isHost
    ? dropzoneHtml("tasks", "Drop task files here", "or click to choose · multiple files OK · no folders · max 50 MB each")
    : "";
  $("taskList").innerHTML = state.tasks.length
    ? `<ul class="file-list">${state.tasks.map((f) =>
        fileRow(f, `/api/tasks/${encodeURIComponent(f.name)}/download`)).join("")}</ul>`
    : `<p class="empty">${isHost ? "No task files yet — drop some above." : "Your teacher has not uploaded anything yet."}</p>`;

  // --- Handed-in shelf ---
  $("subsTitle").textContent = isHost ? "Handed-in assignments" : "Your assignment";
  $("subsHint").textContent = isHost
    ? "Grouped by student name. Click a file to download it."
    : "Files uploaded from your IP. Only you and the teacher can see these.";
  $("zipBtn").hidden = !isHost;
  $("subUpload").innerHTML = isHost
    ? ""
    : `<label class="upload-name">Your name and surname *
        <input type="text" id="uploaderName" placeholder="e.g. Anna Kowalska" maxlength="80" autocomplete="off">
      </label>` +
      dropzoneHtml("submissions", "Drop your assignment files here", "or click to choose · multiple files OK · no folders · max 50 MB each");

  if (!state.submissions.length) {
    $("subList").innerHTML = `<p class="empty">${isHost
      ? "Nothing handed in yet."
      : "Nothing yet — drop your files above."}</p>`;
  } else if (isHost) {
    // Host view: entered name is the big bold heading; the IP goes small
    // at the bottom of each file record instead.
    const byName = new Map();
    for (const g of state.submissions) {
      for (const f of g.files) {
        const key = `${f.uploader_name || g.ip}@@${g.ip}`;
        if (!byName.has(key)) byName.set(key, { name: f.uploader_name, ip: g.ip, files: [] });
        byName.get(key).files.push(f);
      }
    }
    const groups = [...byName.values()].sort((a, b) =>
      (a.name || a.ip).localeCompare(b.name || b.ip) || a.ip.localeCompare(b.ip));
    $("subList").innerHTML = groups.map((g) => `
      <div class="group-title">${esc(g.name || g.ip)}</div>
      <ul class="file-list">${g.files.map((f) =>
        fileRow(f, `/api/submissions/${encodeURIComponent(g.ip)}/${encodeURIComponent(f.name)}/download`,
          { ip: g.name ? g.ip : null, showUploaderName: false })).join("")}</ul>
    `).join("");
  } else {
    $("subList").innerHTML = state.submissions.map((g) => `
      <ul class="file-list">${g.files.map((f) =>
        fileRow(f, `/api/submissions/${encodeURIComponent(g.ip)}/${encodeURIComponent(f.name)}/download`)).join("")}</ul>
    `).join("");
  }
}

/* ---------------- upload + drag & drop ---------------- */

function requireUploaderName() {
  const input = $("uploaderName");
  const value = input ? input.value.trim() : "";
  if (value.length < 2) {
    toast("Enter your name and surname first.", "error");
    if (input) input.focus();
    return false;
  }
  return true;
}

function isFolderFile(file) {
  // Files picked/dropped from inside a folder carry a relative path.
  return !!((file && file.webkitRelativePath || "").includes("/"));
}

function dataTransferHasFolder(dt) {
  if (!dt) return false;
  if (dt.items) {
    for (const item of dt.items) {
      const entry = item.getAsEntry ? item.getAsEntry() : null;
      if (entry && entry.isDirectory) return true;
    }
  }
  return [...(dt.files || [])].some(isFolderFile);
}

function rejectFolderUpload() {
  toast("Folders can't be uploaded — drop individual files instead.", "error");
}

function uploadOne(kind, file, uploaderName) {
  return new Promise((resolve, reject) => {
    const fd = new FormData();
    fd.append("file", file, file.name);
    if (kind === "submissions") fd.append("uploader_name", uploaderName || "");
    const xhr = new XMLHttpRequest();
    const zone = document.querySelector(`[data-progress-for="${kind}"]`);
    const bar = zone ? zone.querySelector(".progress-bar") : null;
    if (zone) zone.style.display = "block";
    xhr.upload.addEventListener("progress", (e) => {
      if (e.lengthComputable && bar) bar.style.width = `${Math.round((e.loaded / e.total) * 100)}%`;
    });
    xhr.addEventListener("load", () => {
      if (bar) bar.style.width = "100%";
      let data = {};
      try { data = JSON.parse(xhr.responseText || "{}"); } catch { /* ignore */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data);
      else reject(new Error(data.error || `Upload failed (${xhr.status})`));
      setTimeout(() => {
        if (zone) zone.style.display = "none";
        if (bar) bar.style.width = "0%";
      }, 600);
    });
    xhr.addEventListener("error", () => reject(new Error("Network error during upload.")));
    xhr.open("POST", `/api/${kind}`);
    xhr.send(fd);
  });
}

async function uploadFiles(kind, fileList) {
  const files = [...fileList];
  if (files.some(isFolderFile)) {
    rejectFolderUpload();
    return;
  }
  let uploaderName = null;
  if (kind === "submissions") {
    if (!requireUploaderName()) return;
    uploaderName = $("uploaderName").value.trim().replace(/\s+/g, " ");
  }
  let ok = 0;
  for (const file of files) {
    if (file.size > MAX_FILE) {
      toast(`“${file.name}” is larger than 50 MB and was skipped.`, "error");
      continue;
    }
    try {
      await uploadOne(kind, file, uploaderName);
      ok += 1;
      toast(`Uploaded ${file.name}`, "ok");
    } catch (err) {
      toast(`Could not upload ${file.name}: ${err.message}`, "error");
    }
  }
  if (ok) {
    // Required on every upload: clear the field for the next batch.
    const input = $("uploaderName");
    if (input) input.value = "";
    try { await loadState(); } catch { /* keep old view */ }
  }
}

function wireDragAndDrop() {
  const input = $("fileInput");

  input.addEventListener("change", () => {
    if (pendingUpload && input.files.length) uploadFiles(pendingUpload, input.files);
    input.value = "";
  });

  document.addEventListener("click", (e) => {
    const zone = e.target.closest ? e.target.closest(".dropzone") : null;
    if (!zone) return;
    if (zone.dataset.kind === "submissions" && !requireUploaderName()) return;
    pendingUpload = zone.dataset.kind;
    input.click();
  });
  document.addEventListener("keydown", (e) => {
    const zone = e.target.closest ? e.target.closest(".dropzone") : null;
    if (zone && (e.key === "Enter" || e.key === " ")) {
      e.preventDefault();
      if (zone.dataset.kind === "submissions" && !requireUploaderName()) return;
      pendingUpload = zone.dataset.kind;
      input.click();
    }
  });

  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", (e) => e.preventDefault());

  document.addEventListener("dragover", (e) => {
    const zone = e.target.closest ? e.target.closest(".dropzone") : null;
    if (zone) {
      e.preventDefault();
      document.querySelectorAll(".dropzone.drag-over").forEach((z) => {
        if (z !== zone) z.classList.remove("drag-over");
      });
      zone.classList.add("drag-over");
    }
  });
  document.addEventListener("dragleave", (e) => {
    const zone = e.target.closest ? e.target.closest(".dropzone") : null;
    if (zone && !zone.contains(e.relatedTarget)) zone.classList.remove("drag-over");
  });
  document.addEventListener("drop", (e) => {
    const zone = e.target.closest ? e.target.closest(".dropzone") : null;
    document.querySelectorAll(".dropzone.drag-over").forEach((z) => z.classList.remove("drag-over"));
    if (!zone) return;
    e.preventDefault();
    if (dataTransferHasFolder(e.dataTransfer)) {
      rejectFolderUpload();
      return;
    }
    if (zone.dataset.kind === "submissions" && !requireUploaderName()) return;
    if (e.dataTransfer && e.dataTransfer.files.length) {
      uploadFiles(zone.dataset.kind, e.dataTransfer.files);
    }
  });
}

/* ---------------- ZIP (host) ---------------- */

async function downloadZipAll() {
  try {
    const res = await fetch("/api/zip-all");
    if (!res.ok) {
      let msg = "Nothing to download yet.";
      try { msg = (await res.json()).error || msg; } catch { /* ignore */ }
      toast(msg, "error");
      return;
    }
    const blob = await res.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "all-submissions.zip";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  } catch (err) {
    toast(`Download failed: ${err.message}`, "error");
  }
}

/* ---------------- init ---------------- */

(async function init() {
  wireDragAndDrop();
  $("zipBtn").addEventListener("click", downloadZipAll);
  try {
    await loadState();
    $("app").hidden = false;
    $("loading").hidden = true;
  } catch (err) {
    $("loading").textContent = `Could not reach the server: ${err.message}`;
  }
})();
