"use strict";
/*
 * Recruitment Scheduler -- page logic.
 *
 * All scheduling happens in Python (engine/*.py), run in the browser by
 * worker.js. This file only handles the page: showing things, reading
 * uploads, and keeping `state` (which is also the save file) up to date.
 */

const VERSION = "8";
const STORE_KEY = "recruit-scheduler-state-v1";
const TAB_KEY = "recruit-scheduler-tab-v1";

// ------------------------------------------------------------------ engine
const engine = (() => {
  const worker = new Worker(`worker.js?v=${VERSION}`);
  const pending = new Map();
  let nextId = 1;
  let resolveReady, rejectReady;
  const ready = new Promise((res, rej) => { resolveReady = res; rejectReady = rej; });
  ready.catch(() => {});
  worker.onmessage = (e) => {
    const m = e.data;
    if (m.type === "ready") return resolveReady();
    if (m.type === "fatal") return rejectReady(new Error(m.error));
    const p = pending.get(m.id);
    if (!p) return;
    pending.delete(m.id);
    m.ok ? p.resolve(m.value) : p.reject(new Error(m.error));
  };
  worker.onerror = (e) => rejectReady(new Error(e.message || "The scheduler couldn't start."));
  async function call(fn, ...args) {
    await ready;
    return new Promise((resolve, reject) => {
      const id = nextId++;
      pending.set(id, { resolve, reject });
      worker.postMessage({ id, fn, args });
    });
  }
  return { call, ready };
})();

async function py(fn, ...args) {
  const r = await engine.call(fn, ...args);
  if (r && r.ok === false) throw new Error(r.error);
  return r;
}

// ------------------------------------------------------------------- state
let DEFAULTS = null;
let engineState = "loading"; // loading | ready | error
let engineError = "";

function blankState() {
  return { version: 1, settings: {}, recruiters: [], preferences: {}, separations: [], rounds: [] };
}

function loadState() {
  try {
    const raw = localStorage.getItem(STORE_KEY);
    if (raw) return Object.assign(blankState(), JSON.parse(raw));
  } catch (e) { /* storage blocked or corrupt -- start fresh */ }
  return blankState();
}

let state = loadState();
const ui = {
  tab: (() => { try { return localStorage.getItem(TAB_KEY) || "recruiters"; } catch (e) { return "recruiters"; } })(),
  busy: null,
  summaries: {},
  sort: { key: "year", dir: 1 },
  yearFilter: "",
  flaggedOnly: false,
  showGrid: {},
  highlight: null,
  notes: {},          // per-area messages from uploads: {area: {kind, text, list}}
};

function save() {
  try { localStorage.setItem(STORE_KEY, JSON.stringify(state)); } catch (e) { /* ignore */ }
}
function setTab(tab) {
  ui.tab = tab;
  try { localStorage.setItem(TAB_KEY, tab); } catch (e) { /* ignore */ }
  render();
}

const usernames = () => state.recruiters.map((r) => r.username);
const nameOf = (u) => (state.recruiters.find((r) => r.username === u) || {}).name || u;
const yearNames = () => (state.settings.years || []).map((y) => y.name);

/** Anything that changes the inputs makes un-finalized schedules out of date. */
function markStale(onlyIdx = null) {
  state.rounds.forEach((r, i) => {
    if (onlyIdx !== null && i !== onlyIdx) return;
    if (r.result && r.status !== "final") r.stale = true;
  });
}

// ------------------------------------------------------------------ helpers
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function toast(text) {
  const el = document.getElementById("toast");
  el.textContent = text;
  el.classList.add("show");
  clearTimeout(toast.t);
  toast.t = setTimeout(() => el.classList.remove("show"), 3200);
}

function download(filename, data, type) {
  const blob = data instanceof Blob ? data : new Blob([data], { type });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

const today = () => new Date().toISOString().slice(0, 10);
const csvCell = (v) => (/[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
const csv = (rows) => rows.map((r) => r.map(csvCell).join(",")).join("\n") + "\n";

function noteHtml(area) {
  const n = ui.notes[area];
  if (!n) return "";
  const list = n.list && n.list.length
    ? `<ul>${n.list.slice(0, 12).map((x) => `<li>${esc(x)}</li>`).join("")}${n.list.length > 12 ? `<li>…and ${n.list.length - 12} more</li>` : ""}</ul>` : "";
  return `<div class="msg ${n.kind}">${esc(n.text)}${list}</div>`;
}

/** Day number for each party, never going backwards (missing = Day 1). */
function daysOf(r) {
  const raw = r.party_days || [];
  let last = 1;
  return r.pnm_counts.map((_, p) => (last = Math.max(last, Number(raw[p]) || last, 1)));
}
const multiDay = (days) => new Set(days).size > 1;

const PAT = { G: "G", F: "F", N: "N", ".": "dot", x: "x" };
const PAT_TITLE = { G: "In a bump group", F: "Floater", N: "No-show", ".": "Off (available)", x: "Unavailable" };
function patternHtml(p, days) {
  return `<span class="pattern">${[...p].map((c, i) =>
    `${days && i && days[i] !== days[i - 1] ? '<b class="daygap" title="Next day"></b>' : ""}<i class="${PAT[c]}" title="${days && multiDay(days) ? `Day ${days[i]}, ` : ""}Party ${i + 1}: ${PAT_TITLE[c]}"></i>`).join("")}</span>`;
}

// ------------------------------------------------------------------ render
function render() {
  renderStatus();
  renderTabs();
  const panel = document.getElementById("panel");
  if (ui.tab.startsWith("round:")) {
    const i = Number(ui.tab.slice(6));
    if (!state.rounds[i]) { ui.tab = "recruiters"; return render(); }
    panel.innerHTML = renderRound(i);
    ensureSummary(i);
  } else if (ui.tab === "settings") {
    panel.innerHTML = renderSettings();
  } else if (ui.tab === "help") {
    panel.innerHTML = renderHelp();
  } else {
    panel.innerHTML = renderRecruiters();
  }
}

function renderStatus() {
  const el = document.getElementById("engine-status");
  el.className = "engine-status " + (engineState === "ready" ? "" : engineState);
  el.textContent = engineState === "ready" ? "Scheduler ready"
    : engineState === "error" ? "Scheduler failed to load" : "Starting scheduler…";
  el.title = engineError || (engineState === "loading" ? "The first visit downloads the scheduling engine (about 10 MB). After that it's cached." : "");
}

function renderTabs() {
  const t = (id, label, extra = "") =>
    `<button class="tab ${ui.tab === id ? "active" : ""}" data-action="tab" data-tab="${id}">${label}${extra}</button>`;
  let html = t("recruiters", `1. Recruiters <span class="muted small">(${state.recruiters.length})</span>`) + t("settings", "2. Settings");
  state.rounds.forEach((r, i) => {
    const st = r.stale ? "stale" : r.status || "draft";
    const label = { draft: "not generated", generated: "draft", final: "final", stale: "out of date" }[st];
    html += t(`round:${i}`, `${i + 3}. ${esc(r.name || "Round " + (i + 1))}`, ` <span class="pill ${st}">${label}</span>`);
  });
  html += `<button class="tab add" data-action="add-round">+ Add round</button>`;
  html += t("help", "? Help").replace('class="tab ', 'class="tab help ');
  document.getElementById("tabs").innerHTML = html;
}

// ---------- recruiters tab ----------
function renderRecruiters() {
  const n = state.recruiters.length;
  const prefCount = Object.values(state.preferences || {}).reduce((a, v) => a + v.length, 0);
  const upload = (kind, title, desc, statusText, required) => `
    <div class="card upload">
      <h3>${title} ${required ? "" : '<span class="muted small">(optional)</span>'}</h3>
      <p class="muted small">${desc}</p>
      <div class="row" style="margin-top:10px">
        <label class="btn file-btn ${kind !== "recruiters" && !n ? "disabled" : ""}">
          Upload CSV <input type="file" accept=".csv,text/csv" data-upload="${kind}" hidden ${kind !== "recruiters" && !n ? "disabled" : ""}>
        </label>
        <button class="linkbtn small" data-action="template" data-kind="${kind}">Download template</button>
      </div>
      <div class="status">${statusText}</div>
      ${noteHtml(kind)}
    </div>`;

  const yearOpts = (sel) => yearNames().map((y) => `<option ${y === sel ? "selected" : ""}>${esc(y)}</option>`).join("");
  const rows = state.recruiters.map((r) => `
    <tr>
      <td>${esc(r.username)}</td>
      <td><input type="text" value="${esc(r.name)}" data-rfield="name" data-u="${esc(r.username)}"></td>
      <td><select data-rfield="year" data-u="${esc(r.username)}">${yearOpts(r.year)}</select></td>
      <td><input type="text" value="${esc((state.preferences[r.username] || []).join(", "))}" placeholder="usernames, comma separated" data-rfield="requests" data-u="${esc(r.username)}"></td>
      <td><button class="linkbtn danger-text small" data-action="del-recruiter" data-u="${esc(r.username)}">Remove</button></td>
    </tr>`).join("");

  const sepOpts = state.recruiters.map((r) => `<option value="${esc(r.username)}">${esc(r.name)} (${esc(r.username)})</option>`).join("");
  // partner requests as pairs: mutual requests show as one "A ↔ B" chip,
  // one-way requests (e.g. from the CSV) as "A → B"
  const prefPairs = [];
  for (const [a, list] of Object.entries(state.preferences || {})) {
    for (const b of list) {
      const mutual = (state.preferences[b] || []).includes(a);
      if (mutual && a > b) continue; // already listed from the other side
      prefPairs.push({ a, b, mutual });
    }
  }
  const prefs = prefPairs.map((p) =>
    `<span class="pill final" style="margin:0 6px 6px 0">${esc(nameOf(p.a))} ${p.mutual ? "↔" : "→"} ${esc(nameOf(p.b))}
      <button class="linkbtn small" data-action="del-pref" data-a="${esc(p.a)}" data-b="${esc(p.b)}" title="Remove">×</button></span>`).join("");
  const seps = (state.separations || []).map((p, i) =>
    `<span class="pill draft" style="margin:0 6px 6px 0">${esc(nameOf(p[0]))} ↔ ${esc(nameOf(p[1]))}
      <button class="linkbtn small" data-action="del-sep" data-i="${i}" title="Remove">×</button></span>`).join("");

  return `
    <div class="intro">
      <h2>Recruiters</h2>
      <p class="muted">Start here. Upload your recruiter list, then (optionally) partner requests and people to keep apart. You can fix anything in the table below.</p>
    </div>
    ${engineState === "error" ? `<div class="msg err">The scheduler couldn't load: ${esc(engineError)}. Check your internet connection and refresh the page.</div>` : ""}
    <div class="grid-3">
      ${upload("recruiters", "Recruiters", "Columns: <b>username</b>, <b>name</b>, <b>year</b>. Year must match a year in Settings.",
        n ? `<span class="pill final">${n} recruiters loaded</span>` : '<span class="muted">Nothing loaded yet.</span>', true)}
      ${upload("preferences", "Partner requests", "Columns: <b>username</b>, then any number of requested usernames. Requests make people more likely to share a bump group.",
        prefCount ? `<span class="pill final">${prefCount} requests loaded</span>` : '<span class="muted">None loaded.</span>', false)}
      ${upload("separations", "Keep apart", "Each row lists usernames who must never be in the same bump group (e.g. <b>username1</b>, <b>username2</b>).",
        (state.separations || []).length ? `<span class="pill final">${state.separations.length} pairs loaded</span>` : '<span class="muted">None loaded.</span>', false)}
    </div>

    <div class="card">
      <div class="card-head"><h3>Recruiter list</h3><span class="muted small">Changes save automatically.</span></div>
      ${n ? `<div class="table-wrap"><table>
        <thead><tr><th>Username</th><th>Name</th><th>Year</th><th>Wants to be with</th><th></th></tr></thead>
        <tbody>${rows}</tbody></table></div>` : `<div class="empty">Upload a recruiters CSV above, or add people one at a time below.</div>`}
      <div class="row" style="margin-top:12px">
        <input type="text" id="new-u" placeholder="username" style="width:130px">
        <input type="text" id="new-name" placeholder="Full name" style="width:180px">
        <select id="new-year">${yearOpts("")}</select>
        <button class="btn ghost" data-action="add-recruiter" ${engineState !== "ready" ? "disabled" : ""}>Add recruiter</button>
      </div>
    </div>

    <div class="card">
      <div class="card-head"><h3>Put together</h3><span class="muted small">These pairs are more likely to share a bump group. A strong preference, not a guarantee.</span></div>
      <div>${prefs || '<span class="muted small">No pairs yet.</span>'}</div>
      ${n > 1 ? `<div class="row" style="margin-top:10px">
        <select id="pref-a">${sepOpts}</select><span>and</span><select id="pref-b">${sepOpts}</select>
        <button class="btn ghost" data-action="add-pref">Add pair</button></div>` : ""}
      <p class="muted small" style="margin-top:8px">↔ = both asked for each other (counts double). → = only the first person asked.</p>
    </div>

    <div class="card">
      <div class="card-head"><h3>Keep apart</h3><span class="muted small">These pairs are never put in the same bump group.</span></div>
      <div>${seps || '<span class="muted small">No pairs yet.</span>'}</div>
      ${n > 1 ? `<div class="row" style="margin-top:10px">
        <select id="sep-a">${sepOpts}</select><span>and</span><select id="sep-b">${sepOpts}</select>
        <button class="btn ghost" data-action="add-sep">Add pair</button></div>` : ""}
    </div>
    ${n ? `<div class="row"><button class="btn" data-action="tab" data-tab="settings">Next: check settings →</button></div>` : ""}`;
}

// ---------- help tab ----------
// Plain HTML, so the wording is easy to change. Sections are linked from
// the list at the top by their id.
function renderHelp() {
  const sec = (id, title, body) => `<div class="card" id="help-${id}"><h3>${title}</h3>${body}</div>`;
  return `<div class="help">
    <div class="intro">
      <h2>Help &amp; how it works</h2>
      <p class="muted">Everything you need to run recruitment scheduling, one round at a time.</p>
    </div>
    <div class="card"><div class="toc">
      <a href="#help-start">Quick start</a><a href="#help-files">Preparing your files</a>
      <a href="#help-decide">How the schedule is decided</a><a href="#help-settings">Settings explained</a>
      <a href="#help-during">During recruitment</a><a href="#help-saving">Saving your work</a>
      <a href="#help-trouble">Troubleshooting</a>
    </div></div>

    ${sec("start", "Quick start", `<ol>
      <li><b>Recruiters tab:</b> upload your recruiter list (and, if you have them, upload any bump group pairing preferences).</li>
      <li><b>Settings tab:</b> check the workload weights per class. In addition, there are shift and break caps. The defaults are a good start.</li>
      <li><b>Add a round:</b> name it, set the bump group size, floaters(alternates), number of parties, where Day 2 starts, and the number of PNMs per party.</li>
      <li><b>Upload Recruiter availability</b> for that round. Use <b>Download template</b> to get a sheet with everyone's names already filled in. A "1" indicates availibility and a "0" means unavailible.</li>
      <li><b>Generate</b>, look it over, mark no-shows after each party, then <b>Finalize</b>. Repeat for the next round.</li>
    </ol>`)}

    ${sec("files", "Preparing your files", `<p>All uploads are CSV files. In Excel or Google Sheets use <b>File → Save as / Download → CSV</b>. Every upload screen has a <b>Download template</b> link.</p>
      <table><thead><tr><th>File</th><th>Columns</th><th>Notes</th></tr></thead><tbody>
        <tr><td>Recruiters</td><td><code>username</code>, <code>name</code>, <code>year</code></td><td>Year must match a year in Settings (e.g. "Sophomore"). Usernames must be unique.</td></tr>
        <tr><td>Partner requests</td><td><code>username</code>, then any number of requested usernames</td><td>Optional. You can also add pairs on the Recruiters tab.</td></tr>
        <tr><td>Keep apart</td><td>Usernames on each row (e.g. <code>username1</code>, <code>username2</code>)</td><td>Optional. These people are never put in the same bump group.</td></tr>
        <tr><td>Availability</td><td><code>username</code>, then one column per party, in order</td><td>1 / yes = available, 0 / no / x = not. Blank counts as available. A <code>name</code> column is fine too. Anyone missing is treated as available.</td></tr>
      </tbody></table>
      <p class="muted small">If something in a file can't be read, nothing is changed and you'll see a list of problems with row numbers, matching the row numbers in your spreadsheet.</p>`)}

    ${sec("decide", "How the schedule is decided", `<p>For each round, in this order of importance:</p>
      <ol>
        <li><b>Rules that are never broken:</b> availability, keep-apart pairs, round max, minimum break and most parties in a row. (The one exception, if you allow it in Settings: bending a break rule as a last resort to complete a bump group. It's always listed if it happens.)</li>
        <li><b>Fill every bump group.</b> PNMs per party are rounded up to full groups.</li>
        <li><b>Fill floater spots.</b></li>
        <li><b>Fair workload.</b> Each person gets a target based on their year's workload weight and their availability, shown in the workload table.</li>
        <li><b>Shifts worth getting ready for.</b> One solid block per day rather than scattered parties.</li>
        <li><b>Bump groups:</b> keep previous partners together, honour put-together pairs, slightly prefer the same year. Positions within a group (A, B, C…) rotate every few parties so nobody is always in the same spot.</li>
      </ol>
      <p>Before each round, the scheduler counts what everyone actually worked in finalized rounds (no-shows don't count), so people who worked less earlier can catch up.</p>`)}

    ${sec("settings", "Settings explained", `<dl>
      <dt>Workload weight</dt><dd>How much each year works compared with the others. 1.0 vs 0.55 means a senior gets about 55% as many parties as a sophomore.</dd>
      <dt>Round max</dt><dd>Optional hard cap on parties per round for that year. Blank = no cap.</dd>
      <dt>Catch up across rounds</dt><dd>Give more parties later to people who worked less than their share earlier.</dd>
      <dt>How strictly to balance workload</dt><dd>Loose fills floater spots more readily; Strict keeps everyone closer to their share.</dd>
      <dt>Minimum break</dt><dd>If someone sits out in the middle of a day, the break lasts at least this many parties. Overnight always counts as a full break.</dd>
      <dt>Most parties in a row</dt><dd>Limit on back-to-back parties. Resets each day.</dd>
      <dt>Make shifts worth getting ready for</dt><dd>Prefer one solid block per day, and a day off over a lone party. Gentle keeps workloads fair; Strong pushes harder for good shifts.</dd>
      <dt>Shortest worthwhile shift</dt><dd>Shifts shorter than this are marked "short" in the workload table.</dd>
      <dt>Switch bump group position every</dt><dd>How many parties someone keeps the same letter (A, B, C…) before moving to a different one. Over the season, everyone gets a fair mix of positions. 0 keeps people in the same position.</dd>
      <dt>Floaters</dt><dd>Extra recruiters at a party who aren't in a bump group and step in for no-shows. They count as working.</dd>
    </dl>`)}

    ${sec("during", "During recruitment", `<ul>
      <li><b>Read the "Heads up" box</b> after generating. If parties are short, the first note says which limit is responsible.</li>
      <li><b>Try another version</b> gives a different schedule with the same settings. Changing a setting marks a schedule out of date until you regenerate.</li>
      <li><b>Click a name</b> on the schedule to mark a no-show. Click again to undo.</li>
      <li><b>Click a name</b> in the workload table to highlight that person on the schedule.</li>
      <li><b>Finalize</b> once the round is over and no-shows are marked. The next round builds on it. <b>Reopen</b> if you need to fix something; later rounds will need regenerating.</li>
      <li><b>Download Excel</b> gives every round plus a recruiter summary, ready to share or print.</li>
    </ul>`)}

    ${sec("saving", "Saving your work", `<ul>
      <li>Everything saves automatically in <b>this browser on this computer</b>. Nothing is uploaded anywhere.</li>
      <li><b>Download save file</b> after each finalized round. It's your backup, and how you move to another computer or hand off to next year's chair (<b>Open save file</b>).</li>
      <li>Clearing your browser's data, or using a private window, will lose anything you haven't saved to a file.</li>
    </ul>`)}

    ${sec("trouble", "Troubleshooting", `<dl>
      <dt>"Scheduler failed to load" or it's stuck on "Starting scheduler…"</dt><dd>The first visit downloads the scheduling engine (about 10 MB), so it needs internet. Check your connection and refresh.</dd>
      <dt>Parties come up short</dt><dd>Read the first note in the Heads up box. The usual fixes: clear or raise Round max, lower floaters, check the bump group size and PNM counts, or collect more availability.</dd>
      <dt>My upload was rejected</dt><dd>Nothing was changed. Fix the rows listed (the row numbers match your spreadsheet) and upload again.</dd>
      <dt>Someone dropped out</dt><dd>Remove them on the Recruiters tab and regenerate the current round. If the round is already finalized, reopen it first.</dd>
      <dt>I changed something and the schedule didn't change</dt><dd>Click <b>Regenerate</b>. Schedules only change when you generate them.</dd>
      <dt>I lost my work</dt><dd>Use <b>Open save file</b> with your most recent save file.</dd>
    </dl>`)}
  </div>`;
}

// ---------- settings tab ----------
function renderSettings() {
  if (!DEFAULTS) return `<div class="card empty"><span class="spinner"></span> Loading settings…</div>`;
  const s = state.settings;
  const years = s.years.map((y, i) => `
    <tr>
      <td><input type="text" value="${esc(y.name)}" data-yfield="name" data-i="${i}"></td>
      <td><input type="number" step="0.05" min="0" value="${esc(y.weight)}" data-yfield="weight" data-i="${i}"></td>
      <td><input type="number" step="1" min="0" value="${y.round_max ?? ""}" placeholder="none" data-yfield="round_max" data-i="${i}"></td>
      <td><button class="linkbtn danger-text small" data-action="del-year" data-i="${i}">Remove</button></td>
    </tr>`).join("");
  const top = Math.max(...s.years.map((y) => Number(y.weight) || 0), 0.0001);
  const example = s.years.map((y) => `${esc(y.name)} ${Math.round(((Number(y.weight) || 0) / top) * 10 * 10) / 10}`).join(" · ");
  const num = (key, min = 0, step = 1) => `<input type="number" min="${min}" step="${step}" value="${esc(s[key])}" data-field="${key}" data-type="number">`;
  const chk = (key) => `<input type="checkbox" ${s[key] ? "checked" : ""} data-field="${key}" data-type="bool">`;

  return `
    <div class="intro">
      <h2>Settings</h2>
      <p class="muted">These apply to every round. Changing them marks any un-finalized schedule as out of date so you can regenerate and compare.</p>
    </div>

    <div class="card">
      <div class="card-head"><h3>Workload by class year</h3></div>
      <p class="muted small"><b>Workload weight</b> is how much each year works compared with the others. The scheduler splits each round's spots in these proportions, adjusted for who's available.
      <b>Round max</b> is an optional hard limit on how many parties someone in that year works in any one round. Leave it blank for no limit.</p>
      <div class="table-wrap" style="max-height:none;margin-top:8px"><table>
        <thead><tr><th>Year</th><th>Workload weight</th><th>Round max</th><th></th></tr></thead>
        <tbody>${years}</tbody></table></div>
      <div class="row" style="margin-top:10px">
        <button class="btn ghost small" data-action="add-year">+ Add year</button>
        <span class="muted small">For every 10 parties the busiest year works: ${example}</span>
      </div>
      <label class="check" style="margin-top:12px">${chk("catch_up")}
        <span><b>Let people catch up across rounds.</b> <span class="muted">If someone worked less than their share earlier (for example they were unavailable), give them more in later rounds.</span></span></label>
      <label class="field" style="margin-top:12px;max-width:520px"><span>How strictly to balance workload</span>
        <select data-field="fairness" data-type="str">
          ${[["low", "Loose: fill floater spots first, even if some people go over their share"],
             ["normal", "Normal"],
             ["high", "Strict: keep everyone close to their share, even if a floater spot stays empty"]]
             .map(([v, t]) => `<option value="${v}" ${s.fairness === v ? "selected" : ""}>${t}</option>`).join("")}
        </select>
        Filling every bump group always comes first, whatever this is set to.</label>
    </div>

    <div class="card">
      <div class="card-head"><h3>Breaks</h3></div>
      <div class="row" style="gap:28px;align-items:flex-start">
        <label class="field"><span>Minimum break (parties)</span>${num("min_break")}
          If someone sits out in the middle of a day, the break lasts at least this many parties. Overnight always counts. 0 = no rule.</label>
        <label class="field"><span>Most parties in a row</span>${num("max_in_a_row")}
          Nobody works more than this many back-to-back. Resets each day. 0 = no limit.</label>
      </div>
      <label class="check" style="margin-top:12px">${chk("relax_breaks_for_groups")}
        <span><b>Last resort: bend a break rule to complete a bump group.</b> <span class="muted">Only if nobody else is available. Every time it happens it's listed on the round page.</span></span></label>
      <p class="muted small" style="margin-top:8px">Floaters count as working, so they follow these rules too and never cut into someone's break.</p>
    </div>

    <div class="card">
      <div class="card-head"><h3>Shifts</h3></div>
      <p class="muted small">A shift is a run of back-to-back parties someone works on one day (floating counts; floaters get ready too).
      This is a preference, not a rule: it gives way when it's the only way to staff a party or keep workloads fair.</p>
      <div class="row" style="gap:28px;align-items:flex-start;margin-top:8px">
        <label class="field" style="max-width:420px"><span>Make shifts worth getting ready for</span>
          <select data-field="shift_quality" data-type="str">
            ${[["off", "Off: don't consider shifts"],
               ["gentle", "Gentle: prefer solid blocks, but keep workloads fair"],
               ["strong", "Strong: prefer solid blocks, even if workloads get a bit less even"]]
               .map(([v, t]) => `<option value="${v}" ${s.shift_quality === v ? "selected" : ""}>${t}</option>`).join("")}
          </select>
          Prefers one solid block per day over scattered parties, and a day off over a lone party.</label>
        <label class="field"><span>Shortest worthwhile shift</span>${num("min_shift", 1)}
          Parties in a row that feel worth getting ready for. Shorter shifts are marked on the round page.</label>
      </div>
    </div>

    <div class="card">
      <div class="card-head"><h3>Floaters &amp; bump groups</h3></div>
      <div class="row" style="gap:28px;align-items:flex-start">
        <label class="field"><span>Floaters per party (new rounds)</span>${num("default_floaters")}
          Extra recruiters at each party who step in for no-shows. You can change this per round.</label>
        <label class="field"><span>Keep partners together</span>${num("keep_partners", 0, 0.5)}How much to reuse previous bump group partners.</label>
        <label class="field"><span>Honor partner requests</span>${num("honor_requests", 0, 0.5)}</label>
        <label class="field"><span>Prefer same year</span>${num("same_year", 0, 0.5)}</label>
        <label class="field"><span>Switch bump group position every</span>${num("rotate_positions")}
          Parties before someone moves to a different letter (A, B, C…). 0 = keep the same position.</label>
      </div>
    </div>
    <div class="row"><button class="btn ghost" data-action="reset-settings">Reset settings to defaults</button>
      <button class="btn" data-action="${state.rounds.length ? "tab" : "add-round"}" data-tab="round:0">${state.rounds.length ? "Go to rounds →" : "Next: add your first round →"}</button></div>`;
}

// ---------- round tab ----------
function renderRound(i) {
  const r = state.rounds[i];
  const final = r.status === "final";
  const P = r.pnm_counts.length;
  const prevNotFinal = state.rounds.slice(0, i).find((x) => x.status !== "final");
  const lock = final ? "disabled" : "";
  const g = Number(r.group_size) || 1;
  const needed = r.pnm_counts.map((c) => Math.ceil((Number(c) || 0) / g) * g);
  const days = daysOf(r);
  const md = multiDay(days);
  const day2Start = days.findIndex((d) => d > 1); // -1 = everything on one day

  const pnmInputs = r.pnm_counts.map((c, p) => `
    <label class="field ${p && days[p] !== days[p - 1] ? "new-day" : ""}"><span>Party ${p + 1}${md ? ` <span class="muted small">· Day ${days[p]}</span>` : ""}</span>
      <input type="number" min="0" value="${esc(c)}" data-pnm="${p}" ${lock}>
      <span class="muted small">${needed[p]} + ${r.floaters} floater${r.floaters == 1 ? "" : "s"}</span></label>`).join("");

  const availCount = Object.keys(r.availability || {}).length;
  const availMismatch = r.availability_parties && r.availability_parties !== P;
  const availStatus = availCount
    ? `<span class="pill final">Loaded for ${availCount} of ${state.recruiters.length}</span> <span class="muted small">${esc(r.availability_file || "")}</span>`
    : `<span class="muted">Not uploaded yet: everyone is treated as available.</span>`;

  let actions = "";
  const busy = ui.busy;
  const spin = (what, label) => (busy === what ? `<span class="spinner"></span> Working…` : label);
  if (!final) {
    actions += `<button class="btn" data-action="generate" data-i="${i}" ${busy || prevNotFinal || engineState !== "ready" || !state.recruiters.length ? "disabled" : ""}>
      ${spin("generate", r.result ? "Regenerate" : "Generate schedule")}</button>`;
    if (r.result) actions += `<button class="btn ghost" data-action="another" data-i="${i}" ${busy || prevNotFinal ? "disabled" : ""}>${spin("another", "Try another version")}</button>
      <button class="btn good" data-action="finalize" data-i="${i}" ${busy || r.stale ? "disabled" : ""}>Finalize round</button>`;
  } else {
    actions += `<button class="btn ghost" data-action="reopen" data-i="${i}">Reopen round</button>`;
  }
  if (r.result) actions += `<button class="btn ghost" data-action="export" ${busy ? "disabled" : ""}>${spin("export", "Download Excel")}</button>`;

  let notes = "";
  if (prevNotFinal) notes += `<div class="msg info">Finalize <b>${esc(prevNotFinal.name)}</b> first. Each round uses who actually worked the rounds before it.</div>`;
  if (!state.recruiters.length) notes += `<div class="msg info">Add recruiters on the Recruiters tab first.</div>`;
  if (r.stale) notes += `<div class="msg warn">Something changed since this schedule was made. Regenerate before finalizing.</div>`;
  if (final) notes += `<div class="msg ok">Finalized. Later rounds build on who worked here. Reopen it if you need to change something.</div>`;
  else if (r.result) notes += `<p class="muted small">After each party, <b>click a name to mark a no-show</b> so season totals stay accurate. Then finalize the round before generating the next one.</p>`;

  return `
    <div class="intro row" style="justify-content:space-between">
      <div><h2>${esc(r.name)}</h2>
      <p class="muted">Round ${i + 1} of ${state.rounds.length}</p></div>
      ${i === state.rounds.length - 1 ? `<button class="linkbtn danger-text small" data-action="delete-round" data-i="${i}">Delete this round</button>` : ""}
    </div>

    <div class="card">
      <div class="card-head"><h3>Round setup</h3>${final ? '<span class="muted small">Locked (finalized)</span>' : ""}</div>
      <div class="row" style="gap:20px;align-items:flex-end">
        <label class="field"><span>Round name</span><input type="text" value="${esc(r.name)}" data-round="name" ${lock}></label>
        <label class="field"><span>Bump group size</span><input type="number" min="1" max="10" value="${esc(r.group_size)}" data-round="group_size" ${lock}></label>
        <label class="field"><span>Floaters per party</span><input type="number" min="0" value="${esc(r.floaters)}" data-round="floaters" ${lock}></label>
        <label class="field"><span>Number of parties</span><input type="number" min="1" max="30" value="${P}" data-round="num_parties" ${lock}></label>
        <label class="field"><span>Day 2 starts at</span>
          <select data-round="day2_start" ${lock}>
            <option value="-1" ${day2Start < 0 ? "selected" : ""}>No Day 2 (one day)</option>
            ${Array.from({ length: Math.max(0, P - 1) }, (_, k) => k + 1).map((p) =>
              `<option value="${p}" ${day2Start === p ? "selected" : ""}>Party ${p + 1}</option>`).join("")}
          </select></label>
      </div>
      <h3 style="margin-top:16px">Parties</h3>
      <p class="muted small">Enter each party's PNM count. Recruiters needed is the PNM count rounded up to full bump groups, plus floaters.
      ${md ? 'Break rules start fresh on Day 2: overnight always counts as a full break, and "most parties in a row" resets.' : ""}</p>
      <div class="row" style="gap:12px;margin-top:6px;align-items:flex-start">${pnmInputs}</div>
    </div>

    <div class="card">
      <div class="card-head"><h3>Availability</h3>
        <button class="linkbtn small" data-action="toggle-grid" data-i="${i}">${ui.showGrid[i] ? "Hide grid" : "View / edit as a grid"}</button></div>
      <p class="muted small">CSV with a <b>username</b> column and one column per party in order: 1 = available, 0 = not. Get a pre-filled template with everyone's names.</p>
      <div class="row" style="margin-top:8px">
        <label class="btn ghost file-btn ${final || !state.recruiters.length ? "disabled" : ""}">Upload availability CSV
          <input type="file" accept=".csv,text/csv" data-upload="availability" data-i="${i}" hidden ${final || !state.recruiters.length ? "disabled" : ""}></label>
        <button class="linkbtn small" data-action="avail-template" data-i="${i}">Download template</button>
        <span>${availStatus}</span>
      </div>
      ${availMismatch ? `<div class="msg warn">The availability file had ${r.availability_parties} parties but this round now has ${P}. Re-upload it, or check the grid.</div>` : ""}
      ${noteHtml("availability:" + i)}
      ${ui.showGrid[i] ? availabilityGrid(i) : ""}
    </div>

    <div class="card">
      <div class="row">${actions}</div>
      ${notes}
    </div>

    ${r.result ? renderResult(i) : ""}`;
}

function availabilityGrid(i) {
  const r = state.rounds[i];
  const P = r.pnm_counts.length;
  const final = r.status === "final";
  const days = daysOf(r);
  const md = multiDay(days);
  const head = Array.from({ length: P }, (_, p) => `<th class="num" title="${md ? `Day ${days[p]}` : ""}">${md ? `D${days[p]} ` : ""}P${p + 1}</th>`).join("");
  const rows = state.recruiters.map((rec) => {
    const a = (r.availability || {})[rec.username] || [];
    const cells = Array.from({ length: P }, (_, p) => {
      const on = a[p] === undefined ? true : !!Number(a[p]);
      return `<td class="cell ${on ? "on" : "off"}" ${final ? "" : `data-action="avail-cell" data-i="${i}" data-u="${esc(rec.username)}" data-p="${p}"`}>${on ? "✓" : "✕"}</td>`;
    }).join("");
    const count = Array.from({ length: P }, (_, p) => (a[p] === undefined ? 1 : Number(a[p]))).reduce((x, y) => x + y, 0);
    return `<tr><td>${esc(rec.name)}</td><td class="muted small">${esc(rec.year)}</td>${cells}<td class="num muted">${count}/${P}</td></tr>`;
  }).join("");
  return `<p class="muted small" style="margin-top:12px">${final ? "" : "Click a cell to switch it."}</p>
    <div class="table-wrap avail ${final ? "locked" : ""}"><table><thead><tr><th>Name</th><th>Year</th>${head}<th class="num">Free</th></tr></thead><tbody>${rows}</tbody></table></div>`;
}

function renderResult(i) {
  const r = state.rounds[i];
  const res = r.result;
  const sm = ui.summaries[i];
  const editable = r.status !== "final";
  const warnings = res.warnings || [];
  const showDays = multiDay(res.parties.map((p) => p.day || 1));

  const board = res.parties.map((party) => {
    const gone = new Set(party.noshows || []);
    const grouped = party.groups.reduce((a, g) => a + g.length, 0);
    const ps = sm && sm.parties[party.num - 1];
    const person = (u, slot) => `<button class="person ${gone.has(u) ? "noshow" : ""} ${ui.highlight === u ? "hl" : ""} ${editable ? "" : "locked"}"
        ${editable ? `data-action="noshow" data-i="${i}" data-p="${party.num - 1}" data-u="${esc(u)}" title="Click to mark ${gone.has(u) ? "as here" : "as a no-show"}"` : ""}>
        <span class="slot">${slot}</span>${esc(nameOf(u))}</button>`;
    const groups = party.groups.map((g) => `<div class="group">${g.map((u, k) => person(u, String.fromCharCode(65 + k))).join("")}</div>`).join("");
    const short = party.needed - grouped;
    const pd = party.day || 1;
    const prevDay = party.num > 1 ? (res.parties[party.num - 2].day || 1) : pd;
    return `<div class="party-col ${party.num > 1 && pd !== prevDay ? "new-day" : ""}">
      <h4>Party ${party.num}${showDays ? ` <span class="pill draft">Day ${pd}</span>` : ""}</h4>
      <div class="meta">${party.pnm} PNMs · ${party.groups.length} groups${ps && ps.kept_groups !== null ? ` · ${ps.kept_groups} kept from last party` : ""}</div>
      ${groups}
      ${short > 0 ? `<div class="shortfall">Short ${short} recruiter${short === 1 ? "" : "s"}</div>` : ""}
      ${party.floaters.length ? `<div class="floaters"><div class="label">FLOATERS</div>${party.floaters.map((u) => person(u, "")).join("")}</div>` : ""}
    </div>`;
  }).join("");

  let stats = "", table = `<div class="empty"><span class="spinner"></span> Working out workload…</div>`;
  if (sm) {
    const ppl = sm.people;
    const over = ppl.filter((p) => p.flag === "over").length;
    const under = ppl.filter((p) => p.flag === "under").length;
    const filled = sm.parties.reduce((a, p) => a + Math.min(p.grouped, p.needed), 0);
    const need = sm.parties.reduce((a, p) => a + p.needed, 0);
    const fl = sm.parties.reduce((a, p) => a + p.floaters, 0);
    const flw = sm.parties.reduce((a, p) => a + p.floaters_wanted, 0);
    const kept = sm.parties.filter((p) => p.kept_groups !== null);
    const keptPct = kept.length ? Math.round(100 * kept.reduce((a, p) => a + p.kept_groups, 0) / Math.max(1, kept.reduce((a, p) => a + p.groups, 0))) : null;
    const noshows = sm.parties.reduce((a, p) => a + p.noshows, 0);
    const shortPeople = ppl.filter((p) => p.short_shifts > 0).length;
    stats = `<div class="stats">
      <div class="stat"><b>${filled}/${need}</b><span>bump group spots filled</span></div>
      <div class="stat"><b>${fl}/${flw}</b><span>floater spots filled</span></div>
      <div class="stat"><b>${over + under}</b><span>people off target (${over} over, ${under} under)</span></div>
      <div class="stat"><b>${keptPct === null ? "–" : keptPct + "%"}</b><span>groups that kept a partner from the previous party</span></div>
      <div class="stat"><b>${shortPeople}</b><span>people with a short shift</span></div>
      <div class="stat"><b>${noshows}</b><span>no-shows marked</span></div>
    </div>`;
    table = workloadTable(i, sm);
  }

  return `
    ${warnings.length ? `<div class="msg warn"><b>Heads up (${warnings.length})</b><ul>${warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul></div>` : ""}
    <div class="card">
      <div class="card-head"><h3>Schedule</h3><span class="muted small">${editable ? "Click a name to mark a no-show." : ""}</span></div>
      ${stats}
      <div class="board">${board}</div>
    </div>
    <div class="card">
      <div class="card-head"><h3>Workload &amp; breaks</h3>
        <div class="legend">
          <span>${patternHtml("G")} bump group</span><span>${patternHtml("F")} floater</span>
          <span>${patternHtml(".")} off</span><span>${patternHtml("x")} unavailable</span><span>${patternHtml("N")} no-show</span>
        </div></div>
      <p class="muted small">Target is each person's fair share this round from the workload weights. Rows are highlighted when someone is a full party or more over (red) or under (yellow) their target. Click a name to find them on the schedule.</p>
      ${table}
    </div>`;
}

function workloadTable(i, sm) {
  const yrs = yearNames();
  let ppl = sm.people.slice();
  if (ui.yearFilter) ppl = ppl.filter((p) => p.year === ui.yearFilter);
  if (ui.flaggedOnly) ppl = ppl.filter((p) => p.flag);
  const { key, dir } = ui.sort;
  const val = (p) => key === "year" ? (yrs.indexOf(p.year) * 1000 + 0) : key === "diff" ? p.worked - p.target : p[key];
  ppl.sort((a, b) => {
    const x = val(a), y = val(b);
    const c = typeof x === "string" ? x.localeCompare(y) : x - y;
    return (c || a.name.localeCompare(b.name)) * dir;
  });
  const th = (k, label, cls = "") => `<th class="sortable ${cls}" data-action="sort" data-key="${k}">${label}${key === k ? (dir > 0 ? " ▲" : " ▼") : ""}</th>`;
  const rows = ppl.map((p) => `
    <tr class="${p.flag ? "flag-" + p.flag : ""}">
      <td><button class="linkbtn" data-action="highlight" data-u="${esc(p.username)}">${esc(p.name)}</button></td>
      <td>${esc(p.year)}</td>
      <td class="num">${p.available}</td>
      <td class="num">${p.target}</td>
      <td class="num"><b>${p.worked}</b>${p.round_max != null ? `<span class="muted"> / ${p.round_max}</span>` : ""}</td>
      <td class="num">${p.floated || ""}</td>
      <td>${patternHtml(p.pattern, sm.days)}</td>
      <td class="num">${p.shifts}${p.short_shifts ? ` <span class="pill generated" title="Shorter than ${esc(state.settings.min_shift)} parties">${p.short_shifts} short</span>` : ""}</td>
      <td class="num">${p.longest_run}</td>
      <td class="small">${Object.entries(p.positions || {}).map(([k, v]) => `${esc(k)}${v > 1 ? `×${v}` : ""}`).join(" ")}</td>
      <td class="num">${p.season_total}</td>
      <td class="num">${p.new_partners}</td>
      <td class="small muted" title="${esc(p.partners.join(", "))}">${esc(p.partners.slice(0, 4).join(", "))}${p.partners.length > 4 ? "…" : ""}</td>
    </tr>`).join("");
  return `
    <div class="row" style="margin-bottom:8px">
      <select data-action-change="year-filter"><option value="">All years</option>${yrs.map((y) => `<option ${ui.yearFilter === y ? "selected" : ""}>${esc(y)}</option>`).join("")}</select>
      <label class="check"><input type="checkbox" data-action-change="flagged-only" ${ui.flaggedOnly ? "checked" : ""}> Only show people off target</label>
      <span class="muted small">${ppl.length} shown</span>
    </div>
    <div class="table-wrap"><table>
      <thead><tr>${th("name", "Name")}${th("year", "Year")}${th("available", "Available", "num")}${th("target", "Target", "num")}${th("worked", "Worked", "num")}${th("floated", "Floater", "num")}<th>Parties</th>${th("short_shifts", "Shifts", "num")}${th("longest_run", "Most in a row", "num")}<th title="Bump group positions held this round">Positions</th>${th("season_total", "Season total", "num")}${th("new_partners", "New partners", "num")}<th>Partners this round</th></tr></thead>
      <tbody>${rows}</tbody></table></div>`;
}

async function ensureSummary(i) {
  const r = state.rounds[i];
  if (!r.result || ui.summaries[i] || ensureSummary.busy === i || engineState !== "ready") return;
  ensureSummary.busy = i;
  try {
    const out = await py("summarize", JSON.stringify(state), i);
    ui.summaries[i] = out.summary;
  } catch (e) {
    toast("Couldn't summarize: " + e.message);
  } finally {
    ensureSummary.busy = null;
  }
  if (ui.tab === `round:${i}`) render();
}

// ------------------------------------------------------------------ actions
async function readFile(input) {
  const f = input.files && input.files[0];
  if (!f) return null;
  const text = await f.text();
  input.value = "";
  return { name: f.name, text };
}

function setNote(area, res, okText) {
  if (res.errors && res.errors.length) {
    ui.notes[area] = { kind: "err", text: "Nothing was changed. Fix these in your file and upload it again:", list: res.errors };
  } else if (res.warnings && res.warnings.length) {
    ui.notes[area] = { kind: "warn", text: okText + " A few things to check:", list: res.warnings };
  } else {
    ui.notes[area] = { kind: "ok", text: okText };
  }
}

async function handleUpload(input) {
  const kind = input.dataset.upload;
  const file = await readFile(input);
  if (!file) return;

  if (kind === "savefile") return openSaveFile(file.text);
  if (engineState !== "ready") return toast("The scheduler is still loading. Try again in a moment.");

  try {
    if (kind === "availability") {
      const i = Number(input.dataset.i);
      const r = state.rounds[i];
      const res = await py("parse_file", "availability", file.text, JSON.stringify(state), JSON.stringify({ num_parties: r.pnm_counts.length }));
      setNote("availability:" + i, res, `Loaded availability from ${file.name}.`);
      if (!res.errors.length) {
        r.availability = res.data;
        r.availability_file = file.name;
        r.availability_parties = r.pnm_counts.length;
        markStale(i);
      }
    } else if (kind === "recruiters") {
      if (state.rounds.some((r) => r.result) &&
          !confirm("Replace the recruiter list? Rounds you've already scheduled keep their results, but anyone missing from the new list is dropped from future rounds.")) return;
      const res = await py("parse_file", "recruiters", file.text, JSON.stringify(state));
      setNote("recruiters", res, `Loaded ${res.data.length} recruiters from ${file.name}.`);
      if (!res.errors.length) {
        state.recruiters = res.data;
        cleanupReferences();
        markStale();
      }
    } else {
      const res = await py("parse_file", kind, file.text, JSON.stringify(state));
      const label = kind === "preferences" ? "partner requests" : "keep-apart pairs";
      setNote(kind, res, `Loaded ${label} from ${file.name}.`);
      if (!res.errors.length) {
        if (kind === "preferences") state.preferences = res.data; else state.separations = res.data;
        markStale();
      }
    }
    save();
  } catch (e) {
    toast(e.message);
  }
  render();
}

/** Drop requests/separations/availability for people no longer on the list. */
function cleanupReferences() {
  const known = new Set(usernames());
  const prefs = {};
  for (const [u, list] of Object.entries(state.preferences || {})) {
    if (known.has(u)) prefs[u] = list.filter((v) => known.has(v));
  }
  state.preferences = prefs;
  state.separations = (state.separations || []).filter((p) => known.has(p[0]) && known.has(p[1]));
}

function openSaveFile(text) {
  let data;
  try { data = JSON.parse(text); } catch (e) { return toast("That file isn't a save file from this site."); }
  if (!data || !Array.isArray(data.recruiters) || !Array.isArray(data.rounds)) return toast("That file isn't a save file from this site.");
  if ((state.recruiters.length || state.rounds.length) && !confirm("Open this save file? It replaces what's on the page now. (Download a save file first if you want to keep it.)")) return;
  state = Object.assign(blankState(), data);
  if (DEFAULTS) state.settings = Object.assign(structuredClone(DEFAULTS), state.settings);
  ui.summaries = {};
  ui.notes = {};
  save();
  setTab("recruiters");
  toast("Save file opened.");
}

function addRound() {
  const names = ["Open House", "Philanthropy", "Sisterhood", "Preference"];
  const used = new Set(state.rounds.map((r) => r.name));
  const name = names.find((n) => !used.has(n)) || `Round ${state.rounds.length + 1}`;
  const prev = state.rounds[state.rounds.length - 1];
  const numParties = prev ? prev.pnm_counts.length : 6;
  state.rounds.push({
    name,
    group_size: prev ? prev.group_size : 2,
    floaters: Number(state.settings.default_floaters ?? 1),
    pnm_counts: Array(numParties).fill(0),
    // rounds usually run over two days: first half Day 1, second half Day 2
    party_days: Array.from({ length: numParties }, (_, p) => (p < Math.ceil(numParties / 2) ? 1 : 2)),
    availability: {},
    status: "draft",
    seed: 0,
    result: null,
  });
  save();
  setTab(`round:${state.rounds.length - 1}`);
}

async function generate(i, another) {
  const r = state.rounds[i];
  if (!r.pnm_counts.some((c) => Number(c) > 0)) return toast("Enter the number of PNMs for at least one party first.");
  if (!Object.keys(r.availability || {}).length &&
      !confirm("No availability has been uploaded for this round, so everyone will be treated as available for every party. Continue?")) return;
  ui.busy = another ? "another" : "generate";
  render();
  try {
    const seed = another ? (Number(r.seed) || 0) + 1 : Number(r.seed) || 0;
    const out = await py("generate", JSON.stringify(state), i, seed);
    r.result = out.result;
    r.seed = seed;
    r.status = "generated";
    r.stale = false;
    ui.summaries[i] = out.summary;
    save();
    toast(another ? "Here's another version." : "Schedule generated.");
  } catch (e) {
    toast("Couldn't generate: " + e.message.split("\n")[0]);
    console.error(e);
  }
  ui.busy = null;
  render();
}

async function exportExcel() {
  ui.busy = "export";
  render();
  try {
    const bytes = await engine.call("export_xlsx", JSON.stringify(state));
    download(`recruitment-schedule-${today()}.xlsx`, new Blob([bytes], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" }));
  } catch (e) {
    toast("Couldn't make the Excel file: " + e.message.split("\n")[0]);
  }
  ui.busy = null;
  render();
}

function template(kind, i) {
  const yrs = yearNames();
  if (kind === "recruiters") {
    const rows = state.recruiters.length ? state.recruiters.map((r) => [r.username, r.name, r.year])
      : [["jdoe", "Jane Doe", yrs[0] || "Sophomore"], ["asmith", "Amy Smith", yrs[1] || "Junior"]];
    return download("recruiters.csv", csv([["username", "name", "year"], ...rows]), "text/csv");
  }
  if (kind === "preferences") {
    const rows = state.recruiters.map((r) => [r.username, ...(state.preferences[r.username] || []), "", "", ""].slice(0, 4));
    return download("partner-requests.csv", csv([["username", "preference_1", "preference_2", "preference_3"], ...rows]), "text/csv");
  }
  if (kind === "separations") {
    return download("keep-apart.csv", csv([["username1", "username2"], ...(state.separations || [])]), "text/csv");
  }
  if (kind === "availability") {
    const r = state.rounds[i];
    const P = r.pnm_counts.length;
    const days = daysOf(r);
    const md = multiDay(days);
    const head = ["username", "name", ...Array.from({ length: P }, (_, p) => `Party ${p + 1}${md ? ` (Day ${days[p]})` : ""}`)];
    const rows = state.recruiters.map((rec) => {
      const a = (r.availability || {})[rec.username] || [];
      return [rec.username, rec.name, ...Array.from({ length: P }, (_, p) => (a[p] === undefined ? 1 : Number(a[p])))];
    });
    return download(`availability-${(r.name || "round").toLowerCase().replace(/\W+/g, "-")}.csv`, csv([head, ...rows]), "text/csv");
  }
}

const ACTIONS = {
  tab: (el) => setTab(el.dataset.tab),
  "add-round": () => addRound(),
  "save-file": () => download(`recruitment-season-${today()}.json`, JSON.stringify(state, null, 1), "application/json"),
  reset: () => {
    if (!confirm("Start over? This clears every recruiter, setting and round on this page. Download a save file first if you might want it back.")) return;
    state = blankState();
    if (DEFAULTS) state.settings = structuredClone(DEFAULTS);
    ui.summaries = {}; ui.notes = {};
    save(); setTab("recruiters");
  },
  template: (el) => template(el.dataset.kind),
  "avail-template": (el) => template("availability", Number(el.dataset.i)),
  "add-recruiter": () => {
    const u = document.getElementById("new-u").value.trim();
    const name = document.getElementById("new-name").value.trim();
    const year = document.getElementById("new-year").value;
    if (!u) return toast("Enter a username.");
    if (usernames().includes(u)) return toast(`'${u}' is already on the list.`);
    state.recruiters.push({ username: u, name: name || u, year });
    markStale(); save(); render();
  },
  "del-recruiter": (el) => {
    const u = el.dataset.u;
    if (!confirm(`Remove ${nameOf(u)} from the recruiter list?`)) return;
    state.recruiters = state.recruiters.filter((r) => r.username !== u);
    cleanupReferences(); markStale(); save(); render();
  },
  "add-sep": () => {
    const a = document.getElementById("sep-a").value, b = document.getElementById("sep-b").value;
    if (a === b) return toast("Pick two different people.");
    const pair = [a, b].sort();
    if (state.separations.some((p) => p[0] === pair[0] && p[1] === pair[1])) return toast("That pair is already listed.");
    state.separations.push(pair); markStale(); save(); render();
  },
  "add-pref": () => {
    const a = document.getElementById("pref-a").value, b = document.getElementById("pref-b").value;
    if (a === b) return toast("Pick two different people.");
    if (state.separations.some((p) => p.includes(a) && p.includes(b))) return toast("Those two are on the Keep apart list. Remove them from it first.");
    const both = (state.preferences[a] || []).includes(b) && (state.preferences[b] || []).includes(a);
    if (both) return toast("That pair is already listed.");
    for (const [x, y] of [[a, b], [b, a]]) {
      state.preferences[x] = [...new Set([...(state.preferences[x] || []), y])];
    }
    markStale(); save(); render();
  },
  "del-pref": (el) => {
    const { a, b } = el.dataset;
    for (const [x, y] of [[a, b], [b, a]]) {
      if (!state.preferences[x]) continue;
      state.preferences[x] = state.preferences[x].filter((v) => v !== y);
      if (!state.preferences[x].length) delete state.preferences[x];
    }
    markStale(); save(); render();
  },
  "del-sep": (el) => { state.separations.splice(Number(el.dataset.i), 1); markStale(); save(); render(); },
  "add-year": () => { state.settings.years.push({ name: "New year", weight: 0.5, round_max: null }); save(); render(); },
  "del-year": (el) => {
    const y = state.settings.years[Number(el.dataset.i)];
    const n = state.recruiters.filter((r) => r.year === y.name).length;
    if (n) return toast(`${n} recruiter(s) are ${y.name}s. Change their year first.`);
    state.settings.years.splice(Number(el.dataset.i), 1); markStale(); save(); render();
  },
  "reset-settings": () => {
    if (!confirm("Put every setting back to its default? (Your class year names are reset too.)")) return;
    const keepYears = state.settings.years;
    state.settings = structuredClone(DEFAULTS);
    const known = new Set(state.settings.years.map((y) => y.name));
    for (const y of keepYears) if (!known.has(y.name) && state.recruiters.some((r) => r.year === y.name)) state.settings.years.push(y);
    markStale(); save(); render();
  },
  "delete-round": (el) => {
    const i = Number(el.dataset.i);
    if (!confirm(`Delete ${state.rounds[i].name}? Its schedule and availability are removed.`)) return;
    state.rounds.splice(i, 1); delete ui.summaries[i]; save();
    setTab(i > 0 ? `round:${i - 1}` : "settings");
  },
  generate: (el) => generate(Number(el.dataset.i), false),
  another: (el) => generate(Number(el.dataset.i), true),
  finalize: (el) => {
    const i = Number(el.dataset.i), r = state.rounds[i];
    if (!confirm(`Finalize ${r.name}? Make sure no-shows are marked. The next round will build on who actually worked here.`)) return;
    r.status = "final"; save(); render();
    toast(`${r.name} finalized.`);
  },
  reopen: (el) => {
    const i = Number(el.dataset.i), r = state.rounds[i];
    const later = state.rounds.slice(i + 1).filter((x) => x.result);
    if (!confirm(later.length
      ? `Reopen ${r.name}? The ${later.length} round(s) after it depend on it, so they'll be marked out of date and un-finalized.`
      : `Reopen ${r.name} so you can change it?`)) return;
    r.status = "generated";
    state.rounds.slice(i + 1).forEach((x) => { if (x.result) { x.status = "generated"; x.stale = true; } });
    ui.summaries = {};
    save(); render();
  },
  export: () => exportExcel(),
  "toggle-grid": (el) => { const i = Number(el.dataset.i); ui.showGrid[i] = !ui.showGrid[i]; render(); },
  "avail-cell": (el) => {
    const r = state.rounds[Number(el.dataset.i)], u = el.dataset.u, p = Number(el.dataset.p);
    const P = r.pnm_counts.length;
    const a = (r.availability[u] || Array(P).fill(1)).slice(0, P);
    while (a.length < P) a.push(1);
    a[p] = a[p] ? 0 : 1;
    r.availability[u] = a;
    r.availability_parties = P;
    markStale(Number(el.dataset.i)); save(); render();
  },
  noshow: (el) => {
    const i = Number(el.dataset.i), p = Number(el.dataset.p), u = el.dataset.u;
    const party = state.rounds[i].result.parties[p];
    party.noshows = party.noshows || [];
    const k = party.noshows.indexOf(u);
    if (k >= 0) party.noshows.splice(k, 1); else party.noshows.push(u);
    ui.summaries[i] = null; save(); render();
  },
  sort: (el) => {
    const k = el.dataset.key;
    ui.sort = { key: k, dir: ui.sort.key === k ? -ui.sort.dir : 1 };
    render();
  },
  highlight: (el) => { ui.highlight = ui.highlight === el.dataset.u ? null : el.dataset.u; render(); },
};

document.addEventListener("click", (e) => {
  const el = e.target.closest("[data-action]");
  if (!el || el.disabled) return;
  const fn = ACTIONS[el.dataset.action];
  if (fn) { e.preventDefault(); fn(el); }
});

document.addEventListener("change", (e) => {
  const el = e.target;
  if (el.dataset.upload) return handleUpload(el);

  if (el.dataset.actionChange === "year-filter") { ui.yearFilter = el.value; return render(); }
  if (el.dataset.actionChange === "flagged-only") { ui.flaggedOnly = el.checked; return render(); }

  // global settings
  if (el.dataset.field) {
    const t = el.dataset.type;
    state.settings[el.dataset.field] = t === "bool" ? el.checked : t === "number" ? Math.max(0, Number(el.value) || 0) : el.value;
    markStale(); save(); return render();
  }
  // class years
  if (el.dataset.yfield) {
    const y = state.settings.years[Number(el.dataset.i)];
    const f = el.dataset.yfield;
    if (f === "name") {
      const name = el.value.trim();
      if (!name) return render();
      if (state.settings.years.some((o) => o !== y && o.name.toLowerCase() === name.toLowerCase())) { toast("There's already a year with that name."); return render(); }
      state.recruiters.forEach((r) => { if (r.year === y.name) r.year = name; });
      y.name = name;
    } else if (f === "weight") {
      y.weight = Math.max(0, Number(el.value) || 0);
    } else {
      y.round_max = el.value === "" ? null : Math.max(0, Math.round(Number(el.value) || 0));
      delete y.max; // old per-season cap from earlier versions
    }
    markStale(); save(); return render();
  }
  // recruiter table
  if (el.dataset.rfield) {
    const rec = state.recruiters.find((r) => r.username === el.dataset.u);
    if (!rec) return;
    if (el.dataset.rfield === "requests") {
      const list = el.value.split(/[,;\s]+/).map((s) => s.trim()).filter(Boolean);
      const bad = list.filter((u) => !usernames().includes(u) || u === rec.username);
      if (bad.length) { toast(`Not recognized: ${bad.join(", ")}. Use usernames.`); return render(); }
      if (list.length) state.preferences[rec.username] = [...new Set(list)]; else delete state.preferences[rec.username];
    } else {
      rec[el.dataset.rfield] = el.value.trim() || rec.username;
    }
    markStale(); save(); return render();
  }
  // round setup
  const i = ui.tab.startsWith("round:") ? Number(ui.tab.slice(6)) : null;
  if (i === null) return;
  const r = state.rounds[i];
  if (el.dataset.round === "day2_start") {
    // parties before the chosen one are Day 1, it and everything after are Day 2
    const start = Number(el.value);
    r.party_days = r.pnm_counts.map((_, p) => (start > 0 && p >= start ? 2 : 1));
  } else if (el.dataset.pnm !== undefined) {
    r.pnm_counts[Number(el.dataset.pnm)] = Math.max(0, Math.round(Number(el.value) || 0));
  } else if (el.dataset.round === "name") {
    r.name = el.value.trim() || r.name;
    save(); return render(); // renaming doesn't change the schedule
  } else if (el.dataset.round === "group_size") {
    r.group_size = Math.min(10, Math.max(1, Math.round(Number(el.value) || 1)));
  } else if (el.dataset.round === "floaters") {
    r.floaters = Math.max(0, Math.round(Number(el.value) || 0));
  } else if (el.dataset.round === "num_parties") {
    const P = Math.min(30, Math.max(1, Math.round(Number(el.value) || 1)));
    const days = daysOf(r);
    r.pnm_counts = r.pnm_counts.slice(0, P);
    while (r.pnm_counts.length < P) r.pnm_counts.push(0);
    r.party_days = days.slice(0, P);
    while (r.party_days.length < P) r.party_days.push(r.party_days[r.party_days.length - 1] || 1);
  } else {
    return;
  }
  markStale(i); save(); render();
});

// ------------------------------------------------------------------ start
document.getElementById("app-version").textContent = VERSION;
render();
engine.ready.then(async () => {
  try {
    DEFAULTS = (await py("default_settings")).settings;
    state.settings = Object.assign(structuredClone(DEFAULTS), state.settings || {});
    engineState = "ready";
    save();
  } catch (e) {
    engineState = "error"; engineError = e.message;
  }
  render();
}, (e) => {
  engineState = "error";
  engineError = e.message;
  render();
});
