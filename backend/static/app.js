"use strict";
/* GMT Procurement dashboard - vanilla JS, served by FastAPI at "/". API is same-origin under /api. */
const $ = (s, e = document) => e.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const tok = { get api() { return localStorage.gmt_api || ""; }, get legal() { return localStorage.gmt_legal || ""; } };
const STAGES = [["requirements", "Requirements"], ["vendor_discovery", "Vendor discovery"], ["evaluation", "Evaluation"], ["outreach", "Outreach"], ["monitoring", "Monitoring"], ["selection", "Selection"], ["contract", "Contract & legal"], ["closed", "Closed"]];
const TABS = ["Overview", "Chat", "Documents", "Requirements", "Vendors", "Outreach", "Responses", "Compare", "Contracts", "Audit"];
const MAIN = ["Overview", "Chat", "Vendors", "Compare", "Contracts"];
const LABEL = { Overview: "Next step", Compare: "Compare quotes", Contracts: "Contract", Responses: "Vendor replies", Audit: "History" };
const money = (n, c) => (n == null ? "n/a" : `${c || ""} ${Number(n).toLocaleString(undefined, { maximumFractionDigits: 0 })}`.trim());
const when = (s) => (s ? new Date(s).toLocaleString() : "");
const tone = (s) => ({ sent: "ok", approved: "ok", responded: "ok", selected: "ok", failed: "bad", rejected: "bad", draft: "warn", pending: "warn", candidate: "gray", high: "bad", medium: "warn", low: "gray" }[s] || "");
const badge = (t, c) => `<span class="badge ${c ?? tone(t)}">${esc(t)}</span>`;
const banner = (t, c = "info") => `<div class="banner ${c}">${t}</div>`;

const FIELD = { name: "Project name", manager_email: "Email", by: "Name", body: "Message" };
function niceError(d) {  // FastAPI validation lists -> one readable sentence
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((e) => { const f = FIELD[(e.loc || []).slice(-1)[0]] || "A field"; return e.type === "string_too_short" || e.type === "missing" ? `${f} is required.` : `${f}: ${e.msg}`; }).join(" ");
  return "Something went wrong, please try again.";
}
async function api(path, method = "GET", body, extra = {}) {
  const h = { ...extra };
  if (tok.api) h.Authorization = "Bearer " + tok.api;
  if (body !== undefined) h["Content-Type"] = "application/json";
  const r = await fetch("/api" + path, { method, headers: h, body: body !== undefined ? JSON.stringify(body) : undefined });
  if (!r.ok) {
    let m = r.statusText;
    try { const j = await r.json(); m = niceError(j.detail ?? j); } catch (e) {}
    const err = new Error(m); err.status = r.status; throw err;
  }
  return r.json();
}
async function upload(path, file, fields = {}) {
  const fd = new FormData(); fd.append("file", file);
  Object.entries(fields).forEach(([k, v]) => fd.append(k, v));
  const h = tok.api ? { Authorization: "Bearer " + tok.api } : {};
  const r = await fetch("/api" + path, { method: "POST", headers: h, body: fd });
  if (!r.ok) { let m = r.statusText; try { m = niceError((await r.json()).detail); } catch (e) {} throw new Error(m); }
  return r.json();
}

const ICON = {
  supplier: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 21V8l9-5 9 5v13"/><path d="M9 21v-6h6v6"/></svg>',
  mail: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/></svg>',
  inbox: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 13h5l1.5 3h5L16 13h5"/><path d="M5 5h14l2 8v6H3v-6z"/></svg>',
  mic: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>',
  chat: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12a8 8 0 0 1-11.7 7L4 20l1.1-4.6A8 8 0 1 1 21 12z"/></svg>',
};
const STEP_SHORT = ["Requirements", "Find suppliers", "Ranking", "Outreach", "Quotes", "Decision", "Contract", "Complete"];
const brandMark = (sub) => `<span class="logo" aria-hidden="true">GMT</span><div><strong>GMT Procurement</strong>${sub ? `<div class="small muted">${sub}</div>` : ""}</div>`;
const stageLabel = (st) => (STEPS.find((x) => x.stage === st) || {}).label || st;
const fmtDate = (d) => (d ? new Date(String(d).slice(0, 10) + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "");

const loginCard = (note) => `<div class="login"><div class="brand" style="margin-bottom:22px">${brandMark("Sourcing workspace")}</div>
  <div class="card"><h1>Sign in</h1><p class="muted" style="margin:0 0 16px">Enter the access token your administrator gave you to open the workspace.</p>
  ${note ? banner(esc(note), "warn") : ""}
  <label for="tok-in" class="small">Access token</label>
  <div class="row" style="margin-top:6px;flex-wrap:nowrap"><div class="pw"><input id="tok-in" type="password" autocomplete="current-password" placeholder="Paste your token" autofocus><button type="button" data-a="showTok">Show</button></div><button data-a="saveTok">Sign in</button></div>
  <p class="hint">Lost your token? Ask the person who runs this workspace for a new one.</p></div></div>`;

const S = { pid: null, page: null, tab: "Overview", msg: null, tmp: {}, busy: false, chatOpen: false };
const flash = (text, c = "info") => { const m = (S.msg = { text, c }); render(true); setTimeout(() => { if (S.msg === m) { S.msg = null; render(false); } }, 9000); };
const dropzone = (id, label) => `<div class="dz" data-drop="${id}"><strong>${label}</strong></div>`;
const val = (id) => ($("#" + id) ? $("#" + id).value : "");
const chk = (id) => !!($("#" + id) && $("#" + id).checked);

/* ------------------------------------------------------------------ routing */
const TAB = {};
const STEPS = [
  { stage: "requirements", label: "Understand what you need", sub: "Read your documents", tabs: ["Documents", "Requirements"] },
  { stage: "vendor_discovery", label: "Find suppliers", sub: "Your list or a search", tabs: ["Vendors"] },
  { stage: "evaluation", label: "Rank suppliers", sub: "Cost, delivery, reputation", tabs: ["Vendors"] },
  { stage: "outreach", label: "Contact suppliers", sub: "You approve every email", tabs: ["Review", "Outreach"] },
  { stage: "monitoring", label: "Collect quotes", sub: "Replies are watched for you", tabs: ["Responses", "Vendors"] },
  { stage: "selection", label: "You choose", sub: "Side-by-side comparison", tabs: ["Compare"] },
  { stage: "contract", label: "Contract & legal", sub: "Checked, then legal decides", tabs: ["Contracts", "Compare"] },
  { stage: "closed", label: "Done", sub: "Everything on record", tabs: ["Audit"] },
];
const TABLABEL = { Documents: "Documents", Requirements: "Requirements", Vendors: "Suppliers", Review: "Review & approve", Outreach: "Emails", Responses: "Replies", Compare: "Compare quotes", Contracts: "Contract", Audit: "History" };
const DRAWER_TABS = Object.keys(TABLABEL);

function route() {
  const m = location.hash.match(/^#\/p\/(\d+)/);
  S.pid = m ? Number(m[1]) : null;
  S.page = /^#\/suppliers/.test(location.hash) ? "suppliers" : /^#\/settings/.test(location.hash) ? "settings" : /^#\/help/.test(location.hash) ? "help" : null;
  const gm = (location.hash.match(/[?&]gmail=(\w+)/) || [])[1];
  S.msg = gm ? { text: gm === "ok" ? "Gmail connected. Suppliers will now be emailed from your own address." : gm === "cancelled" ? "Google sign-in was cancelled. Nothing was connected." : "Google sign-in did not complete. Please try again.", c: gm === "ok" ? "ok" : "warn" } : null; S.tmp = {}; S.drawer = null; S.guideKey = undefined; S.chatOpen = false;
  if (V.on) stopVoice();
  render(true);
}
window.addEventListener("hashchange", route);

/* ------------------------------------------------------------------ rendering */
let rendering = false, renderAgain = false;
// Typed-but-unsaved values, keyed by element id. force-renders after a save use the saved data instead (fields that were
// submitted are cleared by the caller), so this only protects the background refresh and partial edits.
function formState() {
  const st = {};
  document.querySelectorAll("#app input[id], #app textarea[id], #app select[id]").forEach((el) => {
    if (el.type === "file" || el.type === "password" && !el.value) return;
    st[el.id] = el.type === "checkbox" || el.type === "radio" ? el.checked : el.value;
  });
  const ae = document.activeElement;
  st.__focus = ae && ae.id ? [ae.id, ae.selectionStart, ae.selectionEnd] : null;
  st.__radios = [...document.querySelectorAll("#app input[type=radio]:checked")].map((r) => [r.name, r.value]);
  return st;
}
function restoreForm(st) {
  Object.entries(st).forEach(([id, v]) => {
    if (id.startsWith("__")) return;
    const el = document.getElementById(id); if (!el || el.type === "file") return;
    if (el.type === "checkbox" || el.type === "radio") el.checked = v; else if (v !== "" && !el.value) el.value = v;
  });
  (st.__radios || []).forEach(([n, v]) => { const r = document.querySelector(`#app input[type=radio][name="${n}"][value="${v}"]`); if (r) r.checked = true; });
  if (st.__focus) { const el = document.getElementById(st.__focus[0]); if (el) { el.focus(); try { el.setSelectionRange(st.__focus[1], st.__focus[2]); } catch (e) {} } }
}
async function render(force) {
  const ae = document.activeElement;
  if (!force && ae && /INPUT|TEXTAREA|SELECT/.test(ae.tagName)) return; // never clobber typing
  if (rendering) { if (force) renderAgain = true; return; }  // a click that arrives mid-refresh must not be swallowed
  rendering = true;
  const routeKey = location.hash;
  try {
    const html = S.pid ? await projectPage() : S.page === "suppliers" ? await suppliersPage() : S.page === "settings" ? await settingsPage() : S.page === "help" ? helpPage() : await homePage();
    if (location.hash !== routeKey) { renderAgain = true; return; }  // the user navigated while this page was loading: drop it
    if (!force && html === S.lastHtml) return;  // nothing changed: leave the page alone (no flicker, no replayed animations)
    const ae2 = document.activeElement;
    if (!force && ae2 && /INPUT|TEXTAREA|SELECT/.test(ae2.tagName)) return; // focus moved into a field while the page was loading
    const keep = formState();  // anything half-typed survives the redraw
    const sc = window.scrollY, ds = ($(".drawer-body") || {}).scrollTop || 0;
    const animKey = `${S.pid}|${S.drawer}|${S.popKey}`;
    const same = S.lastAnim === animKey; S.lastAnim = animKey; S.lastHtml = html;
    $("#app").className = "app" + (same ? " still" : "");  // entrance animations only the first time something appears
    $("#app").innerHTML = html;
    if (!force) restoreForm(keep);
    window.scrollTo(0, sc);
    const c = $(".chat"); if (c) c.scrollTop = c.scrollHeight;
    const db = $(".drawer-body"); if (db) db.scrollTop = ds;
    if (S.pid && S.guide) voiceAutoAdvance(S.guide);
  } catch (e) {
    $("#app").className = "app";
    $("#app").innerHTML = e.status === 401 ? loginCard(tok.api ? "That access token was not accepted. Please try again." : "")
      : `<div class="login"><div class="card"><h1>Something went wrong</h1><p class="muted">${esc(e.message)}</p><div class="row"><button data-a="retry">Try again</button><a href="#/">Back to all purchases</a></div></div></div>`;
  } finally { rendering = false; if (renderAgain) { renderAgain = false; render(true); } }
}
// Background refresh: slower and only while the tab is visible. Every refresh is several API calls, and each open tab used to
// do that every 5 seconds even when nobody was looking, which is what exhausted the database connections.
setInterval(() => { if (!document.hidden) render(false); }, 8000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) render(false); });

const todayCard = (rows) => {
  const hot = rows.filter((r) => r.urgency <= 3).slice(0, 6);
  if (!hot.length) return rows.length ? `<div class="card"><h3 style="margin:0">Needs your attention</h3><p class="small muted" style="margin:6px 0 0">Nothing needs your attention right now. Replies are being watched.</p></div>` : "";
  const why = (r) => [r.pending_approvals ? badge(`${r.pending_approvals} to approve`, "warn") : "", r.overdue ? badge(`deadline passed ${-r.days_left} day(s) ago`, "bad") : r.days_left != null && r.days_left <= 3 ? badge(r.days_left === 0 ? "due today" : `due in ${r.days_left} day(s)`, "warn") : "",
    r.chasers_due ? badge(`${r.chasers_due} supplier(s) gone quiet`, "gray") : ""].join(" ");
  return `<div class="card"><h3 style="margin:0 0 8px">Needs your attention <span class="muted small">(${hot.length})</span></h3>${hot.map((r) => `<div class="row" style="padding:8px 0;border-top:1px solid var(--line)"><div style="flex:1"><a href="#/p/${r.id}"><strong>${esc(r.name)}</strong></a> <span class="small muted">${esc(r.stage_label)}</span><div style="margin-top:3px">${why(r)}</div>${r.pending_titles.length ? `<div class="small muted">${esc(r.pending_titles[0])}</div>` : ""}</div>${r.chasers_due ? `<button class="ghost sm" data-a="chase" data-id="${r.id}">Draft chasers</button>` : ""}<a class="small" href="#/p/${r.id}">Open</a></div>`).join("")}</div>`;
};
const gbp = (n) => "£" + Math.round(n).toLocaleString();
const rowMenu = (p) => `<details class="menu"><summary aria-label="Actions for ${esc(p.name)}">Actions <span aria-hidden="true">▾</span></summary><div class="menu-list">
  <a href="#/p/${p.id}" style="padding:7px 10px;color:var(--ink)">Open</a>
  <button data-a="editProject" data-id="${p.id}" data-name="${esc(p.name)}">Rename</button>
  <button data-a="setDeadline" data-id="${p.id}" data-d="${p.rfq_deadline ? String(p.rfq_deadline).slice(0, 10) : ""}">Set quote deadline</button>
  <button data-a="setPackage" data-id="${p.id}" data-pkg="${esc(p.package || "")}">Change package</button>
  ${p.stage === "closed" ? "" : `<button data-a="completeProject" data-id="${p.id}">Mark as complete</button>`}<hr>
  <button class="dangerous" data-a="deleteProject" data-id="${p.id}" data-name="${esc(p.name)}">Delete…</button></div></details>`;
const appBar = (active) => `<header class="appbar"><div class="appbar-in"><a class="brand" href="#/" aria-label="GMT Procurement home">${brandMark("")}</a>
  <nav class="nav" aria-label="Main"><a href="#/" class="${active === "purchases" ? "on" : ""}">Purchases</a><a href="#/suppliers" class="${active === "suppliers" ? "on" : ""}">Suppliers</a><a href="#/settings" class="${active === "settings" ? "on" : ""}">Settings</a><a href="#/help" class="${active === "help" ? "on" : ""}">Help</a></nav>
  <span class="right"></span>${S.pid ? `<button class="ghost sm" data-a="toggleChat" aria-expanded="${S.chatOpen}">${ICON.chat} Assistant</button>` : ""}${micTop()}</div></header>`;
const pageHead = (title, sub, actions) => `<div class="phead"><div><h1>${title}</h1>${sub ? `<p class="sub">${sub}</p>` : ""}</div><div class="pactions">${actions || ""}</div></div>`;
const stepNo = (st) => Math.max(0, STEPS.findIndex((s) => s.stage === st)) + 1;
const stageCell = (p) => { const n = stepNo(p.stage); return `<div class="stage"><strong>${esc(STEP_SHORT[n - 1])}</strong><span class="small muted">Step ${n} of ${STEPS.length}</span></div><div class="progress" role="progressbar" aria-valuemin="0" aria-valuemax="${STEPS.length}" aria-valuenow="${n}" aria-label="Step ${n} of ${STEPS.length}"><div style="width:${Math.round((n / STEPS.length) * 100)}%"></div></div>`; };
const prow = (p, lot, master) => { const late = p.rfq_deadline && new Date(String(p.rfq_deadline).slice(0, 10)) < new Date(new Date().toDateString());
  return `<tr class="${lot ? "lot" : ""}"><td><a class="pname" href="#/p/${p.id}">${esc(p.name)}</a><div class="small muted">GMT-P${p.id}${master ? " · full specification" : ""}</div></td>
  <td>${stageCell(p)}</td><td class="small"><span class="clamp2" title="${esc(p.next_step || p.status)}">${esc(p.next_step || p.status)}</span></td>
  <td class="small nowrap">${p.rfq_deadline ? (late && p.stage !== "closed" ? badge("Overdue", "bad") + `<div class="small muted">${esc(fmtDate(p.rfq_deadline))}</div>` : esc(fmtDate(p.rfq_deadline))) : '<span class="muted">Not set</span>'}</td>
  <td class="num r">${p.best_price_gbp ? gbp(p.best_price_gbp) : '<span class="muted">No quote</span>'}</td>
  <td>${p.pending_approvals ? badge(p.pending_approvals + " to approve", "warn") : p.stage === "closed" ? badge("Complete", "ok") : '<span class="muted">None</span>'}</td><td class="r">${rowMenu(p)}</td></tr>`; };
const purchasesTable = (projects) => {
  const groups = {};
  projects.forEach((p) => (groups[p.package || ""] = groups[p.package || ""] || []).push(p));
  const names = Object.keys(groups).filter(Boolean).sort(), single = groups[""] || [];
  const head = '<colgroup><col style="width:24%"><col style="width:13%"><col style="width:23%"><col style="width:10%"><col style="width:10%"><col style="width:9%"><col style="width:11%"></colgroup><thead><tr><th>Purchase</th><th>Stage</th><th>Next step</th><th>Quotes due</th><th class="r">Best quote</th><th>Approvals</th><th></th></tr></thead>';
  const pkg = (name) => { const master = groups[name].find((l) => l.name === name && groups[name].length > 1), lots = groups[name].filter((l) => l !== master), priced = lots.filter((l) => l.best_price_gbp), total = priced.reduce((a, l) => a + l.best_price_gbp, 0);
    return `<tr class="grouphead"><td colspan="7"><div class="row"><strong>${esc(name)}</strong>${badge(lots.length + " lot" + (lots.length > 1 ? "s" : ""), "gray")}${master ? `<a class="small" href="#/p/${master.id}">Full specification</a>` : ""}
      <span class="small muted">${priced.length ? `Package total so far <strong>${gbp(total)}</strong> · ${priced.length} of ${lots.length} lots quoted` : "No lot has a quote yet"}</span><span class="right"></span><button class="ghost sm" data-a="addLot" data-pkg="${esc(name)}">Add a lot</button></div></td></tr>${lots.map((l) => prow(l, true)).join("")}`; };
  return `<div class="ptable"><table class="fixed">${head}<tbody>${names.map(pkg).join("")}${single.map((p) => prow(p, false)).join("")}</tbody></table></div>`;
};
const startCard = () => `<section class="card" id="start"><div class="card-h"><h2>Start a purchase</h2></div><p class="muted" style="margin:0 0 14px">Drop the technical specification and the requirements are read for you, or name the purchase and add documents later. You approve every email and every decision.</p>
    ${dropzone("start", "Drop the specification here (PDF, Word or Excel)")}
    <p class="muted small" style="text-align:center;margin:10px 0 6px">or</p>
    <div class="row" style="flex-wrap:nowrap"><input id="np-name" aria-label="Purchase name" style="flex:1" placeholder="Name of the purchase, e.g. Biomethane compressor package"><input id="np-pkg" aria-label="Package" style="width:220px" placeholder="Package (optional)" title="Group several lots of one big purchase"><button data-a="createProject">Create</button></div></section>`;

async function homePage() {
  const [projects, pipe] = await Promise.all([api("/projects"), api("/pipeline")]);
  const open = projects.filter((p) => p.stage !== "closed").length, need = projects.filter((p) => p.pending_approvals).length,
    quotes = pipe.reduce((a, r) => a + (r.responded || 0), 0), due = pipe.filter((r) => r.overdue || (r.days_left != null && r.days_left <= 7)).length;
  return `${appBar("purchases")}<main class="page">
  ${pageHead("Purchases", "Everything in progress, what needs you, and what has been quoted.", projects.length ? '<button data-a="newPurchase">New purchase</button>' : "")}
  ${S.msg ? banner(esc(S.msg.text), S.msg.c) : ""}
  ${projects.length ? `<div class="stats"><div class="stat"><div class="k">Open purchases</div><div class="v">${open}</div></div><div class="stat"><div class="k">Awaiting your approval</div><div class="v ${need ? "warn" : ""}">${need}</div></div>
    <div class="stat"><div class="k">Quotes received</div><div class="v">${quotes}</div></div><div class="stat"><div class="k">Due within 7 days or overdue</div><div class="v ${due ? "bad" : ""}">${due}</div></div></div>` : ""}
  ${!projects.length ? howStrip() : ""}
  ${!projects.length || S.tmp.newOpen ? startCard() : ""}
  ${todayCard(pipe)}
  ${projects.length ? `<section><div class="sec-h"><h2>All purchases</h2><span class="small muted">${projects.length} in total</span></div>${purchasesTable(projects)}</section>` : ""}
  </main>`;
}

const INTEG = { llm: ["AI models", "Reads specifications and quotes, drafts emails"], maton_platform: ["Google Drive and Sheets (Maton)", "Shared files and the activity log"], agentmail: ["Manager mailbox (AgentMail)", "Approvals and progress by email"],
  google_oauth: ["Sign in with Google", "Lets clients send outreach from their own Gmail"], google_search: ["Google search", "Supplier discovery"], google_maps: ["Google Maps", "Supplier locations"], apollo: ["Apollo", "Company and contact data"], nuextract: ["NuExtract", "Structured requirement reading"],
  uk_find_a_tender: ["UK Find a Tender", "Public contract awards"], reevol: ["Reevol", "UK supplier database"], companies_house: ["Companies House", "Company registry checks"] };

const HOW = [["Add the specification", "Drop in the technical document (PDF, Word, Excel or a photo). The requirements are read out for you."],
  ["Confirm the must-haves", "Tick what a supplier absolutely has to meet, such as certificates and hard limits. Everything else is negotiable."],
  ["Choose suppliers", "Upload your own list or let the system find them. Each is checked and scored."],
  ["Approve the emails", "Requests for quotation are drafted for you. Nothing is sent until you approve it."],
  ["Compare and decide", "Quotes are read and set side by side against your must-haves. You pick; a decision pack is ready to print."]];
const howStrip = () => `<section class="card how"><div class="card-h"><h2>How it works</h2><a class="small" href="#/help">Full guide and glossary</a></div><ol class="howlist">${HOW.map(([t, d], i) => `<li><span class="n">${i + 1}</span><div><strong>${t}</strong><div class="small muted">${d}</div></div></li>`).join("")}</ol></section>`;
const GLOSS = [["Must-have", "A requirement a supplier has to meet, for example a certificate or a hard limit. A supplier that misses one is marked as not meeting it."],
  ["Supplier checks", "Public information about a supplier (company status, track record, sanctions). Suppliers that cannot be verified are flagged for you."],
  ["Questionnaire", "Questions sent with the request for quotation. The answers decide whether a supplier meets each must-have."],
  ["Request for quotation (RFQ)", "The email asking a supplier for a price, delivery time and terms. You approve each one before it goes."],
  ["Approval", "A decision only you can make. The system drafts and recommends; it never sends or decides on its own."],
  ["Cost over time", "Price plus running and maintenance costs over the life of the item, not just the purchase price."],
  ["Package and lot", "A large purchase can be split into lots bought from different suppliers. A package groups the lots."],
  ["Competing quotes", "Whether the system may tell one supplier that other quotes exist. Prices and names are never shared either way."],
  ["Decision pack", "A printable summary of the recommendation, the comparison and what led to it. Ready to attach to an approval."]];
function helpPage() {
  return `${appBar("help")}<main class="page">${pageHead("Help", "How this workspace works, in plain terms.", "")}
  <div class="cols"><div class="main">${howStrip()}
    <section class="card"><div class="card-h"><h2>You stay in control</h2></div><ul class="plain"><li>Nothing is emailed to a supplier until you approve it.</li><li>Your budget and other suppliers' quotes are never shown to a supplier.</li><li>Every action is recorded, with who did it.</li><li>The assistant button (top right of a purchase) answers questions and takes instructions, by typing or by voice.</li></ul></section></div>
  <aside class="summary"><section class="card"><div class="card-h"><h2>Terms</h2></div><dl class="gloss">${GLOSS.map(([t, d]) => `<dt>${t}</dt><dd>${d}</dd>`).join("")}</dl></section></aside></div></main>`;
}

async function suppliersPage() {
  const approved = await api("/approved-suppliers");
  return `${appBar("suppliers")}<main class="page">
  ${pageHead("Approved suppliers", "GMT's own list. A supplier on it is flagged and counts as a known relationship when ranking.", "")}
  ${S.msg ? banner(esc(S.msg.text), S.msg.c) : ""}
  <div class="cols"><div class="main"><section><div class="sec-h"><h2>Approved list</h2><span class="small muted">${approved.length} supplier${approved.length === 1 ? "" : "s"}</span></div>
    <div class="ptable"><table class="fixed"><colgroup><col style="width:34%"><col style="width:26%"><col style="width:30%"><col style="width:10%"></colgroup><thead><tr><th>Supplier</th><th>Website</th><th>Notes</th><th></th></tr></thead><tbody>
    ${approved.length ? approved.map((a) => `<tr><td><strong>${esc(a.name)}</strong><div class="small muted">${esc(a.email || "")}</div></td><td class="small">${esc(a.domain || "")}</td><td class="small">${esc(a.notes || "")}</td><td class="r"><button class="ghost sm" data-a="approvedDel" data-id="${a.id}" aria-label="Remove ${esc(a.name)}">Remove</button></td></tr>`).join("") : '<tr><td colspan="4" class="empty-row">No approved suppliers yet. Add one or import a list.</td></tr>'}</tbody></table></div></section></div>
  <aside class="summary"><section class="card"><div class="card-h"><h2>Add a supplier</h2></div><div class="col"><input id="ap-name" aria-label="Company" placeholder="Company name"><input id="ap-web" aria-label="Website" placeholder="Website (optional)"><button data-a="approvedAdd">Add supplier</button></div></section>
    <section class="card"><div class="card-h"><h2>Import a list</h2></div><p class="small muted" style="margin:0 0 8px">CSV with the columns name, website, email, notes.</p>${dropzone("approved", "Drop the CSV here")}</section></aside></div></main>`;
}

async function settingsPage() {
  const health = await api("/health");
  const rows = Object.entries(health.integrations).map(([k, v]) => `<tr><td><strong>${esc((INTEG[k] || [k.replace(/_/g, " ")])[0])}</strong><div class="small muted">${esc((INTEG[k] || [, ""])[1])}</div></td><td>${badge(v ? "Connected" : "Not connected", v ? "ok" : "gray")}</td></tr>`).join("");
  return `${appBar("settings")}<main class="page">
  ${pageHead("Settings", "Connections to other systems and access to this workspace.", "")}
  ${S.msg ? banner(esc(S.msg.text), S.msg.c) : ""}
  <div class="cols"><div class="main"><section><div class="sec-h"><h2>Connections</h2><span class="small muted">${Object.values(health.integrations).filter(Boolean).length} of ${Object.keys(health.integrations).length} connected</span></div>
    <div class="ptable"><table class="fixed"><colgroup><col style="width:70%"><col style="width:30%"></colgroup><thead><tr><th>System</th><th>Status</th></tr></thead><tbody>${rows}</tbody></table></div></section></div>
  <aside class="summary"><section class="card"><div class="card-h"><h2>Access</h2></div><p class="small muted" style="margin:0 0 12px">Tokens are kept in this browser only. The legal token is used for legal approvals.</p><button class="ghost" data-a="tokens">Update access tokens</button></section>
    <section class="card"><div class="card-h"><h2>Safeguards</h2></div><dl class="kv"><dt>Procurement Act gate</dt><dd>${health.legal_act_gate ? "On" : "Off"}</dd><dt>Security checks</dt><dd>${health.security_ok ? "No critical findings" : "Needs attention"}</dd><dt>Mode</dt><dd>${health.dev_mode ? "Development" : "Production"}</dd></dl></section></aside></div></main>`;
}

const projActions = (p) => `<details class="menu"><summary>Actions <span aria-hidden="true">▾</span></summary><div class="menu-list">
  <button data-a="editProject" data-id="${p.id}" data-name="${esc(p.name)}">Rename</button>
  <button data-a="setDeadline" data-id="${p.id}" data-d="${p.rfq_deadline ? String(p.rfq_deadline).slice(0, 10) : ""}">Set quote deadline</button>
  <button data-a="setPackage" data-id="${p.id}" data-pkg="${esc(p.package || "")}">Change package</button>
  ${p.stage === "closed" ? "" : `<button data-a="completeProject" data-id="${p.id}">Mark as complete</button>`}<hr>
  <button class="dangerous" data-a="deleteProject" data-id="${p.id}" data-name="${esc(p.name)}">Delete…</button></div></details>`;
const TODO_SKIP = ["no_documents", "requirements_unconfirmed", "no_vendors"];
const TODO_TITLE = { manager_email_unverified: "Confirm your email", gmail_not_connected: "Connect the Gmail account suppliers will hear from", budget_unconfirmed: "Confirm the budget", competing_quotes_unconfigured: "Decide how competing quotes are used",
  nda_unanswered: "Say whether an NDA is needed", nda_unsigned: "Record the signed NDA", legal_act_unconfirmed: "Legal to confirm the Procurement Act 2023 position" };
const todoRow = (b, p) => {
  const act = b.action || {};
  let ctl = "";
  if (b.code === "manager_email_unverified") {
    ctl = `<div class="inline-form"><input id="owner-email" aria-label="Your email" placeholder="you@yourcompany.com" value="${esc(p.manager_email || "")}"><button data-a="sendCode">${S.tmp.codeSent || p.manager_email ? "Send a new code" : "Send code"}</button></div>
      ${S.tmp.codeSent || p.manager_email ? `<div class="inline-form"><input id="owner-code" aria-label="6-digit code" placeholder="6-digit code from the email" inputmode="numeric"><button data-a="confirmCode">Confirm</button></div>` : ""}`;
  } else if (b.code === "gmail_not_connected" || b.code === "gmail_simulated") {
    ctl = S.googleOk ? `<div class="inline-form"><button data-a="googleConnect">Connect with Google</button></div><div class="small muted">One click: you approve on Google's own page. Nothing is read except replies to emails sent from here.</div>`
      : `<div class="small muted">Google sign-in is not switched on for this server yet. Ask your administrator to add the Google client ID and secret.</div>`;
  } else if (b.code === "budget_unconfirmed") {
    ctl = `<div class="inline-form"><input id="bud-amt" aria-label="Budget ceiling" inputmode="decimal" placeholder="Budget ceiling, e.g. 5000000"><button data-a="budgetSet">Confirm budget</button></div>
      <div class="small"><a href="#" data-a="budgetNone">There is no budget ceiling</a></div>`;
  } else if (b.code === "competing_quotes_unconfigured") {
    ctl = `<div class="inline-form"><button data-a="cqSet" data-v="0">Keep other quotes private</button><button class="ghost" data-a="cqSet" data-v="1">Allow mentioning that other quotes exist</button></div>`;
  } else if (b.code === "legal_act_unconfirmed") ctl = `<button class="ghost sm" data-a="tab" data-t="Contracts">Open legal step</button>`;
  else if (act.kind === "tab") ctl = `<button class="ghost sm" data-a="tab" data-t="${esc(act.target)}">${esc(act.label)}</button>`;
  return `<li class="todo ${b.severity === "blocker" ? "must" : "soft"}"><span class="box" aria-hidden="true"></span><div class="tb"><strong>${esc(TODO_TITLE[b.code] || b.title)}</strong><div class="small muted">${esc(b.detail)}</div>${ctl}</div></li>`;
};
const todoCard = (p) => {
  const all = (p.blockers || []).filter((b) => !b.code.startsWith("approval_") && !TODO_SKIP.includes(b.code));
  const must = all.filter((b) => b.severity === "blocker"), soft = all.filter((b) => b.severity !== "blocker");
  if (!must.length && !soft.length) return "";
  return `<section class="card todos">${must.length ? `<div class="card-h"><h2>Before suppliers can be contacted</h2><span class="small muted">${must.length} to do</span></div><ul class="todolist">${must.map((b) => todoRow(b, p)).join("")}</ul>` : ""}
    ${soft.length ? `<div class="card-h ${must.length ? "gap" : ""}"><h2>Worth a look</h2></div><ul class="todolist">${soft.map((b) => todoRow(b, p)).join("")}</ul>` : ""}</section>`;
};
const micTop = () => `<button class="mic-top ${V.on ? "on" : ""}" data-a="voice" title="${V.supported ? "Speak to the assistant" : "Voice needs Chrome or Edge"}"><span class="mi">${ICON.mic}</span><span>${V.on ? (V.speaking ? "Speaking" : V.busy ? "Thinking" : V.listening ? "Listening" : "Voice on") : "Voice"}</span></button>`;
async function projectPage() {
  const [p, g, vs, resp, aud, chatMsgs, emails, hl] = await Promise.all([api(`/projects/${S.pid}`), api(`/projects/${S.pid}/guide`), api(`/projects/${S.pid}/vendors`),
    api(`/projects/${S.pid}/responses`), api(`/projects/${S.pid}/audit?limit=40`), api(`/projects/${S.pid}/chat`), api(`/projects/${S.pid}/emails`), api("/health")]);
  S.p = p; S.guide = g; S.googleOk = !!(hl.integrations && hl.integrations.google_oauth);
  const cur = Math.max(0, STEPS.findIndex((s) => s.stage === p.stage));
  const closed = p.stage === "closed";
  const pend = p.pending_approvals;
  const sent = emails.filter((e) => e.status === "sent").length;
  const drawer = S.drawer ? await TAB[S.drawer](p) : "";
  const tabsFor = (STEPS.find((s) => s.tabs.includes(S.drawer)) || {}).tabs || DRAWER_TABS;
  const activity = aud.filter((a) => !["chat_message", "settings_updated"].includes(a.action)).slice(0, 5);
  const dz = g.stage === "requirements" && !g.key && !g.working ? ["docs", "Drop your spec here"] : g.key === "vendor_source" ? ["vendors", "Drop a supplier list"] : p.stage === "contract" && !g.key ? ["contract", "Drop the contract here"] : null;
  const extra = { requirements_confirmation: ["Requirements", "Review the requirements"], outreach_batch: ["Review", "Look at the emails first"], vendor_selection: ["Compare", "Open the comparison"], contract_send: ["Contracts", "See the contract check"] };
  const act = pend.find((a) => extra[a.type]);
  const other = pend.filter((a) => !["requirements_confirmation", "vendor_source", "outreach_batch", "vendor_selection", "contract_send", "legal_review"].includes(a.type));

  const first = act ? "act" : "opt";
  const cta = [act ? `<button data-a="tab" data-t="${extra[act.type][0]}">${extra[act.type][1]}</button>` : "",
    ...g.options.map((o, i) => `<button class="${first === "opt" && i === 0 ? "" : "ghost"}" data-a="say" data-say="${esc(o.say)}">${esc(o.label)}</button>`)].join("");
  const WORK = [["Documents", "Specification and supporting files", ""], ["Requirements", "What you asked for, and the must-haves", ""], ["Vendors", "Suppliers, scores and supplier checks", vs.length], ["Responses", "Quotes and replies received", resp.length || ""], ["Compare", "Side by side, with the decision pack", ""],
    ["Review", "Approvals waiting for you", pend.length || ""], ["Outreach", "Emails to suppliers", emails.length || ""], ["Contracts", "Contract check and legal sign-off", ""], ["Audit", "Everything that happened, and who did it", ""]];
  const wlink = ([t, d, n]) => `<button class="qlink" data-a="tab" data-t="${t}"><span><strong>${TABLABEL[t]}</strong><span class="d">${d}</span></span>${n !== "" ? `<span class="n badge gray">${n}</span>` : ""}</button>`;
  return `${appBar("purchases")}
  <main class="page">
    <nav class="crumbs" aria-label="Breadcrumb"><a href="#/">Purchases</a>${p.package ? `<span aria-hidden="true">›</span><span>${esc(p.package)}</span>` : ""}<span aria-hidden="true">›</span><span aria-current="page">${esc(p.name)}</span></nav>
    <div class="phead"><div><h1 class="ptitle">${esc(p.name)}<span class="pid" title="Mention this ID in any email to ask about this purchase">GMT-P${p.id}</span></h1>
      <div class="pmeta">${badge(stageLabel(p.stage), closed ? "ok" : "")}${p.package ? badge("Package: " + p.package, "gray") : ""}${p.rfq_deadline ? badge("Quotes due " + fmtDate(p.rfq_deadline), "gray") : ""}${pend.length ? badge(pend.length + " awaiting your approval", "warn") : ""}</div></div>
      <div class="pactions">${projActions(p)}</div></div>
    ${S.msg ? banner(esc(S.msg.text), S.msg.c) : ""}
    <ol class="stepper" aria-label="Progress">${STEPS.map((s, i) => { const st = closed || i < cur ? "done" : i === cur ? "cur" : "todo"; return `<li class="${st}"><button data-a="openStep" data-i="${i}" ${st === "cur" ? 'aria-current="step"' : ""}><span class="ico">${st === "done" ? "✓" : i + 1}</span><span class="sl">${STEP_SHORT[i]}</span></button></li>`; }).join("")}</ol>
    <div class="cols"><div class="main">
      ${p.legal_act_status === "unconfirmed" && p.legal_act_gate ? banner("Legal must confirm the Procurement Act 2023 applies before suppliers can be contacted.", "warn") : ""}
      <section class="card hero2">
        <div class="eyebrow">${pend.length ? "Needs your decision" : closed ? "Complete" : "Current step"} · Step ${cur + 1} of ${STEPS.length}</div>
        <h2 class="hq">${esc(g.title || p.status)}</h2>
        <p class="say">${esc(g.say)}</p>
        ${cta ? `<div class="cta">${cta}</div>` : ""}
        ${g.tip ? `<p class="tip">${esc(g.tip)}</p>` : ""}
        ${dz ? `<div class="or">${cta ? "or " : ""}${dropzone(dz[0], dz[1])}</div>` : ""}
        ${p.final_status ? banner(esc(p.final_status), "ok") : ""}
      </section>
      ${todoCard(p)}
      ${other.map((a) => approvalCard(a, p)).join("")}
      <section class="card"><div class="card-h"><h2>Look around</h2><span class="small muted">Open any part of this purchase</span></div>
        <div class="qlinks">${WORK.slice(0, 5).map(wlink).join("")}</div>
        <details class="more"><summary>More sections</summary><div class="qlinks">${WORK.slice(5).map(wlink).join("")}</div></details></section>
    </div>
    <aside class="summary">
      <section class="card"><div class="card-h"><h2>Summary</h2></div>
        <dl class="kv"><dt>Status</dt><dd>${esc(String(p.status).split(": cannot start")[0])}</dd><dt>Stage</dt><dd>${esc(stageLabel(p.stage))}</dd><dt>Package</dt><dd>${p.package ? esc(p.package) : '<span class="muted">None</span>'}</dd>
        <dt>Quotes due</dt><dd>${p.rfq_deadline ? esc(fmtDate(p.rfq_deadline)) : '<span class="muted">Not set</span>'}</dd><dt>Suppliers</dt><dd>${vs.length}</dd><dt>Emails sent</dt><dd>${sent}</dd><dt>Quotes received</dt><dd>${resp.length}</dd></dl></section>
      <section class="card"><div class="card-h"><h2>Recent activity</h2><button class="linkbtn" data-a="tab" data-t="Audit">All</button></div>
        ${activity.length ? `<ul class="feed">${activity.map((a) => `<li><span>${esc(a.action.replaceAll("_", " "))}</span><span class="muted nowrap">${esc(new Date(a.created_at).toLocaleDateString(undefined, { day: "numeric", month: "short" }))}</span></li>`).join("")}</ul>` : '<p class="small muted" style="margin:0">Nothing has happened yet.</p>'}</section>
    </aside></div>
  </main>

  <aside class="assist ${S.chatOpen ? "open" : ""}" aria-label="Assistant" ${S.chatOpen ? "" : "inert"}>
    <div class="a-head"><div><strong>Assistant</strong><div class="small muted">Ask about this purchase</div></div><span class="grow"></span><button data-a="toggleChat" aria-label="Close the assistant">Close</button></div>
    <div class="chat" role="log" aria-live="polite">${chatMsgs.length ? chatMsgs.map((m) => `<div class="msg ${m.role}">${esc(m.content)}</div>`).join("") : `<div class="empty-chat"><strong>How can I help?</strong>Ask where this purchase stands, have the quotes compared, or get the next email drafted.<div class="suggest"><button data-a="say" data-say="What is the status?">Where does this purchase stand?</button><button data-a="say" data-say="compare">Compare the quotes</button><button data-a="say" data-say="What do you need from me?">What do you need from me?</button></div></div>`}</div>
    <div class="a-in"><input id="chat-in" aria-label="Message the assistant" placeholder="Ask or instruct…"><button data-a="chat">Send</button></div>
  </aside>
  ${S.chatOpen ? '<div class="scrim chat-scrim" data-a="toggleChat"></div>' : ""}

  ${S.drawer ? `<div class="scrim" data-a="closeDrawer"></div><section class="drawer ${["Compare", "Vendors", "Responses"].includes(S.drawer) ? "wide" : ""}" role="dialog" aria-modal="true" aria-label="${esc(TABLABEL[S.drawer])}"><div class="drawer-head"><h2>${esc(TABLABEL[S.drawer])}</h2>
    <div class="dtabs">${tabsFor.map((t) => `<button class="${t === S.drawer ? "on" : ""}" data-a="tab" data-t="${t}">${TABLABEL[t]}</button>`).join("")}</div>
    <button class="x" data-a="closeDrawer" aria-label="Close">✕</button></div><div class="drawer-body">${drawer}</div></section>` : ""}`;
}

TAB.Review = async (p) => {
  const ap = await api(`/projects/${p.id}/approvals`);
  const pend = ap.filter((a) => a.status === "pending");
  return pend.length ? pend.map((a) => approvalCard(a, p)).join("") : '<div class="card"><p class="muted">Nothing is waiting for your approval right now.</p></div>';
};

/* ------------------------------------------------------------------ voice mode (browser speech; the brain is the chat / Gemini) */
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
const V = { on: false, listening: false, speaking: false, busy: false, rec: null, supported: !!(SR && window.speechSynthesis) };
function micLabel() {
  document.querySelectorAll(".mic-top").forEach((b) => { b.classList.toggle("on", V.on); const l = b.lastElementChild; if (l) l.textContent = V.on ? (V.speaking ? "Speaking" : V.busy ? "Thinking" : V.listening ? "Listening" : "Voice on") : "Voice"; });
}
const plain = (t) => String(t).replace(/_/g, " ").replace(/[`*#]/g, "").replace(/\s+/g, " ").trim();
function speak(text, then) {
  if (!window.speechSynthesis) { then && then(); return; }
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(plain(text)); u.rate = 1.02;
  const vs = speechSynthesis.getVoices();
  const v = vs.find((x) => /^en[-_](US|GB)/i.test(x.lang) && /natural|google|samantha|aria|jenny/i.test(x.name)) || vs.find((x) => /^en/i.test(x.lang));
  if (v) u.voice = v;
  V.speaking = true; micLabel();
  u.onend = u.onerror = () => { V.speaking = false; micLabel(); then && then(); };
  speechSynthesis.speak(u);
}
function listen() {
  if (!V.on || V.speaking || V.busy || !SR) return;
  try { V.rec && V.rec.abort(); } catch (e) {}
  const r = (V.rec = new SR()); r.lang = "en-US"; r.interimResults = false; r.maxAlternatives = 1;
  r.onstart = () => { V.listening = true; micLabel(); };
  r.onresult = (e) => { const t = e.results[0][0].transcript; V.listening = false; sendVoice(t); };
  r.onerror = (e) => { V.listening = false; if (e.error === "not-allowed" || e.error === "service-not-allowed") { V.on = false; flash("Please allow the microphone to use voice mode.", "warn"); } };
  r.onend = () => { V.listening = false; micLabel(); if (V.on && !V.busy && !V.speaking) setTimeout(listen, 400); };
  try { r.start(); } catch (e) {}
}
async function sendVoice(t) {
  V.busy = true;
  try {
    const r = await api(`/projects/${S.pid}/chat`, "POST", { message: t, voice: true });
    speak(r.reply, () => { V.busy = false; listen(); });  // talk first; refresh the screen alongside
    render(true).then(() => { if (S.guide) S.guideKey = S.guide.key + S.guide.stage; });
  } catch (e) { V.busy = false; speak("Sorry, something went wrong. " + e.message, listen); }
}
function startVoice() {
  if (!V.supported) { flash("Voice needs Chrome or Edge. You can still type to me.", "warn"); return; }
  V.on = true; render(true);
  S.guideKey = S.guide ? S.guide.key + S.guide.stage : undefined;
  speak("Hello, this is the GMT procurement assistant. Here is where this purchase stands. " + (S.guide ? S.guide.say : ""), listen);
}
function stopVoice() { V.on = false; micLabel(); V.busy = false; V.speaking = false; try { V.rec && V.rec.abort(); } catch (e) {} if (window.speechSynthesis) speechSynthesis.cancel(); }
function voiceAutoAdvance(g) {  // a new question arrived (e.g. emails drafted): ask it out loud
  const k = g.key + g.stage;
  if (S.guideKey === undefined) { S.guideKey = k; return; }
  if (V.on && !V.busy && !V.speaking && k !== S.guideKey && g.say) { S.guideKey = k; try { V.rec && V.rec.abort(); } catch (e) {} speak(g.say, listen); }
  else if (!V.on) S.guideKey = k;
}

/* ------------------------------------------------------------------ tabs */
function approvalCard(a, p) {
  let b = "";
  const t = a.type;
  if (t === "requirements_confirmation") b = `<p class="muted">The requirements were read from your documents. Confirm which are must-have, whether an NDA is required, and what may be shared with vendors.</p>
    ${p.open_questions.length ? `<ul class="tight">${p.open_questions.map((q) => `<li>${esc(q)}</li>`).join("")}</ul>` : ""}<button data-a="tab" data-t="Requirements">Review &amp; confirm</button>`;
  else if (t === "vendor_source") b = `<p class="muted">Do you have an existing vendor list? Upload it (CSV / Excel / Google Sheet), otherwise suppliers can be found for you with Google Search &amp; Maps, with contacts added from Apollo.</p>
    <div class="row"><button data-a="tab" data-t="Vendors">Upload my vendor list</button><button class="ghost" data-a="discover">No list, discover vendors</button></div>`;
  else if (["outreach_batch", "negotiation", "meeting"].includes(t)) b = `<p class="muted">Review each email. Untick any you do not want sent; edit if needed. Documents are shared via restricted Google Drive links. Nothing leaves until you approve.</p>
    ${(a.emails || []).map((e) => { const ed = e.status === "draft" ? "" : "disabled"; return `<div class="email"><div class="row">
      <input type="checkbox" id="pick-${a.id}-${e.id}" ${e.to_email && !ed ? "checked" : ""} ${ed}> <strong>${esc(e.vendor_name)}</strong>${badge(e.kind, "")}${e.to_email ? "" : badge("no recipient", "bad")}</div>
      <div class="col" style="margin-top:6px"><input id="to-${e.id}" value="${esc(e.to_email)}" placeholder="recipient email" ${ed}><input id="sub-${e.id}" value="${esc(e.subject)}" ${ed}>
      <textarea id="body-${e.id}" style="min-height:150px" ${ed}>${esc(e.body)}</textarea>${e.doc_ids.length ? `<span class="small muted">Shares ${e.doc_ids.length} approved document(s) via restricted Drive link</span>` : ""}</div></div>`; }).join("")}
    <div class="row"><button class="ok" data-a="approveEmails" data-id="${a.id}">Approve &amp; send selected</button><button class="danger" data-a="decide" data-id="${a.id}" data-d="rejected">Reject all</button></div>
    <p class="small muted">Approved emails are sent one at a time with a 2 to 3 second gap.</p>`;
  else if (t === "vendor_selection") b = `<p class="muted">${esc((a.payload.recommendation || {}).summary)}</p><button data-a="tab" data-t="Compare">Open side-by-side comparison &amp; choose</button>`;
  else if (t === "contract_send") b = `<p class="muted">The contract has been analysed. Approve to send the analysis and contract to GMT's legal team. Legal, not the AI, approves contracts.</p>
    <div class="row"><button class="ok" data-a="decide" data-id="${a.id}" data-d="approved">Send to GMT legal</button><button class="danger" data-a="decide" data-id="${a.id}" data-d="rejected">Not yet</button><button class="ghost" data-a="tab" data-t="Contracts">View analysis</button></div>`;
  else if (t === "legal_review") b = `<p class="muted">With GMT legal. They record their decision on the Contracts tab (legal token required).</p>`;
  else if (t === "escalation") b = `<p class="muted">${esc(a.payload.why || "This is outside the boundaries I was given, so I need your call.")}</p>
    ${(a.payload.conditions || []).length ? `<ul class="tight">${a.payload.conditions.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>` : ""}
    ${(a.payload.opportunities || []).length ? `<ul class="tight">${a.payload.opportunities.map((o) => `<li>${esc(o.topic)}: ${esc(o.reason)}</li>`).join("")}</ul>` : ""}
    <div class="row"><button data-a="decide" data-id="${a.id}" data-d="approved">Acknowledge</button><button class="ghost" data-a="tab" data-t="Responses">Adjust negotiation boundaries</button></div>`;
  return `<div class="card"><div class="row"><h3 style="margin:0">${esc(a.title)}</h3>${badge("needs your decision", "warn")}</div>${b}</div>`;
}

TAB.Documents = async (p) => {
  const docs = await api(`/projects/${p.id}/documents`);
  return `<div class="grid2"><div class="card"><h2>Technical documents</h2>${dropzone("docs", "Drop PDF / Excel / Word / image files")}
  <div class="col" style="margin-top:12px"><label>…or a Google Sheet (needs Maton connected to Google)</label>
  <div class="row"><input id="sheet-url" style="flex:1" placeholder="https://docs.google.com/spreadsheets/d/…"><button data-a="sheetDoc">Import</button></div></div>
  </div>
  <div class="card"><h2>Sharing with vendors</h2>
  <table><thead><tr><th>File</th><th>Kind</th><th>Shareable</th></tr></thead><tbody>${docs.map((d) => `<tr><td>${esc(d.filename)}<div class="small muted">${d.chars.toLocaleString()} characters</div></td><td>${badge(d.kind, "gray")}</td>
  <td>${d.kind === "technical" ? `<button class="${d.approved_for_sharing ? "ok" : "ghost"} sm" data-a="toggleShare" data-id="${d.id}" data-v="${!d.approved_for_sharing}">${d.approved_for_sharing ? "Approved" : "Not approved"}</button>` : "n/a"}</td></tr>`).join("")}</tbody></table></div></div>`;
};

const CAT_LABEL = { technical: "Technical", certification: "Certifications and standards", warranty: "Warranty and guarantees", delivery: "Delivery", budget: "Budget", commercial: "Commercial terms", other: "Other notes" };
const tickedByDefault = (r, c) => r.non_negotiable || (!c && r.suggested_non_negotiable);
const reqRow = (r, c) => { const tbc = (r.issues || []).some((i) => i.startsWith("To be confirmed")), on = tickedByDefault(r, c);
  const why = !c && !on && r.mandatory ? `<span class="small muted"> · not ticked: ${esc(r.suggestion_reason)}</span>` : (!c && on && r.suggested_non_negotiable && !r.non_negotiable ? `<span class="small muted" title="${esc(r.suggestion_reason)}"> · ${esc(r.suggestion_reason)}</span>` : "");
  return `<label class="reqrow"><input type="checkbox" class="nn" data-id="${r.id}" ${on ? "checked" : ""} ${c ? "disabled" : ""}><span class="reqtext">${esc(r.text)}${tbc ? " " + badge("GMT to confirm", "warn") : ""}${why}</span></label>`; };
const reqsList = (reqs, c) => {
  if (!reqs.length) return "";
  const groups = {}; reqs.forEach((r) => (groups[r.category] = groups[r.category] || []).push(r));
  const order = Object.keys(CAT_LABEL).filter((k) => groups[k]).concat(Object.keys(groups).filter((k) => !CAT_LABEL[k])), nn = reqs.filter((r) => tickedByDefault(r, c)).length, must = reqs.filter((r) => r.mandatory).length,
    tbc = reqs.filter((r) => (r.issues || []).some((i) => i.startsWith("To be confirmed"))).length;
  return `<p class="small muted" style="margin:8px 0 12px">${reqs.length} requirements found; the document says "must" or "shall" for ${must}. <strong>${nn}</strong> were ticked as must-haves: required certificates and hard limits a quotation can be checked against. A supplier that misses a ticked one is marked as failing. The rest are left for you to tick or leave as things to negotiate.${tbc ? ` <strong>${tbc}</strong> still have a value marked to be confirmed: fill those in before you contact suppliers.` : ""}</p>
  ${order.map((k, i) => `<details class="reqgroup" ${i === 0 ? "open" : ""}><summary><strong>${CAT_LABEL[k] || esc(k)}</strong> <span class="muted small">${groups[k].length}</span></summary>${groups[k].map((r) => reqRow(r, c)).join("")}</details>`).join("")}`;
};
const lotsCard = (p, reqs) => {
  if (reqs.length < 4 || p.package) return p.package ? `<div class="card"><h3 style="margin:0">Part of package “${esc(p.package)}”</h3><p class="small muted" style="margin:6px 0 0">Each lot runs as its own purchase with its own suppliers and quotes. See the package total on the home page.</p></div>` : "";
  const lp = S.tmp.lots;
  if (!lp) return `<div class="card"><div class="row"><div><h3 style="margin:0">Is this more than one purchase?</h3><p class="small muted" style="margin:4px 0 0">A big specification (for example a whole biogas upgrading centre) is usually bought as several lots from different suppliers. A split can be suggested; you decide.</p></div><span class="right"></span><button class="ghost" data-a="suggestLots">Suggest lots</button></div></div>`;
  if (!lp.lots.length) return `<div class="card">${banner(esc(lp.note || "No split suggested."), "info")}</div>`;
  return `<div class="card"><h3 style="margin-top:0">Suggested lots</h3><p class="small muted">Rename, untick or accept. Each ticked lot becomes its own purchase with its requirements${lp.shared.length ? ` plus ${lp.shared.length} shared commercial requirement(s)` : ""}. Nothing is created until you confirm.</p>
  ${lp.lots.map((l, i) => `<div class="row" style="margin:8px 0;align-items:flex-start"><input type="checkbox" class="lot-pick" data-i="${i}" checked><div style="flex:1"><input class="lot-name" data-i="${i}" value="${esc(l.name)}"><div class="small muted" style="margin-top:2px">${l.requirement_ids.length} requirement(s): ${esc(l.requirements.slice(0, 3).join("; "))}${l.requirements.length > 3 ? "…" : ""}</div></div></div>`).join("")}
  <div class="row"><button class="ok" data-a="createLots">Create the lots</button><button class="ghost" data-a="dismissLots">Not now</button></div></div>`;
};
const SHARE = [["company_name", "GMT company name"], ["technical_specs", "Technical specifications & requirements"], ["quantities", "Quantities"], ["delivery_location", "Delivery location"], ["timeline", "Timeline / delivery deadline"]];
TAB.Requirements = async (p) => {
  const reqs = await api(`/projects/${p.id}/requirements`);
  const c = p.requirements_confirmed;
  const sh = p.shareable || {};
  return `${c ? banner("Must-haves met. You can still adjust sharing / NDA below.", "ok") : ""}
  <div class="card"><div class="row"><h2 style="margin:0">Extracted requirements</h2>${c ? "" : '<button class="ghost sm right" data-a="reextract">Re-extract</button>'}</div>
  ${reqsList(reqs, c)}</div>
  ${lotsCard(p, reqs)}
  <div class="grid2"><div class="card"><h3>Add a must-have not in the documents</h3>
  <div class="col"><select id="x-cat">${["budget", "delivery", "warranty", "certification", "commercial", "technical", "other"].map((x) => `<option>${x}</option>`).join("")}</select>
  <input id="x-text" placeholder="e.g. Maximum budget USD 200,000 / Delivery within 60 days / ISO 9001">
  <button data-a="${c ? "addReq" : "queueExtra"}">${c ? "Add" : "Add to confirmation"}</button>
  <div id="extras">${(S.tmp.extra || []).map((e) => `<div class="small">${badge(e.category, "")} ${esc(e.text)}</div>`).join("")}</div></div></div>
  <div class="card"><h3>NDA &amp; information sharing</h3><div class="col"><label>Is an NDA required before sharing technical documents?</label>
  <div class="row"><label><input type="radio" name="nda" value="1" ${p.nda_required === true ? "checked" : ""}> Yes</label><label><input type="radio" name="nda" value="0" ${p.nda_required === false ? "checked" : ""}> No</label>${p.nda_required === null ? badge("unanswered", "bad") : ""}</div>
  <label><input type="checkbox" id="nda-signed" ${p.nda_signed ? "checked" : ""}> NDA is signed / in place</label>
  <label style="margin-top:6px">What may be shared with vendors?</label>
  ${SHARE.map(([k, l]) => `<label><input type="checkbox" class="share" data-k="${k}" ${sh[k] ? "checked" : ""}> ${l}</label>`).join("")}
  <label class="muted"><input type="checkbox" disabled> Internal budget &amp; competing quotes, never shared</label></div>
  <button style="margin-top:10px" class="${c ? "" : "ok"}" data-a="${c ? "saveSettings" : "confirmReqs"}">${c ? "Save changes" : "Confirm &amp; continue to vendor discovery"}</button></div></div>`;
};

const CRIT = ["technical", "cost", "delivery", "reputation", "relationship"];
TAB.Vendors = async (p) => {
  const vs = await api(`/projects/${p.id}/vendors`);
  return `<div class="grid2"><div class="card"><h2>Vendor list</h2>${dropzone("vendors", "Drop your existing vendor list (CSV / Excel)")}
  
  <div class="row"><input id="vsheet" style="flex:1" placeholder="…or a Google Sheet URL"><button data-a="sheetVendors">Import</button></div></div>
  <div class="card"><h2>No list? Discover vendors</h2>
  <select id="region" title="Where to look for suppliers"><option value="uk">UK only</option><option value="europe">UK + Europe</option><option value="global">Worldwide</option></select> <button data-a="discover">Discover vendors</button><h3 style="margin-top:14px">Add one manually</h3>
  <div class="row"><input id="nv-name" placeholder="Company" style="flex:2"><input id="nv-web" placeholder="Website" style="flex:2"><input id="nv-mail" placeholder="Email" style="flex:2"><button data-a="addVendor">Add</button></div></div></div>
  <div class="card"><h2>Ranked vendors</h2>${vs.length ? "" : ''}
  <table><thead><tr><th>#</th><th>Vendor</th><th>Status</th><th>Score</th>${CRIT.map((c) => `<th>${c.slice(0, 5)}</th>`).join("")}<th>Missing</th><th></th></tr></thead><tbody>
  ${vs.map((v) => { const open = S.tmp.open === v.id; return `<tr><td>${v.rank ?? "n/a"}</td><td><strong>${esc(v.name)}</strong> ${v.diligence && v.diligence.status && v.diligence.status !== "ok" ? ddBadge(v.diligence) : ""}<div class="small muted">${esc(v.email || "no email")} · ${esc(v.source.replace("_", " "))}${v.previous_gmt_relationship ? " · previous GMT vendor" : ""}</div>${(() => { const c = (v.profile || {}).companies_house; return c && c.company_number ? `<div class="small">${badge(c.status === "active" ? "UK company verified" : "Company " + c.status, c.status === "active" ? "green" : "red")} <span class="muted">No. ${esc(c.company_number)}</span></div>` : ""; })()}</td>
  <td>${badge(v.status)}</td><td><strong>${v.total_score.toFixed(0)}</strong><div class="bar"><div style="width:${v.total_score}%"></div></div></td>${CRIT.map((c) => `<td class="small">${v.scores[c] != null ? Math.round(v.scores[c]) : "n/a"}</td>`).join("")}
  <td class="small">${esc(v.missing_info.slice(0, 2).join(", "))}${v.missing_info.length > 2 ? "…" : ""}</td><td><button class="ghost sm" data-a="openVendor" data-id="${v.id}">${open ? "Hide" : "Evidence"}</button></td></tr>
  ${open ? `<tr><td colspan="11"><div class="grid2"><div><h3>Supplier checks</h3>${ddChecks(v.diligence)}<h3>Why this score</h3><ul class="tight small">${Object.entries(v.score_basis).filter(([k]) => k[0] !== "_").map(([k, t]) => `<li><strong>${esc(k)}:</strong> ${esc(t)}</li>`).join("")}</ul>
  <h3 style="margin-top:8px">Missing information</h3><ul class="tight small">${v.missing_info.map((m) => `<li>${esc(m)}</li>`).join("")}</ul>
  <h3 style="margin-top:8px">Contacts</h3><ul class="tight small">${v.contacts.map((c) => `<li>${esc(c.name)} ${esc(c.title || "")} ${esc(c.email || "")} ${esc(c.phone || "")}</li>`).join("")}${v.phone ? `<li>${esc(v.phone)}</li>` : ""}</ul>
  <div class="row" style="margin-top:8px"><label><input type="checkbox" data-a="vPrev" data-id="${v.id}" ${v.previous_gmt_relationship ? "checked" : ""}> Previous GMT relationship</label>
  <input id="v-mail-${v.id}" style="width:220px" value="${esc(v.email)}" placeholder="contact email"><button class="sm" data-a="vMail" data-id="${v.id}">Save email</button>
  ${v.status !== "rejected" ? `<button class="danger sm" data-a="vStatus" data-id="${v.id}" data-s="rejected">Exclude</button>` : `<button class="ghost sm" data-a="vStatus" data-id="${v.id}" data-s="candidate">Restore</button>`}</div></div>
  <div><h3>Research evidence</h3>${v.evidence.map((e) => `<div class="small" style="margin-bottom:6px">${badge(e.kind, "gray")} ${e.url ? `<a href="${esc(e.url)}" target="_blank" rel="noreferrer">${esc(e.title || e.url)}</a>` : esc(e.title)}<div class="muted">${esc(e.snippet)}</div></div>`).join("") || '<span class="muted small">No evidence recorded.</span>'}</div></div></td></tr>` : ""}`; }).join("")}</tbody></table>
  ${vs.length ? '<button class="ghost sm" style="margin-top:10px" data-a="rescore">Re-score</button>' : ""}</div>`;
};

TAB.Outreach = async (p) => {
  const emails = await api(`/projects/${p.id}/emails`);
  const st = p.setup;
  const L = { requirements_confirmed: "Requirements & sharing confirmed", gmail_connected: "Gmail connected (Maton)", template: "Email template", signature: "Company signature", nda_answered: "NDA question answered", nda_cleared_for_documents: "NDA signed (if required, before documents are shared)", legal_act_confirmed: "Legal confirmed Procurement Act 2023 applicability" };
  const batch = p.pending_approvals.some((a) => a.type === "outreach_batch");
  return `${!st.maton_live ? banner("No client Maton key is saved for this project: sends are simulated and recorded only. Paste the client Maton API key under Connect your Gmail to send real emails.", "warn") : ""}
  ${p.manager_email_verified ? "" : `<div class="card"><h2>Confirm your email</h2><p class="small muted">Any email address works. A code is sent to it; once confirmed, approvals and progress are emailed there and you can reply by email.</p>
  <div class="row"><input id="owner-email" style="flex:1" placeholder="you@yourcompany.com" value="${esc(p.manager_email)}"><button data-a="sendCode">Send code</button></div>
  <div class="row" style="margin-top:8px"><input id="owner-code" style="flex:1" placeholder="6-digit code from the email"><button data-a="confirmCode">Confirm</button></div></div>`}
  ${batch ? banner('Email drafts are waiting for your approval. <button class="sm" data-a="tab" data-t="Review">Review &amp; approve</button>', "warn") : ""}
  <div class="grid2"><div class="card"><h2>Outreach setup</h2><table><tbody>${Object.entries(st.checks).map(([k, ok]) => `<tr><td>${L[k] || k}</td><td>${badge(ok ? "done" : "needed", ok ? "ok" : "bad")}</td></tr>`).join("")}</tbody></table>
  ${p.gmail_key_set ? "" : (p.gmail_previous || []).map((o) => `<div class="banner warn">You connected <strong>${esc(o.gmail_address)}</strong> on <em>${esc(o.project_name)}</em>. Use the same Gmail for this purchase? <button class="sm" data-a="reuseGmail" data-from="${o.project_id}" data-addr="${esc(o.gmail_address)}">Yes, use it</button></div>`).join("")}
  <div class="col" style="margin-top:12px"><label>Client Maton API key (this purchase only${p.gmail_key_set ? ", saved: ends " + esc(p.gmail_key_ends_with) : ""})</label><input id="gmail-key" type="password" autocomplete="off" placeholder="${p.gmail_key_set ? "leave blank to keep the saved key" : "paste the client's Maton API key"}"></div>
  <div class="col" style="margin-top:12px"><label>Connect your Gmail</label><div class="row"><input id="gmail" style="flex:1" placeholder="your Gmail address" value="${esc(p.gmail_address)}"><button data-a="gmail">${p.gmail_connected ? "Reconnect" : "Connect"}</button></div>
  <span class="small muted">Only threads started by this system are ever read.</span></div>
  </div>
  <div class="card"><h2>Email template &amp; signature</h2>${dropzone("template", "Drop a previous vendor email template")}
  <div class="col" style="margin-top:10px"><textarea id="tpl" style="min-height:170px" placeholder="Placeholders: {{vendor_name}} {{contact_name}} {{project_name}} {{shared_info}} {{doc_links}} {{signature}}">${esc(p.email_template)}</textarea>
  <label>Company signature</label><textarea id="sig" style="min-height:70px">${esc(p.signature)}</textarea>
  <div class="row"><button data-a="saveTpl">Save</button><button class="ghost" data-a="genTpl">Generate a template for me</button></div></div></div></div>
  <div class="card"><h2>Vendor emails</h2>${emails.length ? "" : ''}
  <table><thead><tr><th>Vendor</th><th>Type</th><th>Status</th><th>Sent</th><th></th></tr></thead><tbody>${emails.map((e) => `<tr><td><strong>${esc(e.vendor_name)}</strong><div class="small muted">${esc(e.to_email)}</div></td><td>${badge(e.kind, "gray")}</td>
  <td>${badge(e.status)} ${e.simulated ? badge("simulated", "warn") : ""}${e.error ? `<div class="small" style="color:var(--bad)">${esc(e.error)}</div>` : ""}</td><td class="small">${when(e.sent_at)}</td><td><button class="ghost sm" data-a="openEmail" data-id="${e.id}">View</button></td></tr>
  ${S.tmp.email === e.id ? `<tr><td colspan="5"><div class="email"><strong>${esc(e.subject)}</strong><pre style="white-space:pre-wrap;font:inherit;margin:6px 0 0">${esc(e.body)}</pre></div></td></tr>` : ""}`).join("")}</tbody></table></div>`;
};

TAB.Responses = async (p) => {
  const [resp, runs, threads, b] = await Promise.all([api(`/projects/${p.id}/responses`), api("/workers/runs"), api(`/projects/${p.id}/threads`), api(`/projects/${p.id}/negotiation`)]);
  const topics = ["price", "delivery", "warranty"];
  return `<div class="card"><div class="row"><h2 style="margin:0">Scheduled workers</h2><span class="small muted">Agent 1 collects replies on approved threads only. Agent 2 compares, re-ranks and prepares negotiation.</span></div>
  <div class="row" style="margin:10px 0"><button class="ghost" data-a="worker" data-w="response_collection">Run Agent 1 now (Response collection)</button><button class="ghost" data-a="worker" data-w="evaluation_negotiation">Run Agent 2 now (Evaluation &amp; negotiation)</button>
  ${p.stage === "monitoring" ? '<button class="right" data-a="prepSel">Prepare final comparison</button>' : ""}</div>
  <table><thead><tr><th>Worker</th><th>Status</th><th>Started</th><th>Finished</th></tr></thead><tbody>${runs.slice(0, 6).map((r) => `<tr><td>${esc(r.worker.replace("_", " "))}</td><td>${badge(r.status, r.status === "ok" ? "ok" : r.status === "error" ? "bad" : "")}</td><td class="small">${when(r.started_at)}</td><td class="small">${when(r.finished_at)}</td></tr>`).join("")}</tbody></table></div>
  <div class="grid2"><div class="card"><h2>Negotiation boundaries</h2>
  <div class="col"><label><input type="checkbox" id="b-ap" ${b.approved ? "checked" : ""}> I approve these boundaries</label>
  <div class="row">${topics.map((t) => `<label><input type="checkbox" class="b-topic" data-t="${t}" ${b.topics.includes(t) ? "checked" : ""}> ${t}</label>`).join("")}</div>
  <label>Max discount I may ask for (%)</label><input type="number" id="b-disc" value="${b.max_discount_pct}"><label>Max negotiation rounds per vendor</label><input type="number" id="b-rounds" value="${b.max_rounds}">
  <label><input type="checkbox" id="b-auto" ${b.auto_send ? "checked" : ""}> Send negotiation emails automatically inside these limits (otherwise each needs your approval)</label><button data-a="saveBounds">Save boundaries</button></div></div>
  <div class="card"><h2>Mailbox activity (approved threads only)</h2>${threads.length ? "" : ''}
  ${threads.slice(-8).reverse().map((m) => `<div class="small" style="margin-bottom:6px">${badge(m.direction === "in" ? "received" : "sent", m.direction === "in" ? "ok" : "gray")} ${esc(m.sender)} <span class="muted">· ${when(m.received_at)}</span></div>`).join("")}</div></div>
  <div class="card"><h2>Extracted vendor responses</h2>${resp.length ? "" : banner("No vendor responses yet. Replies are collected every few minutes from the approved email threads.")}
  <table><thead><tr><th>Vendor</th><th>Price</th><th>Delivery</th><th>Warranty</th><th>Certifications</th><th>Missing</th><th>Received</th></tr></thead><tbody>${resp.map((r) => `<tr><td><strong>${esc(r.vendor_name)}</strong></td>
  <td>${money(r.extracted.price, r.extracted.currency)}</td><td>${r.extracted.delivery_days ? r.extracted.delivery_days + " days" : "n/a"}</td><td>${r.extracted.warranty_months ? r.extracted.warranty_months + " mo" : "n/a"}</td>
  <td class="small">${esc((r.extracted.certifications || []).join(", ") || "n/a")}</td><td>${r.missing.map((m) => badge(m, "warn")).join(" ")}</td><td class="small">${when(r.created_at)}</td></tr>`).join("")}</tbody></table></div>`;
};

const srcNote = (v, f) => { const s = (v.sources || {})[f]; return s ? `<div class="small muted" style="margin-top:2px">Found in ${s.file ? "<strong>" + esc(s.file) + "</strong>" : "the reply"}: “${esc(s.text)}”</div>` : ""; };
const GSTATE = { pass: ["confirmed", "ok"], fail: ["does not meet", "bad"], unknown: ["open", "gray"] };
const gatesCard = (g) => `<div class="card" style="border-color:var(--brand)"><div class="row"><h3 style="margin:0">${esc(g.vendor)}: must-have checklist</h3><span class="right"></span><button class="ghost sm" data-a="closeGates">Close</button></div>
  <p class="small muted" style="margin:6px 0 10px">${g.summary.pass} of ${g.summary.total} confirmed. Suppliers answer by email ("Q41: Yes"); you can also confirm or reject any line yourself, for example after a call or from their data sheet.</p>
  ${g.gates.map((r) => `<div class="row" style="padding:7px 0;border-top:1px solid var(--line);align-items:flex-start"><div style="flex:1">${esc(r.text)}${r.source === "manager" ? `<div class="small muted">You marked this ${r.answer === "yes" ? "confirmed" : "not met"}${r.value ? ": " + esc(r.value) : ""}</div>` : r.evidence ? `<div class="small muted">Supplier: “${esc(r.value || r.evidence)}”</div>` : ""}</div>${r.result === "unknown" && r.partial ? badge(`${r.matched} of ${r.needed} standards listed`, "warn") : badge(...GSTATE[r.result])}
  <button class="${r.answer === "yes" ? "ok" : "ghost"} sm" data-a="gateSet" data-id="${r.id}" data-v="yes">Confirmed</button><button class="${r.answer === "no" ? "danger" : "ghost"} sm" data-a="gateSet" data-id="${r.id}" data-v="no">Does not meet</button>${r.answer ? `<button class="ghost sm" data-a="gateSet" data-id="${r.id}" data-v="clear">Clear</button>` : ""}</div>`).join("")}</div>`;
const quoteForm = (v) => !v ? "" : `<div class="card" style="border-color:var(--brand)"><h3 style="margin-top:0">Check ${esc(v.name)}'s figures</h3>
  <p class="small muted">The AI read these from the supplier's reply. Correct anything that looks wrong; your figures are saved as checked and the ranking updates.</p>
  <div class="grid2"><div class="col"><label class="small">Total price<input id="q-price" type="number" min="0" value="${v.price ?? ""}">${srcNote(v, "price")}</label><label class="small">Currency<input id="q-cur" value="${esc(v.currency || "")}" placeholder="GBP"></label>
  <label class="small">Delivery (days)<input id="q-del" type="number" min="1" value="${v.delivery_days ?? ""}">${srcNote(v, "delivery_days")}</label></div>
  <div class="col"><label class="small">Warranty (months)<input id="q-war" type="number" min="1" value="${v.warranty_months ?? ""}">${srcNote(v, "warranty_months")}</label><label class="small">Running cost per year (energy, consumables, maintenance)<input id="q-run" type="number" min="0" value="${v.annual_running_cost ?? ""}"></label>
  <label class="small">Years to compare over<input id="q-yrs" type="number" min="1" max="50" value="${v.lifetime_years ?? 10}"></label></div></div>
  <div class="row" style="margin-top:10px"><button data-a="saveFigures" data-v="${v.vendor_id}">Save as checked</button><button class="ghost" data-a="checkFigures" data-v="0">Cancel</button></div></div>`;
const riskList = (a) => {
  const open = (a || []).filter((x) => x.startsWith("Not yet confirmed: ")), rest = (a || []).filter((x) => !x.startsWith("Not yet confirmed: "));
  const li = (arr) => `<ul class="tight small">${arr.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
  return (rest.length ? li(rest) : "") + (open.length ? `<details class="small"><summary><strong>${open.length}</strong> requirement${open.length > 1 ? "s" : ""} not yet confirmed</summary>${li(open.map((x) => x.slice(19)))}</details>` : "") || "-";
};
const gateBadge = (g) => { const t = g ? g.pass + g.fail + g.unknown : 0; return !t ? '<span class="muted">no must-haves set</span>' : `<strong>${g.pass} of ${t}</strong> confirmed${g.fail ? " " + badge(g.fail + " not met", "bad") : ""}${g.unknown ? `<div class="small muted">${g.unknown} still open</div>` : ""}<button class="ghost sm" data-a="openGates" data-v="${S.curVendorId || ""}">Checklist</button>`; };
const DD = { ok: ["checks passed", "ok"], review: ["needs a look", "warn"], blocked: ["blocked", "bad"] };
const ddBadge = (d) => (d && d.status ? badge("Supplier checks: " + DD[d.status][0], DD[d.status][1]) : "");
const ddDetails = (d) => (!d || !d.checks ? "" : `<details class="small"><summary>${d.checks.length} checks</summary>${ddChecks(d)}</details>`);
const ddChecks = (d) => (!d || !d.checks ? "" : `<ul class="tight small">${d.checks.map((c) => `<li>${badge(c.result === "pass" ? "pass" : c.result === "fail" ? "fail" : c.result === "warn" ? "check" : "unknown", { pass: "ok", fail: "bad", warn: "warn" }[c.result] || "gray")} <strong>${esc(c.label)}:</strong> ${esc(c.detail)}</li>`).join("")}</ul>`);
const PRIO_HELP = { balanced: "Even mix of fit, price, delivery and reputation", lowest_price: "Price counts most", fastest_delivery: "Delivery time counts most", lowest_risk: "Proven suppliers and technical fit count most" };
TAB.Compare = async (p) => {
  const [c, pr] = await Promise.all([api(`/projects/${p.id}/comparison`), api(`/projects/${p.id}/priorities`)]);
  const prios = `<div class="card"><h3 style="margin-top:0">What matters most for this purchase?</h3><div class="row">${pr.presets.map((x) => `<button class="${x.key === pr.active ? "" : "ghost"} sm" title="${esc(PRIO_HELP[x.key] || "")}" data-a="priority" data-k="${x.key}">${esc(x.label)}</button>`).join("")}${pr.active === "custom" ? badge("custom mix", "gray") : ""}</div><p class="small muted" style="margin:8px 0 0">Suppliers are re-ranked as soon as you choose. ${esc(PRIO_HELP[pr.active] || "")}</p></div>`;
  const sel = p.pending_approvals.find((a) => a.type === "vendor_selection");
  const vs = c.vendors;
  const li = (a) => `<ul class="tight small">${a.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
  const rows = [["Rank / score", (v) => `<strong>#${v.rank} · ${v.total_score}</strong>`], ["Price", (v) => money(v.price, v.currency) + (v.verified ? " " + badge("checked", "ok") : "")],
    ["Running cost / year", (v) => (v.annual_running_cost ? money(v.annual_running_cost, v.currency) : '<span class="muted">not entered</span>')],
    ["Cost over time", (v) => (v.lifetime_cost ? `<strong>${money(v.lifetime_cost, v.currency)}</strong><div class="small muted">over ${v.lifetime_years} years</div>` : '<span class="muted">add running cost</span>')],
    ["Figures", (v) => `<button class="ghost sm" data-a="checkFigures" data-v="${v.vendor_id}">Check / edit</button>`], ["Delivery", (v) => (v.delivery_days ? v.delivery_days + " days" : "n/a")],
    ["Warranty", (v) => (v.warranty_months ? v.warranty_months + " months" : "n/a")], ["Certifications", (v) => esc((v.certifications || []).join(", ") || "n/a")], ["Payment terms", (v) => esc(v.payment_terms || "n/a")],
    ["Must-haves met", (v) => gateBadge(v.gates).replace('data-v=""', `data-v="${v.vendor_id}"`)], ["Supplier checks", (v) => ddBadge(v.diligence) + ddDetails(v.diligence)], ["Must-haves", (v) => badge(v.compliant ? "all met / no failure" : "FAILS", v.compliant ? "ok" : "bad")], ["Previous GMT vendor", (v) => (v.previous_relationship ? "Yes" : "No")],
    ["Pros", (v) => li(v.pros)], ["Cons", (v) => li(v.cons)], ["Risks / open items", (v) => riskList(v.risks)]];
  return `${prios}<div class="card"><h2>AI recommendation</h2><p>${esc(c.recommendation.summary)}</p>
  <button class="ghost" data-a="researchRep">Research public reputation of the shortlist</button>
  <button class="ghost" data-a="exportXlsx">Download vendor ranking (Excel)</button>
  <button class="ghost" data-a="decisionPack">Open decision pack (print / PDF)</button>
  <button class="ghost" data-a="askGates">Ask suppliers to confirm requirements</button>
  ${p.stage === "monitoring" ? '<button data-a="prepSel">Start vendor selection</button>' : ""}${p.stage === "selection" && !p.selected_vendor_id ? '<button class="ghost" data-a="resumeMon">Not ready, keep collecting offers</button>' : ""}</div>
  ${S.tmp.gates ? gatesCard(S.tmp.gates) : ""}
  ${S.tmp.qv ? quoteForm(vs.find((x) => x.vendor_id === S.tmp.qv)) : ""}
  ${vs.length ? `<div class="card" style="overflow-x:auto"><h2>Side-by-side comparison</h2>${c.non_negotiables.length ? `` : ""}
  <table class="cmp"><thead><tr><th></th>${vs.map((v) => `<th>${esc(v.name)}${v.vendor_id === c.recommendation.vendor_id ? " " + badge("AI top pick", "ok") : ""}${v.vendor_id === p.selected_vendor_id ? " " + badge("selected", "ok") : ""}</th>`).join("")}</tr></thead><tbody>
  ${rows.map(([l, f]) => `<tr><td>${l}</td>${vs.map((v) => `<td>${f(v)}</td>`).join("")}</tr>`).join("")}
  ${sel ? `<tr><td>Your decision</td>${vs.map((v) => `<td><button class="ok sm" data-a="choose" data-id="${sel.id}" data-v="${v.vendor_id}" data-n="${esc(v.name)}">Select ${esc(v.name)}</button></td>`).join("")}</tr>` : ""}</tbody></table></div>` : banner("No vendors have been contacted or responded yet.")}
  ${p.selected_vendor_id ? `<div class="card"><h2>Vendor meeting</h2>
  <textarea id="slots" placeholder="Tue 3 Dec, 10:00 to 11:00 GMT&#10;Wed 4 Dec, 14:00 to 15:00 GMT"></textarea><button style="margin-top:8px" data-a="meeting">Draft meeting request</button> <button class="ghost" data-a="tab" data-t="Contracts">Go to contract</button></div>` : ""}`;
};

TAB.Contracts = async (p) => {
  const cs = await api(`/projects/${p.id}/contracts`);
  const tbl = (arr, f) => (arr && arr.length ? `<table><tbody>${arr.map(f).join("")}</tbody></table>` : '');
  return `<div class="card"><h2>Contract</h2>${p.selected_vendor_id ? `${dropzone("contract", "Drop the vendor's proposed contract")}` : ''}</div>
  ${cs.map((c) => `<div class="card"><div class="row"><h2 style="margin:0">${esc(c.vendor_name)}, ${esc(c.filename)}</h2>${badge(c.status.replaceAll("_", " "), c.status === "legal_approved" ? "ok" : c.status.startsWith("legal_") ? "bad" : "warn")}</div>
  <p>${esc(c.analysis.summary)}</p><div class="grid2"><div><h3>Discrepancies vs quotation</h3>${tbl(c.analysis.discrepancies, (d) => `<tr><td>${badge(d.severity)}</td><td><strong>${esc(d.item)}</strong><div class="small muted">expected ${esc(d.expected)}, found ${esc(d.found)}</div></td></tr>`)}</div>
  <div><h3>Potential legal risks</h3>${tbl(c.analysis.legal_risks, (r) => `<tr><td>${badge(r.severity)}</td><td><strong>${esc(r.clause)}</strong><div class="small muted">“…${esc(r.excerpt)}…”</div></td></tr>`)}</div></div>
  
  ${c.status === "sent_to_legal" ? `<div class="card" style="background:var(--soft)"><h3>GMT legal decision <span class="small muted">(requires the legal token, Access tokens)</span></h3><div class="col"><input id="lg-by" placeholder="Your name"><textarea id="lg-c" placeholder="Comments"></textarea>
  <div class="row"><button class="ok" data-a="legal" data-id="${c.id}" data-d="approved">Approve contract</button><button class="ghost" data-a="legal" data-id="${c.id}" data-d="changes_requested">Request changes</button><button class="danger" data-a="legal" data-id="${c.id}" data-d="rejected">Reject</button></div></div></div>` : ""}
  ${c.legal_decision_by ? `<p class="small">Legal: <strong>${esc(c.legal_decision_by)}</strong>, ${esc(c.legal_comment)}</p>` : ""}</div>`).join("")}
  <div class="card"><h3>Procurement Act 2023 (legal gate)</h3>
  <div class="row"><input id="act-by" style="width:220px" placeholder="Legal reviewer name"><button class="ghost sm" data-a="act" data-s="applies">Applies</button><button class="ghost sm" data-a="act" data-s="not_applicable">Does not apply</button></div></div>`;
};

TAB.Audit = async (p) => {
  const rows = await api(`/projects/${p.id}/audit?limit=300`);
  return `<div class="card"><h2>Audit log</h2><table><thead><tr><th>When</th><th>Actor</th><th>Action</th><th>Details</th></tr></thead><tbody>
  ${rows.map((r) => `<tr><td class="small">${when(r.created_at)}</td><td>${badge(r.actor, r.actor === "ai" ? "" : "gray")}</td><td><strong>${esc(r.action.replaceAll("_", " "))}</strong></td><td class="small muted">${esc(JSON.stringify(r.detail).slice(0, 220))}</td></tr>`).join("")}</tbody></table></div>`;
};

/* ------------------------------------------------------------------ actions */
const pid = () => S.pid;
const guard = (fn) => async (el) => { try { await fn(el); } catch (e) { flash(e.message, "err"); } };
const ACT = {
  tab: (el) => { S.drawer = el.dataset.t === "Overview" ? null : el.dataset.t; render(true); },
  popClose: () => { S.popKey = S.guide.key + S.guide.stage + S.p.pending_approvals.length; render(true); },
  closeDrawer: () => { S.drawer = null; render(true); },
  openStep: (el) => { S.drawer = STEPS[+el.dataset.i].tabs[0]; render(true); },
  voice: () => { V.on ? (stopVoice(), render(true)) : startVoice(); },
  say: async (el) => { await api(`/projects/${pid()}/chat`, "POST", { message: el.dataset.say }); render(true); },
  sendCode: guard(async () => { const r = await api(`/projects/${pid()}/manager-email`, "POST", { email: val("owner-email") }); S.tmp.codeSent = !r.verified; flash(r.verified ? "That email is already confirmed." : "A code is on its way. Type it in here, or reply to that email with it.", "ok"); render(true); }),
  confirmCode: guard(async () => { await api(`/projects/${pid()}/manager-email/confirm`, "POST", { code: val("owner-code") }); flash("Email confirmed. Approvals and progress will be emailed to you.", "ok"); render(true); }),
  saveTok: () => { localStorage.gmt_api = (val("tok-in") || "").trim(); render(true); },
  tokens: () => { const a = prompt("API token (leave blank if none)", tok.api); if (a !== null) localStorage.gmt_api = a; const l = prompt("Legal token (GMT legal team only)", tok.legal); if (l !== null) localStorage.gmt_legal = l; render(true); },
  editProject: guard(async (el) => { const n = prompt("Rename this purchase", el.dataset.name); if (n === null) return; if (n.trim().length < 2) { flash("Name must be at least 2 characters.", "warn"); return; } await api(`/projects/${el.dataset.id}`, "PATCH", { name: n.trim() }); render(true); }),
  addLot: guard(async (el) => { const n = prompt(`Name the new lot in "${el.dataset.pkg}"`, ""); if (n === null) return; if (n.trim().length < 2) { flash("Name must be at least 2 characters.", "warn"); return; } const p = await api("/projects", "POST", { name: n.trim(), package: el.dataset.pkg }); location.hash = `#/p/${p.id}`; }),
  setPackage: guard(async (el) => { const n = prompt("Put this purchase in a package (leave empty to remove). Lots of one package are shown together with a combined total.", el.dataset.pkg || ""); if (n === null) return; await api(`/projects/${el.dataset.id}`, "PATCH", { package: n.trim() }); render(true); }),
  completeProject: guard(async (el) => { if (!confirm("Mark this purchase as completed?")) return; await api(`/projects/${el.dataset.id}/complete`, "POST"); render(true); }),
  deleteProject: guard(async (el) => { if (!confirm(`Permanently delete "${el.dataset.name}" and all its documents, suppliers and emails? This cannot be undone.`)) return; await api(`/projects/${el.dataset.id}`, "DELETE"); if (S.pid == el.dataset.id) location.hash = "#/"; else render(true); }),
  createProject: async () => { if (val("np-name").trim().length < 2) { flash("Please enter a name for this purchase first.", "warn"); return; } const p = await api("/projects", "POST", { name: val("np-name"), package: val("np-pkg").trim() }); location.hash = `#/p/${p.id}`; },
  decide: async (el) => { await api(`/approvals/${el.dataset.id}/decide`, "POST", { decision: el.dataset.d }); render(true); },
  approveEmails: async (el) => {
    const a = (await api(`/projects/${pid()}/approvals`)).find((x) => x.id == el.dataset.id);
    const ids = [];
    for (const e of a.emails) {
      if (e.status !== "draft") continue;
      await api(`/emails/${e.id}`, "PATCH", { to_email: val("to-" + e.id), subject: val("sub-" + e.id), body: val("body-" + e.id) });
      if (chk(`pick-${a.id}-${e.id}`)) ids.push(e.id);
    }
    if (!ids.length) throw new Error("Tick at least one email to send, or use Reject all.");
    await api(`/approvals/${a.id}/decide`, "POST", { decision: "approved", data: { approved_email_ids: ids } });
    flash(`Approved ${ids.length} email(s). Sending with a 2 to 3 s gap…`, "ok");
  },
  discover: async () => { flash("Finding suppliers for you, this takes about two minutes. You can keep chatting meanwhile."); const r = await api(`/projects/${pid()}/vendors/discover?region=${document.getElementById("region")?.value || "uk"}`, "POST"); S.drawer = "Vendors"; flash(`Discovered ${r.added} vendors, enriched ${r.enriched}. ${r.warnings.join(" ")}`, r.added ? "ok" : "warn"); },
  chat: async () => { const t = val("chat-in").trim(); if (!t) return; await api(`/projects/${pid()}/chat`, "POST", { message: t }); render(true); },
  sheetDoc: async () => { await api(`/projects/${pid()}/documents/google-sheet`, "POST", { url: val("sheet-url"), kind: "technical" }); render(true); },
  toggleShare: async (el) => { await api(`/documents/${el.dataset.id}`, "PATCH", { approved_for_sharing: el.dataset.v === "true" }); render(true); },
  reextract: async () => { await api(`/projects/${pid()}/requirements/extract`, "POST"); render(true); },
  queueExtra: () => { const t = val("x-text").trim(); if (!t) return; (S.tmp.extra = S.tmp.extra || []).push({ category: val("x-cat"), text: t }); $("#x-text").value = ""; $("#extras").innerHTML = S.tmp.extra.map((e) => `<div class="small">${badge(e.category, "")} ${esc(e.text)}</div>`).join(""); },
  addReq: async () => { await api(`/projects/${pid()}/requirements`, "POST", { category: val("x-cat"), text: val("x-text"), non_negotiable: true }); render(true); },
  confirmReqs: async () => {
    const nda = document.querySelector("input[name=nda]:checked");
    if (!nda) throw new Error("Please answer whether an NDA is required.");
    await api(`/projects/${pid()}/requirements/confirm`, "POST", { requirements: [...document.querySelectorAll(".nn")].map((c) => ({ id: +c.dataset.id, non_negotiable: c.checked })), extra: S.tmp.extra || [], nda_required: nda.value === "1", nda_signed: chk("nda-signed"), shareable: shareVals() });
    S.tmp.extra = []; S.drawer = null; flash("Must-haves met.", "ok");
  },
  saveSettings: async () => { const nda = document.querySelector("input[name=nda]:checked"); await api(`/projects/${pid()}/settings`, "PATCH", { nda_required: nda ? nda.value === "1" : null, nda_signed: chk("nda-signed"), shareable: shareVals() }); flash("Saved.", "ok"); },
  sheetVendors: async () => { const r = await api(`/projects/${pid()}/documents/google-sheet`, "POST", { url: val("vsheet"), kind: "vendor_list" }); flash(`Imported ${(r.import || {}).added ?? 0} vendors.`, "ok"); },
  addVendor: async () => { await api(`/projects/${pid()}/vendors`, "POST", { name: val("nv-name"), website: val("nv-web"), email: val("nv-mail") }); render(true); },
  openVendor: (el) => { S.tmp.open = S.tmp.open == el.dataset.id ? null : +el.dataset.id; render(true); },
  vPrev: async (el) => { await api(`/vendors/${el.dataset.id}`, "PATCH", { previous_gmt_relationship: el.checked }); render(true); },
  vMail: async (el) => { await api(`/vendors/${el.dataset.id}`, "PATCH", { email: val("v-mail-" + el.dataset.id) }); flash("Email saved.", "ok"); },
  vStatus: async (el) => { await api(`/vendors/${el.dataset.id}`, "PATCH", { status: el.dataset.s }); render(true); },
  decisionPack: async () => {  // fetched with the access token (if any), then shown in a new tab ready to print
    const r = await fetch(`/api/projects/${pid()}/decision-pack`, { headers: tok.api ? { Authorization: "Bearer " + tok.api } : {} });
    if (!r.ok) throw new Error("Could not build the decision pack.");
    window.open(URL.createObjectURL(new Blob([await r.text()], { type: "text/html" })), "_blank");
  },
  openGates: async (el) => { const id = +el.dataset.v; S.tmp.gates = { ...(await api(`/projects/${pid()}/vendors/${id}/gates`)), vendorId: id }; render(true); },
  retry: () => render(true),
  showTok: () => { const i = document.getElementById("tok-in"), b = document.querySelector("[data-a=showTok]"); if (!i) return; const show = i.type === "password"; i.type = show ? "text" : "password"; if (b) b.textContent = show ? "Hide" : "Show"; },
  newPurchase: () => { S.tmp.newOpen = !S.tmp.newOpen; render(true); if (S.tmp.newOpen) setTimeout(() => { const el = document.getElementById("start"); if (el) el.scrollIntoView({ behavior: "smooth", block: "start" }); const n = document.getElementById("np-name"); if (n) n.focus(); }, 60); },
  toggleChat: () => { S.chatOpen = !S.chatOpen; render(true); if (S.chatOpen) setTimeout(() => { const i = document.getElementById("chat-in"); if (i) i.focus(); }, 80); },
  closeGates: () => { S.tmp.gates = null; render(true); },
  gateSet: async (el) => { const g = S.tmp.gates; S.tmp.gates = { ...(await api(`/projects/${pid()}/vendors/${g.vendorId}/gates`, "PUT", { answers: { [el.dataset.id]: { answer: el.dataset.v } } })), vendorId: g.vendorId }; render(true); },
  askGates: async () => { const r = await api(`/projects/${pid()}/questionnaire`, "POST"); flash(r.drafted ? `Drafted a compliance questionnaire for ${r.drafted} supplier(s). Open Review & approve to send it.` : "Every supplier that has replied has already answered, or none has replied yet.", r.drafted ? "ok" : "info"); },
  checkFigures: (el) => { S.tmp.qv = +el.dataset.v || null; render(true); },
  saveFigures: async (el) => {
    const n = (id) => (val(id) === "" ? undefined : Number(val(id)));
    await api(`/projects/${pid()}/vendors/${el.dataset.v}/quote`, "PUT", { price: n("q-price"), currency: val("q-cur").trim().toUpperCase(), delivery_days: n("q-del"), warranty_months: n("q-war"), annual_running_cost: n("q-run"), lifetime_years: n("q-yrs") });
    S.tmp.qv = null; flash("Figures saved and suppliers re-ranked.", "ok");
  },
  suggestLots: async () => { flash("Reading the requirements to suggest lots…"); S.tmp.lots = await api(`/projects/${pid()}/lots/proposal`); render(true); },
  dismissLots: () => { S.tmp.lots = null; render(true); },
  createLots: async () => {
    const lp = S.tmp.lots, lots = [];
    document.querySelectorAll(".lot-pick").forEach((c) => { if (c.checked) { const i = +c.dataset.i, name = (document.querySelector(`.lot-name[data-i="${i}"]`).value || "").trim(); if (name.length >= 2) lots.push({ name, requirement_ids: lp.lots[i].requirement_ids }); } });
    if (!lots.length) throw new Error("Tick at least one lot (each needs a name).");
    const r = await api(`/projects/${pid()}/lots/split`, "POST", { lots, shared_ids: lp.shared_ids });
    S.tmp.lots = null; location.hash = ""; setTimeout(() => flash(`Created ${r.lots.length} lots in “${r.package}”.`, "ok"), 80);
  },
  approvedAdd: async () => { if (val("ap-name").trim().length < 2) throw new Error("Enter the company name."); await api("/approved-suppliers", "POST", { name: val("ap-name").trim(), website: val("ap-web").trim() }); render(true); },
  approvedDel: async (el) => { await api(`/approved-suppliers/${el.dataset.id}`, "DELETE"); render(true); },
  setDeadline: guard(async (el) => { const d = prompt("When do you need the quotations by? (YYYY-MM-DD, empty to clear)", el.dataset.d || ""); if (d === null) return; await api(`/projects/${el.dataset.id}`, "PATCH", { rfq_deadline: d.trim() }); render(true); }),
  chase: async (el) => { const r = await api(`/projects/${el.dataset.id}/chase`, "POST"); flash(r.drafted ? `Drafted ${r.drafted} chaser(s). Open the purchase to review and approve them.` : "Nothing to chase right now.", r.drafted ? "ok" : "info"); },
  priority: async (el) => { await api(`/projects/${pid()}/priorities`, "PUT", { preset: el.dataset.k }); flash("Suppliers re-ranked.", "ok"); },
  rescore: async () => { await api(`/projects/${pid()}/vendors/rescore`, "POST"); render(true); },
  googleConnect: guard(async () => { const r = await api(`/projects/${pid()}/outreach/google/start`, "POST", { address: val("gm-addr") }); location.href = r.url; }),
  gmailInline: guard(async () => { const r = await api(`/projects/${pid()}/outreach/connect-gmail`, "POST", { address: val("gm-addr"), api_key: val("gm-key") }); flash(r.simulated ? "Saved, but without a Maton key emails are only recorded, never delivered." : "Gmail connected: " + r.address, r.simulated ? "warn" : "ok"); render(true); }),
  gmail: async () => { const r = await api(`/projects/${pid()}/outreach/connect-gmail`, "POST", { address: val("gmail"), api_key: val("gmail-key") }); flash(r.simulated ? "Connected in SIMULATED mode (no client Maton key saved, nothing will really be sent)." : "Connected: " + r.address, "ok"); render(true); },
  reuseGmail: guard(async (el) => { if (!confirm(`Use ${el.dataset.addr} (and its saved Maton key) for this purchase too?`)) return; await api(`/projects/${pid()}/outreach/gmail-reuse`, "POST", { from_project_id: +el.dataset.from, confirm: true }); flash("Gmail connected from your earlier purchase.", "ok"); render(true); }),
  budgetSet: guard(async () => { const n = parseFloat(String(val("bud-amt")).replace(/[^0-9.]/g, "")); if (!(n > 0)) { flash("Enter the budget ceiling as a number, or choose \"There is no budget ceiling\".", "warn"); return; }
    await api(`/projects/${pid()}/requirements`, "POST", { category: "budget", text: "Maximum budget " + n.toLocaleString("en-GB"), non_negotiable: true, constraint: { field: "price", op: "max", value: n } });
    await api(`/projects/${pid()}/settings`, "PATCH", { budget_confirmed: true }); flash("Budget confirmed. It stays internal and is never sent to suppliers.", "ok"); render(true); }),
  budgetNone: guard(async () => { await api(`/projects/${pid()}/settings`, "PATCH", { budget_confirmed: true }); flash("Recorded: no budget ceiling.", "ok"); render(true); }),
  cqSet: guard(async (el) => { await api(`/projects/${pid()}/settings`, "PATCH", { competing_quotes_configured: true, competing_quotes_allowed: el.dataset.v === "1" }); flash("Competing-quote policy saved.", "ok"); render(true); }),
  saveTpl: async () => { await api(`/projects/${pid()}/settings`, "PATCH", { email_template: val("tpl"), signature: val("sig") }); flash("Saved.", "ok"); },
  genTpl: async () => { await api(`/projects/${pid()}/outreach/template/generate`, "POST"); render(true); },
  openEmail: (el) => { S.tmp.email = S.tmp.email == el.dataset.id ? null : +el.dataset.id; render(true); },
  worker: async (el) => { flash("Running worker…"); await api(`/projects/${pid()}/workers/${el.dataset.w}/run`, "POST"); flash("Worker run finished.", "ok"); },
  researchRep: async () => { flash("Searching the public web for the shortlisted vendors…", "ok"); const r = await api(`/projects/${pid()}/vendors/research-reputation`, "POST"); flash("Done: " + Object.entries(r.researched).map(([n, k]) => n + " " + k).join(", "), "ok"); },
  exportXlsx: async () => {
    const h = tok.api ? { Authorization: "Bearer " + tok.api } : {};
    const r = await fetch(`/api/projects/${pid()}/export.xlsx`, { headers: h });
    if (!r.ok) { flash("Export failed", "bad"); return; }
    const a = document.createElement("a");
    a.href = URL.createObjectURL(await r.blob());
    a.download = (r.headers.get("Content-Disposition") || "").split('filename="')[1]?.replace('"', "") || "vendor_ranking.xlsx";
    a.click();
    flash("Excel saved to your downloads and to storage", "ok");
  },
  prepSel: async () => { await api(`/projects/${pid()}/prepare-selection`, "POST"); S.drawer = "Compare"; flash("Preparing comparison…", "ok"); },
  resumeMon: async () => { await api(`/projects/${pid()}/resume-monitoring`, "POST"); render(true); },
  saveBounds: async () => { await api(`/projects/${pid()}/negotiation`, "PUT", { approved: chk("b-ap"), topics: [...document.querySelectorAll(".b-topic:checked")].map((c) => c.dataset.t), max_discount_pct: +val("b-disc"), max_rounds: +val("b-rounds"), auto_send: chk("b-auto") }); flash("Boundaries saved and logged.", "ok"); },
  choose: async (el) => { if (!confirm(`Select ${el.dataset.n} as the preferred vendor? This records your decision; no purchase is made.`)) return; await api(`/approvals/${el.dataset.id}/decide`, "POST", { decision: "approved", data: { vendor_id: +el.dataset.v } }); S.drawer = null; flash("Vendor selected.", "ok"); },
  meeting: async () => { const r = await api(`/projects/${pid()}/vendors/${S.p.selected_vendor_id}/meeting`, "POST", { slots: val("slots").split("\n").map((s) => s.trim()).filter(Boolean) }); flash(`Meeting request drafted (approval #${r.approval_id}), approve it in Overview.`, "ok"); },
  legal: guard(async (el) => { if (!tok.legal) { flash("Only GMT legal can record this. Enter the legal token first (Settings > Access tokens).", "warn"); return; } await api(`/contracts/${el.dataset.id}/legal-decision`, "POST", { decision: el.dataset.d, by: val("lg-by"), comment: val("lg-c") }, { "X-Legal-Token": tok.legal }); flash("Decision recorded: " + el.dataset.d, "ok"); }),
  act: guard(async (el) => { if (!tok.legal) { flash("Only GMT legal can record this. Enter the legal token first (Settings > Access tokens).", "warn"); return; } await api(`/projects/${pid()}/legal-act`, "PUT", { status: el.dataset.s, by: val("act-by") }, { "X-Legal-Token": tok.legal }); render(true); }),
};
const shareVals = () => Object.fromEntries([...document.querySelectorAll(".share")].map((c) => [c.dataset.k, c.checked]));

document.addEventListener("click", (e) => {
  const el = e.target.closest("[data-a]");
  if (el && el.tagName !== "INPUT") { const f = ACT[el.dataset.a]; if (f) guard(f)(el); return; }
  const dz = e.target.closest(".dz");
  if (dz) { const fp = $("#filepick"); fp.onchange = () => { handleFiles(dz.dataset.drop, [...fp.files]); fp.value = ""; }; fp.click(); }
});
document.addEventListener("change", (e) => { const el = e.target; if (el.matches("input[data-a]") && el.type === "checkbox") guard(ACT[el.dataset.a])(el); });
document.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.id === "chat-in") guard(ACT.chat)(e.target); if (e.key === "Enter" && e.target.id === "tok-in") ACT.saveTok(); });
document.addEventListener("dragover", (e) => { const dz = e.target.closest(".dz"); if (dz) { e.preventDefault(); dz.classList.add("over"); } });
document.addEventListener("dragleave", (e) => { const dz = e.target.closest(".dz"); if (dz) dz.classList.remove("over"); });
document.addEventListener("drop", (e) => { const dz = e.target.closest(".dz"); if (dz) { e.preventDefault(); dz.classList.remove("over"); handleFiles(dz.dataset.drop, [...e.dataTransfer.files]); } });

async function handleFiles(kind, files) {
  try {
    if (kind === "approved") {
      const r = await upload("/approved-suppliers/import", files[0]);
      flash(`Added ${r.added} approved suppliers (${r.skipped} skipped). ${r.total} on the list.`, "ok");
      return;
    }
    if (kind === "start") {  // one drop: create the purchase from the file name, read the spec, open the new purchase
      const f = files[0]; if (!f) return;
      flash("Reading your specification…");
      const name = f.name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ").trim().slice(0, 120) || "New purchase";
      const p = await api("/projects", "POST", { name });
      const r = await upload(`/projects/${p.id}/documents`, f, { kind: "technical" });
      if (r.warning) flash(f.name + ": " + r.warning, "warn");
      location.hash = `#/p/${p.id}`;
      return;
    }
    for (const f of files) {
      if (kind === "docs") { const r = await upload(`/projects/${pid()}/documents`, f, { kind: "technical" }); if (r.warning) flash(f.name + ": " + r.warning, "warn"); }
      else if (kind === "template") await upload(`/projects/${pid()}/documents`, f, { kind: "template" });
      else if (kind === "vendors") { const r = await upload(`/projects/${pid()}/vendors/upload`, f); flash(r.error || `Imported ${r.added} vendors (${r.skipped} duplicates skipped).`, r.error ? "warn" : "ok"); }
      else if (kind === "contract") await upload(`/projects/${pid()}/contracts`, f);
    }
    render(true);
  } catch (e) { flash(e.message, "err"); }
}

route();
