const state = {
  events: [],
  activeEventId: "",
  dirStatus: "all",
  dirTier: "all",
  dirQuery: "",
  dirPage: 1,
  dirTotalPages: 1,
  offlineQueue: JSON.parse(localStorage.getItem("gd_offline_scans") || "[]"),
  cameraStream: null,
  cameraTimer: null,
  role: "admin",
};

const $ = (sel) => document.querySelector(sel);

function esc(val) {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

async function api(path, method = "GET", body) {
  const res = await fetch(path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  let data = {};
  try {
    data = await res.json();
  } catch (_) {
    data = {};
  }
  if (!res.ok) {
    const err = new Error(data.message || data.error || `HTTP ${res.status}`);
    err.status = res.status;
    err.payload = data;
    throw err;
  }
  return data;
}

/* WEB AUDIO SCANNER BEEPS */
function playTone(type) {
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return;
    const ctx = new Ctx();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.connect(gain);
    gain.connect(ctx.destination);

    if (type === "approved") {
      osc.type = "sine";
      osc.frequency.setValueAtTime(880, ctx.currentTime);
      osc.frequency.setValueAtTime(1174, ctx.currentTime + 0.08);
      gain.gain.setValueAtTime(0.18, ctx.currentTime);
      osc.start();
      osc.stop(ctx.currentTime + 0.18);
    } else if (type === "duplicate") {
      osc.type = "triangle";
      osc.frequency.setValueAtTime(440, ctx.currentTime);
      osc.frequency.setValueAtTime(330, ctx.currentTime + 0.12);
      gain.gain.setValueAtTime(0.22, ctx.currentTime);
      osc.start();
      osc.stop(ctx.currentTime + 0.28);
    } else {
      osc.type = "sawtooth";
      osc.frequency.setValueAtTime(210, ctx.currentTime);
      gain.gain.setValueAtTime(0.22, ctx.currentTime);
      osc.start();
      osc.stop(ctx.currentTime + 0.34);
    }
  } catch (_) {}
}

/* VIEW SWITCHING */
const VIEW_TITLES = {
  dashboard: "Command Dashboard",
  scanner: "Gate Scanner · Rapid Entry & Exit",
  directory: "Crowd & Pass Directory",
  bulk: "Walk-In Registration & Bulk Ops",
  events: "Events & Security Audit Logs",
};

function switchView(viewId) {
  if (state.role === "gate" && viewId !== "scanner") {
    alert("Gate Volunteer Lock is active. Switch role back to Command Admin to leave Gate Scanner.");
    return;
  }
  document.querySelectorAll(".view").forEach((v) => {
    v.classList.toggle("active", v.id === `view-${viewId}`);
  });
  document.querySelectorAll(".nav-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.view === viewId);
  });
  $("#view-heading").textContent = VIEW_TITLES[viewId] || "Command Dashboard";

  if (viewId === "scanner") {
    setTimeout(() => $("#scan-input").focus(), 60);
  } else if (viewId === "directory") {
    loadDirectory();
  } else if (viewId === "events") {
    loadAuditLogs();
  } else if (viewId === "dashboard") {
    loadDashboard();
  }
}

/* NETWORK & OFFLINE SYNC */
function updateNetworkUI() {
  const online = navigator.onLine;
  const pill = $("#net-status");
  pill.classList.toggle("offline", !online);
  $("#net-label").textContent = online ? "ONLINE · SYNCED" : "OFFLINE · BUFFERING";

  const badge = $("#offline-queue-badge");
  if (state.offlineQueue.length > 0) {
    badge.hidden = false;
    $("#offline-queue-count").textContent = state.offlineQueue.length;
  } else {
    badge.hidden = true;
  }
}

function enqueueOfflineScan(payload) {
  state.offlineQueue.push({ ...payload, queued_at: new Date().toISOString() });
  localStorage.setItem("gd_offline_scans", JSON.stringify(state.offlineQueue));
  updateNetworkUI();
}

async function flushOfflineQueue() {
  if (!navigator.onLine || state.offlineQueue.length === 0) return;
  const pending = [...state.offlineQueue];
  const remaining = [];
  for (const item of pending) {
    try {
      await api("/api/scan", "POST", item);
    } catch (err) {
      if (!err.status) remaining.push(item);
    }
  }
  state.offlineQueue = remaining;
  localStorage.setItem("gd_offline_scans", JSON.stringify(remaining));
  updateNetworkUI();
  loadDashboard();
}

/* EVENTS & DYNAMIC PER-EVENT GATES */
function syncGateDropdown(ev) {
  const sel = $("#scan-gate");
  const prevVal = sel.value;
  const rawGates = (ev && ev.gates ? ev.gates : "Gate 1 - North,Gate 2 - Main,Gate 3 - VIP,Help Desk")
    .split(",")
    .map((g) => g.trim())
    .filter(Boolean);

  if (!rawGates.includes("Exception / Help Desk")) {
    rawGates.push("Exception / Help Desk");
  }

  sel.innerHTML = rawGates.map((g) => `<option value="${esc(g)}">${esc(g)}</option>`).join("");
  if (prevVal && rawGates.includes(prevVal)) {
    sel.value = prevVal;
  }
}

async function loadEvents() {
  state.events = await api("/api/events");
  const sel = $("#global-event-select");
  const prev = state.activeEventId;
  sel.innerHTML = "";

  state.events.forEach((ev) => {
    const opt = document.createElement("option");
    opt.value = ev.id;
    opt.textContent = `${ev.name} (${ev.status.toUpperCase()})`;
    sel.appendChild(opt);
  });

  if (prev && state.events.some((e) => String(e.id) === String(prev))) {
    state.activeEventId = prev;
  } else if (state.events.length > 0) {
    state.activeEventId = String(state.events[0].id);
  }
  sel.value = state.activeEventId;

  const activeEv = state.events.find((e) => String(e.id) === String(state.activeEventId));
  $("#event-venue-badge").textContent = activeEv
    ? `${activeEv.venue} · ${activeEv.date}`
    : "No Active Operation";
  $("#btn-export-csv").href = `/api/export.csv?event_id=${encodeURIComponent(state.activeEventId)}`;

  syncGateDropdown(activeEv);
  renderEventsList();
}

function renderEventsList() {
  const box = $("#events-list");
  box.innerHTML = state.events
    .map(
      (ev) => `
      <div class="ev-card">
        <div>
          <strong>${esc(ev.name)}</strong>
          <div class="muted">${esc(ev.date)} · ${esc(ev.venue)} · Cap: ${Number(ev.capacity).toLocaleString()} · Fee: ₹${ev.ticket_price || 0}</div>
          <div class="muted">Gates: <strong>${esc(ev.gates || "")}</strong></div>
          <div class="muted">Registered: <strong>${ev.registered}</strong> · Inside: <strong>${ev.present}</strong></div>
        </div>
        <div class="row-actions">
          <button class="mini-btn ok" type="button" data-edit-gates="${ev.id}">Edit Gates</button>
          <button class="mini-btn bad" type="button" data-del-event="${ev.id}">Delete</button>
        </div>
      </div>`
    )
    .join("");

  box.querySelectorAll("[data-edit-gates]").forEach((btn) => {
    btn.onclick = async () => {
      const ev = state.events.find((x) => String(x.id) === btn.dataset.editGates);
      if (!ev) return;
      const updatedGates = prompt("Enter comma-separated Entry Gates for this event:", ev.gates || "");
      if (updatedGates === null || !updatedGates.trim()) return;
      await api(`/api/events/${ev.id}`, "PATCH", { gates: updatedGates.trim() });
      await loadEvents();
    };
  });

  box.querySelectorAll("[data-del-event]").forEach((btn) => {
    btn.onclick = async () => {
      if (!confirm("Delete this event and all its associated records?")) return;
      await api(`/api/events/${btn.dataset.delEvent}`, "DELETE");
      await loadEvents();
      await loadDashboard();
    };
  });
}

/* COMMAND DASHBOARD */
async function loadDashboard() {
  const qs = state.activeEventId ? `?event_id=${encodeURIComponent(state.activeEventId)}` : "";
  const [ov, logs] = await Promise.all([api(`/api/overview${qs}`), api(`/api/logs${qs}&limit=14`)]);

  $("#kpi-total").textContent = Number(ov.total_registered).toLocaleString();
  $("#kpi-pending-tag").textContent = `${Number(ov.pending).toLocaleString()} pending`;
  $("#kpi-rev-sub").textContent = `Collections: ₹${Number(ov.revenue || 0).toLocaleString()}`;
  $("#kpi-present").textContent = Number(ov.present).toLocaleString();
  $("#kpi-occ-tag").textContent = `${ov.occupancy_pct}%`;
  $("#kpi-exit-sub").textContent = `${Number(ov.exited || 0).toLocaleString()} exited venue`;
  $("#kpi-velocity").textContent = ov.velocity_per_min.toFixed(1);
  $("#kpi-15m-tag").textContent = `${ov.velocity_15m} / 15m`;
  $("#kpi-remaining").textContent = Number(ov.remaining_capacity).toLocaleString();
  $("#kpi-flagged-tag").textContent = `${ov.flagged} flagged`;
  $("#kpi-cap-sub").textContent = `Of ${Number(ov.capacity).toLocaleString()} venue ceiling`;

  const fill = $("#cap-meter-fill");
  const pct = Math.min(100, ov.occupancy_pct);
  fill.style.width = `${pct}%`;
  fill.classList.remove("warn", "crit");
  const alertTxt = $("#cap-alert-text");
  if (pct >= 95) {
    fill.classList.add("crit");
    alertTxt.textContent = "CRITICAL CAPACITY (95%+) · HOLD GENERAL ENTRY";
    alertTxt.style.color = "var(--red)";
  } else if (pct >= 80) {
    fill.classList.add("warn");
    alertTxt.textContent = "HIGH DENSITY ALERT (80%+) · OPEN OVERFLOW LANES";
    alertTxt.style.color = "var(--amber)";
  } else {
    alertTxt.textContent = "NORMAL FLOW";
    alertTxt.style.color = "var(--emerald)";
  }

  const gateBox = $("#gate-bars");
  if (!ov.gates.length) {
    gateBox.innerHTML = `<p class="muted">No gate entries recorded yet.</p>`;
  } else {
    const maxGate = Math.max(...ov.gates.map((g) => g.count), 1);
    gateBox.innerHTML = ov.gates
      .map(
        (g) => `
        <div class="gate-bar-item">
          <div class="gate-meta">
            <strong>${esc(g.gate)}</strong>
            <span class="mono-code">${Number(g.count).toLocaleString()}</span>
          </div>
          <div class="gate-bar-bg">
            <div class="gate-bar-fg" style="width:${Math.round((g.count / maxGate) * 100)}%"></div>
          </div>
        </div>`
      )
      .join("");
  }

  const waveBox = $("#hourly-chart");
  if (!ov.hourly.length) {
    waveBox.innerHTML = `<p class="muted">Arrival wave populates as attendees scan in.</p>`;
  } else {
    const maxH = Math.max(...ov.hourly.map((h) => h.count), 1);
    waveBox.innerHTML = ov.hourly
      .map(
        (h) => `
        <div class="wave-col" title="${h.hour}:00 — ${h.count} arrivals">
          <div class="wave-bar" style="height:${Math.max(8, Math.round((h.count / maxH) * 100))}%"></div>
          <span>${esc(h.hour)}h</span>
        </div>`
      )
      .join("");
  }

  const tierBox = $("#tier-list");
  if (!ov.tiers.length) {
    tierBox.innerHTML = `<p class="muted">No credentials issued yet.</p>`;
  } else {
    tierBox.innerHTML = ov.tiers
      .map(
        (t) => `
        <div class="tier-box">
          <strong>${esc(t.tier)}</strong>
          <span>${t.present} / ${t.total}</span>
        </div>`
      )
      .join("");
  }

  renderFeedList("#live-feed", logs);
}

function renderFeedList(selector, logs) {
  const box = $(selector);
  if (!logs || !logs.length) {
    box.innerHTML = `<p class="muted">No scan telemetry recorded yet.</p>`;
    return;
  }
  box.innerHTML = logs
    .map((l) => {
      const cls =
        l.action === "CHECK_IN_OK" || l.action === "CHECK_OUT_OK"
          ? ""
          : l.action === "DUPLICATE_BLOCKED"
          ? "warn"
          : "bad";
      return `
        <div class="feed-item ${cls}">
          <div>
            <code>${esc(l.pass_code)}</code> · <strong>${esc(l.participant_name || "Unknown")}</strong>
            <div class="muted">${esc(l.gate)} · ${esc(l.detail || l.action)}</div>
          </div>
          <span class="muted">${esc((l.created_at || "").slice(11, 19))}</span>
        </div>`;
    })
    .join("");
}

/* GATE SCANNER */
function setScanBanner(stateClass, badge, title, detail) {
  const banner = $("#scan-banner");
  banner.className = `scan-banner ${stateClass}`;
  $("#banner-code").textContent = badge;
  $("#banner-title").textContent = title;
  $("#banner-detail").textContent = detail;
}

function prependLocalHistory(entry) {
  const box = $("#local-scan-history");
  const div = document.createElement("div");
  div.className = `feed-item ${entry.cls}`;
  div.innerHTML = `
    <div>
      <code>${esc(entry.code)}</code> · <strong>${esc(entry.title)}</strong>
      <div class="muted">${esc(entry.detail)}</div>
    </div>
    <span class="muted">${new Date().toLocaleTimeString()}</span>`;
  box.prepend(div);
  while (box.children.length > 25) box.removeChild(box.lastChild);
}

async function processScan(rawCode) {
  const code = rawCode.trim().toUpperCase();
  if (!code) return;
  const payload = {
    pass_code: code,
    event_id: state.activeEventId,
    gate: $("#scan-gate").value,
    mode: $("#scan-mode").value,
    operator: $("#scan-operator").value.trim() || "Gate Operator",
  };

  if (!navigator.onLine) {
    enqueueOfflineScan(payload);
    playTone("approved");
    setScanBanner("approved", "QUEUED OFFLINE", `Buffered: ${code}`, "Saved locally; will auto-sync when connection restores.");
    prependLocalHistory({ cls: "warn", code, title: "Offline Buffered Scan", detail: payload.gate });
    return;
  }

  try {
    const res = await api("/api/scan", "POST", payload);
    const p = res.participant;
    playTone("approved");
    if (res.outcome === "EXITED") {
      setScanBanner("duplicate", "EXIT LOGGED", `${p.name} (${p.pass_code})`, res.message);
      prependLocalHistory({ cls: "warn", code: p.pass_code, title: `${p.name} — EXITED`, detail: payload.gate });
    } else {
      setScanBanner(
        "approved",
        "ACCESS GRANTED",
        `${p.name} (${p.pass_code})`,
        `${p.tier} · Zone: ${p.zone} · Cleared at ${payload.gate}`
      );
      prependLocalHistory({
        cls: "",
        code: p.pass_code,
        title: `${p.name} — APPROVED`,
        detail: `${p.tier} · ${payload.gate}`,
      });
    }
    loadDashboard();
  } catch (err) {
    const data = err.payload || {};
    const p = data.participant;
    if (data.outcome === "DUPLICATE") {
      playTone("duplicate");
      setScanBanner("duplicate", "DUPLICATE BLOCKED", `${p ? p.name : code} — ALREADY INSIDE`, data.message);
      prependLocalHistory({ cls: "warn", code, title: `${p ? p.name : code} — DUPLICATE`, detail: data.message });
    } else {
      playTone("rejected");
      setScanBanner(
        "rejected",
        data.outcome || "REJECTED",
        p ? `${p.name} (${p.pass_code})` : `Invalid Credential: ${code}`,
        data.message || err.message
      );
      prependLocalHistory({ cls: "bad", code, title: data.outcome || "REJECTED", detail: data.message || err.message });
    }
  }
}

/* CAMERA QR / BARCODE SCANNER */
async function toggleCameraScanner() {
  const box = $("#camera-box");
  const btn = $("#btn-camera-toggle");
  if (state.cameraStream) {
    clearInterval(state.cameraTimer);
    state.cameraStream.getTracks().forEach((t) => t.stop());
    state.cameraStream = null;
    box.hidden = true;
    btn.textContent = "Enable Camera Scan";
    return;
  }

  if (!("BarcodeDetector" in window)) {
    alert("Your browser does not support native camera BarcodeDetector. Use Chrome/Edge on Android/Windows or type the Pass ID.");
    return;
  }

  try {
    state.cameraStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
    const video = $("#qr-video");
    video.srcObject = state.cameraStream;
    await video.play();
    box.hidden = false;
    btn.textContent = "Stop Camera Scan";

    const detector = new window.BarcodeDetector({ formats: ["qr_code", "code_128", "ean_13"] });
    let lastCode = "";
    let lastTime = 0;

    state.cameraTimer = setInterval(async () => {
      try {
        const codes = await detector.detect(video);
        if (codes.length > 0) {
          const val = (codes[0].rawValue || "").trim();
          const now = Date.now();
          if (val && (val !== lastCode || now - lastTime > 3000)) {
            lastCode = val;
            lastTime = now;
            $("#scan-input").value = val;
            processScan(val);
          }
        }
      } catch (_) {}
    }, 350);
  } catch (err) {
    alert("Camera access denied or unavailable: " + err.message);
  }
}

/* CROWD DIRECTORY */
async function loadDirectory() {
  const params = new URLSearchParams({
    q: state.dirQuery,
    status: state.dirStatus,
    tier: state.dirTier,
    event_id: state.activeEventId,
    page: String(state.dirPage),
    limit: "50",
  });
  const res = await api(`/api/participants?${params.toString()}`);
  state.dirTotalPages = res.total_pages;

  $("#dir-summary").textContent = `Showing ${res.items.length} of ${Number(res.total).toLocaleString()} matching attendees`;
  $("#page-indicator").textContent = `Page ${res.page} of ${res.total_pages}`;
  $("#page-prev").disabled = res.page <= 1;
  $("#page-next").disabled = res.page >= res.total_pages;

  const tbody = $("#dir-tbody");
  if (!res.items.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="muted">No attendees match your current filter.</td></tr>`;
    return;
  }

  tbody.innerHTML = res.items
    .map((p) => {
      const badgeCls =
        p.status === "present"
          ? "ok"
          : p.status === "flagged"
          ? "bad"
          : p.status === "exited"
          ? "warn"
          : "neutral";
      return `
        <tr>
          <td><span class="mono-code">${esc(p.pass_code)}</span></td>
          <td><strong>${esc(p.name)}</strong><div class="muted">${esc(p.contact || "-")}</div></td>
          <td>${esc(p.department || "-")}<div class="muted">${esc(p.year || "")}</div></td>
          <td><strong>${esc(p.tier)}</strong><div class="muted">${esc(p.zone)}</div></td>
          <td><span class="tag-pill ${badgeCls}">${esc(p.status.toUpperCase())}</span></td>
          <td>${esc(p.gate || "-")}<div class="muted">${esc(p.checked_in_at || "")}</div></td>
          <td>
            <div class="row-actions">
              <button class="mini-btn" type="button" data-pass-id="${p.id}">QR Pass</button>
              <button class="mini-btn ok" type="button" data-set-status="present" data-id="${p.id}">Present</button>
              <button class="mini-btn warn" type="button" data-set-status="flagged" data-id="${p.id}">Flag</button>
              <button class="mini-btn bad" type="button" data-del-id="${p.id}">Del</button>
            </div>
          </td>
        </tr>`;
    })
    .join("");

  tbody.querySelectorAll("[data-pass-id]").forEach((btn) => {
    btn.onclick = () => {
      const item = res.items.find((x) => String(x.id) === btn.dataset.passId);
      if (item) openPassModal(item);
    };
  });

  tbody.querySelectorAll("[data-set-status]").forEach((btn) => {
    btn.onclick = async () => {
      await api(`/api/participants/${btn.dataset.id}`, "PATCH", {
        status: btn.dataset.setStatus,
        gate: "Directory Desk",
      });
      loadDirectory();
      loadDashboard();
    };
  });

  tbody.querySelectorAll("[data-del-id]").forEach((btn) => {
    btn.onclick = async () => {
      if (!confirm("Remove this attendee record?")) return;
      await api(`/api/participants/${btn.dataset.delId}`, "DELETE");
      loadDirectory();
      loadDashboard();
    };
  });
}

/* DETERMINISTIC QR SVG GENERATOR */
function buildQRSVG(code) {
  const size = 21;
  const cell = 6;
  let hash = 2166136261;
  for (let i = 0; i < code.length; i++) {
    hash ^= code.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  let rects = "";
  const isFinder = (r, c) =>
    (r < 7 && c < 7) || (r < 7 && c >= size - 7) || (r >= size - 7 && c < 7);

  for (let r = 0; r < size; r++) {
    for (let c = 0; c < size; c++) {
      let dark = false;
      if (isFinder(r, c)) {
        const lr = r >= size - 7 ? r - (size - 7) : r;
        const lc = c >= size - 7 ? c - (size - 7) : c;
        dark = lr === 0 || lr === 6 || lc === 0 || lc === 6 || (lr >= 2 && lr <= 4 && lc >= 2 && lc <= 4);
      } else {
        const v = ((hash >>> ((r * size + c) % 24)) ^ (r * 31 + c * 17 + code.charCodeAt((r + c) % code.length))) & 1;
        dark = v === 1;
      }
      if (dark) {
        rects += `<rect x="${c * cell + 8}" y="${r * cell + 8}" width="${cell}" height="${cell}" fill="#0f172a"/>`;
      }
    }
  }
  const dim = size * cell + 16;
  return `<svg width="${dim}" height="${dim}" viewBox="0 0 ${dim} ${dim}" xmlns="http://www.w3.org/2000/svg">${rects}</svg>`;
}

function openPassModal(p) {
  const activeEv = state.events.find((e) => String(e.id) === String(p.event_id || state.activeEventId));
  $("#modal-tier-badge").textContent = (p.tier || "GENERAL").toUpperCase();
  $("#modal-event-name").textContent = activeEv ? activeEv.name : "GreenDesk Event";
  $("#modal-pass-title").textContent = p.name;
  $("#modal-meta").textContent = `${p.department || "General"} ${p.year ? "· " + p.year : ""}`;
  $("#modal-barcode").innerHTML = buildQRSVG(p.pass_code || "GD-000000");
  $("#modal-pass-code").textContent = p.pass_code;
  $("#modal-zone").textContent = p.zone || "Main Arena";
  $("#modal-status").textContent = (p.status || "registered").toUpperCase();
  $("#pass-modal").hidden = false;
}

/* AUDIT LOGS */
async function loadAuditLogs() {
  const q = $("#log-search").value.trim();
  const params = new URLSearchParams({ event_id: state.activeEventId, q, limit: "100" });
  const logs = await api(`/api/logs?${params.toString()}`);
  renderFeedList("#audit-log-list", logs);
}

/* INITIALIZATION */
document.addEventListener("DOMContentLoaded", async () => {
  setInterval(() => {
    $("#live-clock").textContent = new Date().toLocaleTimeString("en-GB");
  }, 1000);

  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.onclick = () => switchView(btn.dataset.view);
  });

  $("#theme-toggle").onclick = () => {
    const html = document.documentElement;
    html.dataset.theme = html.dataset.theme === "dark" ? "high-contrast" : "dark";
  };

  // Role Lock (Admin vs Gate Scanner Only)
  $("#role-lock-btn").onclick = () => {
    if (state.role === "admin") {
      state.role = "gate";
      $("#role-lock-btn").textContent = "Role: Gate Volunteer (Locked)";
      document.querySelectorAll(".admin-only").forEach((el) => (el.hidden = true));
      switchView("scanner");
    } else {
      const pin = prompt("Enter Command Admin PIN to unlock (default: 1234):");
      if (pin === "1234") {
        state.role = "admin";
        $("#role-lock-btn").textContent = "Role: Command Admin";
        document.querySelectorAll(".admin-only").forEach((el) => (el.hidden = false));
      } else if (pin !== null) {
        alert("Incorrect Admin PIN.");
      }
    }
  };

  $("#global-event-select").onchange = (e) => {
    state.activeEventId = e.target.value;
    state.dirPage = 1;
    const activeEv = state.events.find((ev) => String(ev.id) === String(state.activeEventId));
    $("#event-venue-badge").textContent = activeEv ? `${activeEv.venue} · ${activeEv.date}` : "";
    $("#btn-export-csv").href = `/api/export.csv?event_id=${encodeURIComponent(state.activeEventId)}`;
    syncGateDropdown(activeEv);
    loadDashboard();
    loadDirectory();
    loadAuditLogs();
  };

  $("#btn-seed-demo").onclick = async () => {
    const btn = $("#btn-seed-demo");
    btn.disabled = true;
    btn.textContent = "Seeding 500...";
    try {
      await api("/api/demo-seed", "POST", { event_id: state.activeEventId, count: 500 });
      await loadEvents();
      await loadDashboard();
    } finally {
      btn.disabled = false;
      btn.textContent = "+ Seed 500 Demo Crowd";
    }
  };

  $("#scan-form").onsubmit = (e) => {
    e.preventDefault();
    const input = $("#scan-input");
    const val = input.value;
    input.value = "";
    input.focus();
    processScan(val);
  };

  $("#btn-camera-toggle").onclick = toggleCameraScanner;
  $("#btn-sync-now").onclick = flushOfflineQueue;

  let searchTimer = null;
  $("#dir-search").oninput = (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.dirQuery = e.target.value.trim();
      state.dirPage = 1;
      loadDirectory();
    }, 220);
  };

  document.querySelectorAll("#dir-status-chips .chip").forEach((chip) => {
    chip.onclick = () => {
      document.querySelectorAll("#dir-status-chips .chip").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      state.dirStatus = chip.dataset.status;
      state.dirPage = 1;
      loadDirectory();
    };
  });

  $("#dir-tier-filter").onchange = (e) => {
    state.dirTier = e.target.value;
    state.dirPage = 1;
    loadDirectory();
  };

  $("#page-prev").onclick = () => {
    if (state.dirPage > 1) {
      state.dirPage--;
      loadDirectory();
    }
  };

  $("#page-next").onclick = () => {
    if (state.dirPage < state.dirTotalPages) {
      state.dirPage++;
      loadDirectory();
    }
  };

  $("#walkin-form").onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = Object.fromEntries(fd.entries());
    payload.auto_checkin = fd.get("auto_checkin") === "on";
    payload.event_id = state.activeEventId;
    const created = await api("/api/participants", "POST", payload);
    e.target.reset();
    $("#walkin-msg").textContent = `Issued Pass ${created.pass_code} for ${created.name}.`;
    openPassModal(created);
    loadDashboard();
  };

  const dropzone = $("#csv-dropzone");
  const fileInput = $("#csv-file-input");
  dropzone.onclick = () => fileInput.click();
  dropzone.ondragover = (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  };
  dropzone.ondragleave = () => dropzone.classList.remove("dragover");
  dropzone.ondrop = async (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    const file = e.dataTransfer.files[0];
    if (file) $("#csv-paste-area").value = await file.text();
  };
  fileInput.onchange = async (e) => {
    const file = e.target.files[0];
    if (file) $("#csv-paste-area").value = await file.text();
  };

  $("#btn-import-csv").onclick = async () => {
    const csv_text = $("#csv-paste-area").value;
    if (!csv_text.trim()) return;
    const res = await api("/api/participants/bulk", "POST", {
      event_id: state.activeEventId,
      csv_text,
    });
    $("#bulk-msg").textContent = `Imported ${res.inserted} attendees (${res.skipped} skipped).`;
    $("#csv-paste-area").value = "";
    loadEvents();
    loadDashboard();
  };

  $("#event-create-form").onsubmit = async (e) => {
    e.preventDefault();
    const payload = Object.fromEntries(new FormData(e.target).entries());
    const ev = await api("/api/events", "POST", payload);
    e.target.reset();
    state.activeEventId = String(ev.id);
    $("#event-msg").textContent = `Deployed operation: ${ev.name}`;
    await loadEvents();
    await loadDashboard();
  };

  $("#log-search").oninput = () => loadAuditLogs();

  $("#modal-close").onclick = () => ($("#pass-modal").hidden = true);
  $("#pass-modal").onclick = (e) => {
    if (e.target.id === "pass-modal") $("#pass-modal").hidden = true;
  };
  $("#btn-copy-code").onclick = () => {
    navigator.clipboard?.writeText($("#modal-pass-code").textContent);
    $("#btn-copy-code").textContent = "Copied!";
    setTimeout(() => ($("#btn-copy-code").textContent = "Copy Pass ID"), 1500);
  };
  $("#btn-print-pass").onclick = () => window.print();

  window.addEventListener("online", () => {
    updateNetworkUI();
    flushOfflineQueue();
  });
  window.addEventListener("offline", updateNetworkUI);
  updateNetworkUI();

  await loadEvents();
  await loadDashboard();
  setInterval(() => {
    if (document.querySelector("#view-dashboard.active")) {
      loadDashboard();
    }
  }, 5000);
});