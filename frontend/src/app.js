import { ConversationAgent, BrowserAudioInterface, InteractionType } from "sarvam-conv-ai-sdk/browser";

// Languages enabled on the Sarvam agent. A retailer whose preferred language isn't
// here starts in the agent's default language and can switch mid-call.
const AGENT_LANGUAGES = ["Hindi", "English"];

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const inr = (n) => "₹" + Number(n).toLocaleString("en-IN", { maximumFractionDigits: 2 });

let cfg = null, plan = [], selected = null, filter = "call";
let agent = null, callId = null, poller = null, preview = null;

async function api(path) {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json();
}

// ------------------------------------------------------------ call plan

const FILTERS = { call: "To call", all: "All", skip: "Skipped" };

function renderFilters() {
  $("filters").innerHTML = Object.entries(FILTERS)
    .map(([k, v]) => `<button data-f="${k}" class="${k === filter ? "on" : ""}">${v}</button>`).join("");
  $("filters").querySelectorAll("button").forEach((b) => b.onclick = () => { filter = b.dataset.f; renderFilters(); renderPlan(); });
}

function renderPlan() {
  const rows = plan.filter((r) =>
    filter === "all" ? true : filter === "skip" ? r.status === "skip" : ["priority", "call"].includes(r.status));
  $("plan").innerHTML = rows.map((r) => `
    <div class="r ${selected?.retailer_id === r.retailer_id ? "sel" : ""}" data-id="${r.retailer_id}">
      <div class="top"><span class="name">${esc(r.shop_name)}</span><span class="tag ${r.status}">${r.status}</span></div>
      <div class="meta">${r.retailer_id} · ${esc(r.city)} · ${esc(r.language)} · ${esc(r.segment)}</div>
      <div class="meta">${esc(r.reason)}${r.open_complaints ? ` · ⚠ ${r.open_complaints} open complaint` : ""}</div>
      <div class="meta">Window ${esc(r.window)} ${r.in_window ? "· <b>in window now</b>" : ""}</div>
    </div>`).join("") || `<div class="empty">No retailers.</div>`;
  $("plan").querySelectorAll(".r").forEach((el) => el.onclick = () => select(el.dataset.id));
}

async function loadPlan() {
  plan = (await api("/api/plan")).retailers;
  renderPlan();
}

async function select(id) {
  if (agent) return; // don't switch mid-call
  selected = plan.find((r) => r.retailer_id === id);
  renderPlan();
  const dnc = selected.status === "skip";
  $("who").innerHTML = `<b>${esc(selected.shop_name)}</b> <span class="hint">${id} · ${esc(selected.city)} · prefers ${esc(selected.language)}</span>`;
  $("callBtn").disabled = !cfg?.configured || dnc;
  $("callBtn").title = dnc ? selected.reason : "";
  $("transcript").innerHTML = dnc ? `<div class="empty">Not callable: ${esc(selected.reason)}.</div>` : "";
  preview = await api(`/api/retailers/${id}/preview`);
  renderSide(null);
}

// ------------------------------------------------------------ side panel

function renderBrief() {
  if (!preview) return "";
  const rows = preview.focus_items.map((l) => `<tr><td>${esc(l.product)}${l.stock !== "ok" ? ` <span class="tag ${l.stock === "out_of_stock" ? "skip" : "priority"}">${l.stock.replace(/_/g, " ")}</span>` : ""}</td>
      <td class="n">${l.last_order_qty}</td><td class="n">${l.suggested_qty}</td></tr>`).join("");
  const cs = preview.cross_sell;
  return `<section class="blk"><h3><span class="ms">campaign</span>What the agent will pitch</h3>
    <table><tr><th>Product</th><th class="n">Last</th><th class="n">Suggest</th></tr>${rows}</table>
    <p class="hint">Cross-sell: ${cs ? `${esc(cs.product)} × ${cs.suggested_qty}: ${esc(cs.reason)}` : "none (label: " + esc(preview.cross_sell_label) + ")"}</p>
    <p class="hint">Distributor ${preview.distributor_id} · typical order ${inr(preview.typical_order_value_inr)}</p></section>`;
}

function renderSide(state) {
  let html = "";
  if (state?.order) {
    const o = state.order;
    html += `<section class="blk"><div class="order"><b><span class="ms">check_circle</span> Order ${esc(o.order_id)} confirmed</b><br>
      ${o.lines.length} lines · ${inr(o.order_value_inr)} · sent to distributor ${esc(o.distributor_id)}</div>
      <h3 style="margin-top:10px">Order record (distributor JSON)</h3><pre>${esc(JSON.stringify(o, null, 2))}</pre></section>`;
  } else if (state) {
    const cart = state.cart || [];
    const total = cart.reduce((a, c) => a + c.line, 0);
    html += `<section class="blk"><h3>Cart ${state.call?.Readback_At ? '<span class="tag call">read back</span>' : ""}</h3>
      ${cart.length ? `<table><tr><th>Product</th><th class="n">Qty</th><th class="n">Value</th></tr>
        ${cart.map((c) => `<tr><td>${esc(c.product)}</td><td class="n">${c.qty}</td><td class="n">${inr(c.line)}</td></tr>`).join("")}
        <tr class="total"><td>Total</td><td></td><td class="n">${inr(total)}</td></tr></table>`
        : `<p class="hint">Empty: items appear as the retailer orders.</p>`}</section>`;
  }
  if (state) {
    const rec = state.records || {};
    const lines = [];
    (rec.Callbacks || []).forEach((r) => lines.push(`<div class="rec"><b>Callback</b> ${esc(r.Requested_Text || "")} · ${esc(r.Reason || "")}</div>`));
    (rec.Complaints || []).forEach((r) => lines.push(`<div class="rec"><b>Complaint</b> (${esc(r.Category)}) ${esc(r.Description)}</div>`));
    (rec.Escalations || []).forEach((r) => lines.push(`<div class="rec"><b>Escalated</b> ${esc(r.Reason)}</div>`));
    (rec.Market_Insights || []).forEach((r) => lines.push(`<div class="rec"><b>Insight</b> ${esc(r.Insight_Type)} ${esc(r.Brand || "")}: ${esc(r.Details)}</div>`));
    (rec.DNC_Requests || []).forEach((r) => lines.push(`<div class="rec"><b>Do-not-call</b> ${esc(r.Note || "")}</div>`));
    const outcome = state.call?.Outcome ? `<span class="tag">${esc(state.call.Outcome)}</span>` : "";
    if (lines.length || outcome) html += `<section class="blk"><h3>Outcome ${outcome}</h3>${lines.join("")}</section>`;
    if (state.tool_calls?.length) {
      html += `<section class="blk"><h3><span class="ms">terminal</span>Backend tool calls</h3>${state.tool_calls.map((t) =>
        `<div class="tl"><span class="${t.response?.ok === false ? "no" : "ok"}">${t.response?.ok === false ? "✗" : "✓"}</span> ${esc(t.tool)}${toolArgs(t)}${t.response?.ok === false && t.response.message ? ` → ${esc(t.response.message).slice(0, 90)}` : ""}</div>`).join("")}</section>`;
    }
  }
  html += renderBrief();
  $("side").innerHTML = html || `<div class="empty">Brief and order details appear here.</div>`;
}

function toolArgs(t) {
  const r = t.request || {};
  const a = ["product", "quantity", "unit", "is_correct_person", "category", "when", "reason"]
    .filter((k) => r[k] !== undefined && r[k] !== null && r[k] !== "").map((k) => `${k}=${r[k]}`);
  return a.length ? ` <span class="hint">(${esc(a.join(", "))})</span>` : "";
}

async function poll() {
  if (!callId) return;
  try { renderSide(await api(`/api/calls/${encodeURIComponent(callId)}/state`)); } catch { /* keep polling */ }
}

// ------------------------------------------------------------ the call

function setState(text, live) {
  $("state").innerHTML = `<span class="dot ${live ? "live" : ""}"></span>${esc(text)}${callId ? ` · <span class="hint">${esc(callId)}</span>` : ""}`;
}

function addMsg(role, text) {
  const div = document.createElement("div");
  div.className = `msg ${role}`;
  div.innerHTML = role === "tool" ? esc(text) : `<span class="who">${role === "bot" ? "Agent (Aparna)" : "Retailer (you)"}</span>${esc(text)}`;
  $("transcript").appendChild(div);
  $("transcript").scrollTop = $("transcript").scrollHeight;
}

async function startCall() {
  if (!selected || agent) return;
  $("transcript").innerHTML = "";
  $("callBtn").disabled = true;
  setState("Connecting…", false);
  const lang = AGENT_LANGUAGES.includes(selected.language) ? selected.language : undefined;
  agent = new ConversationAgent({
    apiKey: "",              // key is added server-side by /api/sarvam proxy
    baseUrl: "/api/sarvam/",
    config: {
      org_id: cfg.org_id, workspace_id: cfg.workspace_id, app_id: cfg.app_id,
      user_identifier: selected.retailer_id, user_identifier_type: "custom",
      interaction_type: InteractionType.CALL,
      input_sample_rate: 16000, output_sample_rate: 16000,
      agent_variables: { retailer_id: selected.retailer_id, shop_name: selected.shop_name },
      ...(lang ? { initial_language_name: lang } : {}),
    },
    audioInterface: new BrowserAudioInterface(),
    transcriptCallback: async (m) => {
      const role = String(m.role).toLowerCase().includes("user") ? "user" : "bot";
      if (m.content?.trim()) addMsg(role, m.content);
    },
    eventCallback: async (ev) => {
      if (ev?.type === "server.event.tool_call") addMsg("tool", `⚙ ${ev.tool_name || ev.name || "tool call"}`);
      if (ev?.type === "server.event.language_change") addMsg("tool", `🌐 language → ${ev.language_name || ev.language || ""}`);
    },
    stateCallback: (s) => setState(String(s).toLowerCase(), true),
    endCallback: async () => finish(),
  });
  try {
    await agent.start();
    const ok = await agent.waitForConnect(15);
    if (!ok) throw new Error("Timed out connecting to the agent");
    callId = agent.getInteractionId();
    setState("Connected", true);
    $("endBtn").style.display = "";
    poller = setInterval(poll, 1000);
  } catch (e) {
    addMsg("tool", `Could not start the call: ${e.message || e}`);
    await finish();
  }
}

async function finish() {
  if (!agent) return;
  const a = agent; agent = null;
  try { await a.stop(); } catch { /* already stopped */ }
  $("endBtn").style.display = "none";
  $("callBtn").disabled = !selected;
  setState("Call ended", false);
  clearInterval(poller);
  // The end-of-call hook lands a moment later; refresh a few more times.
  for (const ms of [800, 2500, 6000]) setTimeout(poll, ms);
  setTimeout(loadPlan, 2500);
}

// ------------------------------------------------------------ boot

$("callBtn").onclick = startCall;
$("endBtn").onclick = finish;
(async () => {
  cfg = await api("/api/config");
  if (!cfg.configured) $("cfgwarn").innerHTML = `<div class="warnbox">SARVAM_APP_ID is not set in .env, so calls are disabled.</div>`;
  renderFilters();
  await loadPlan();
})();
