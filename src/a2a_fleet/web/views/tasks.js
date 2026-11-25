// Tasks: the list across nodes, and one task with its result and live log.

import { ACTIVE, ago, api, can, confirmButton, dur, every, fill, guard, h, hasArmed, meta, nodes, option, pill, prefs, taskHref, tasksAcross, toast } from "../lib.js";

// What the run cost, for any harness; tasks stored before cost_usd existed kept it in meta.
const cost = (t) => t.cost_usd ?? t.meta?.total_cost_usd ?? null;

const STATUSES = ["running", "queued", "pending_approval", "succeeded", "failed", "cancelled", "rejected", "timed_out", "expired", "interrupted"];

export function taskCard(t) {
  return h("a", { class: "card", href: taskHref(t) },
    h("div", { class: "row" }, h("span", { class: "title clamp", style: "flex:1 1 200px" }, t.packet.instruction), pill(t.status)),
    meta(`${t.packet.agent} on ${t.node}`, `by ${t.requester}`, ago(t.created_at), dur(t)),
    t.summary ? h("div", { class: "small muted clamp", style: "margin-top:6px" }, t.summary) : null);
}

async function listView(render) {
  const list = await nodes();
  const nodeSel = h("select", { id: "f-node", "aria-label": "Node" }, option("", "All nodes"), list.map((n) => option(n.name)));
  const statusSel = h("select", { id: "f-status", "aria-label": "Status" }, option("", "Any status"), STATUSES.map((s) => option(s, s.replace("_", " "))));
  nodeSel.value = prefs.get("f.node"); statusSel.value = prefs.get("f.status");
  const out = h("div", { class: "cards" });
  const draw = async () => {
    const tasks = await tasksAcross(nodeSel.value, statusSel.value);
    fill(out, tasks.length ? tasks.map(taskCard) : h("div", { class: "empty" }, "No tasks yet. Tap “New task” to delegate one."));
  };
  nodeSel.onchange = statusSel.onchange = guard(() => { prefs.set("f.node", nodeSel.value); prefs.set("f.status", statusSel.value); return draw(); });
  render(h("h1", {}, "Tasks"), h("div", { class: "grid2", style: "margin-bottom:12px" }, nodeSel, statusSel), out);
  await draw();
  every(5000, draw);
}

// Turn agent event streams (Claude stream-json, Codex --json, Antigravity stream-json) into readable lines.
function prettyLine(line) {
  if (!line.startsWith("{")) return [line + "\n"];
  let ev; try { ev = JSON.parse(line); } catch { return [line + "\n"]; }
  const span = (cls, text) => h("span", { class: cls }, text + "\n");
  const brief = (o) => { const s = typeof o === "string" ? o : JSON.stringify(o); return s.length > 160 ? s.slice(0, 160) + "…" : s; };
  if (ev.event) {  // Antigravity
    const step = ev.step_update;
    if (ev.event === "init") return [span("sys", `session ${ev.conversation_id || ""} started`)];
    if (step?.step_type === "agent_response" && step.text_delta) return [step.text_delta];
    if (step?.state === "DONE" && !["agent_response", "user_input", "system_message"].includes(step.step_type)) return [span("tool", `▸ ${step.step_type}`)];
    return [];
  }
  if (ev.type === "system") return ev.subtype === "init" ? [span("sys", `session ${ev.session_id || ""} started (${ev.model || "agent"})`)] : [];
  if (ev.type === "assistant" && ev.message?.content) return ev.message.content.flatMap((c) =>
    c.type === "text" ? [c.text + "\n"] : c.type === "tool_use" ? [span("tool", `▸ ${c.name} ${brief(c.input)}`)] : []);
  if (["user", "result", "stream_event", "rate_limit_event"].includes(ev.type)) return [];
  if (ev.type === "thread.started") return [span("sys", `session ${ev.thread_id} started`)];
  if (ev.type === "item.completed" && ev.item) {
    const it = ev.item;
    if (it.type === "agent_message") return [it.text + "\n"];
    if (it.type === "command_execution") return [span("tool", `▸ ${brief(it.command)}`)];
    return [span("sys", `· ${it.type}`)];
  }
  if (ev.type?.startsWith("turn.") || ev.type?.startsWith("item.")) return [];
  return [span("sys", brief(ev))];
}

// A log pane that follows the task: appends as bytes arrive, readable or raw.
// Pulls run one at a time; switching views bumps `gen` so a reply to an older pull is dropped.
const CHUNKS_PER_PULL = 20;
function logPane(id, node) {
  let offset = 0, raw = false, buffer = "", gen = 0, queue = Promise.resolve(), finished = false;
  const el = h("pre", { class: "log", tabIndex: 0 });
  const append = (text) => {
    const stick = el.scrollTop + el.clientHeight >= el.scrollHeight - 30;  // only follow if already at the bottom
    buffer += text;
    const lines = buffer.split("\n"); buffer = lines.pop();
    for (const line of lines) el.append(...(raw ? [line + "\n"] : prettyLine(line)));
    if (stick) el.scrollTop = el.scrollHeight;
  };
  // Shown when a finished task's log is longer than one pull.
  const more = h("button", { class: "link", hidden: true, onclick: guard(() => pull()) }, "Load more of the log");
  const pullOnce = async () => {
    const mine = gen;
    more.hidden = true;
    for (let i = 0; i < CHUNKS_PER_PULL; i++) {
      const c = await api(`/tasks/${id}/log`, { params: { node, offset } });
      if (mine !== gen) return;
      offset = c.next_offset; if (c.text) append(c.text);
      if (c.eof) { if (buffer) append("\n"); return; }
      if (!c.text) return;
    }
    more.hidden = !finished;  // a running task's next poll continues where this one stopped
  };
  // `done`: the task has finished, so nothing will poll again after this pull.
  const pull = (done = finished) => {
    finished = done;
    const run = queue.catch(() => {}).then(pullOnce);
    queue = run;
    return run;
  };
  const toggle = h("button", { class: "link", onclick: guard(async () => {
    raw = !raw; toggle.textContent = raw ? "Show readable" : "Show raw";
    gen++; offset = 0; buffer = ""; el.replaceChildren(); await pull();
  }) }, "Show raw");
  return { el, toggle, more, pull };
}

function detailsList(t, open) {
  const p = t.packet;
  const rows = [["Task", t.id], ["Workdir", t.workdir], ["Session", t.session_id], ["Exit code", t.exit_code], ["Policy rule", t.policy_rule],
    ["Memory", p.memory_ref.join(", ")], ["Resumed from", p.resume_session], ["Waiting for", t.status === "queued" ? t.meta?.waiting_for : null],["Conversation", p.labels?.conversation],
    ["Approval", t.approval && `${t.approval.decision} by ${t.approval.decided_by}${t.approval.reason ? " — " + t.approval.reason : ""}`],
    ["Cost", cost(t) != null ? "$" + cost(t).toFixed(4) : null]];
  return h("details", { open }, h("summary", {}, "Details"), h("dl", { class: "kv card", style: "margin-top:8px" },
    rows.filter(([, v]) => v != null && v !== "").flatMap(([k, v]) => [h("dt", {}, k), h("dd", { class: "mono" }, String(v))])));
}

async function detailView(render, [id, node]) {
  let lastStatus = null, lastKey = null, durEl = null;
  const head = h("div"), log = logPane(id, node);
  const act = (path, body, done) => guard(async () => { await api(`/tasks/${id}/${path}`, { method: "POST", params: { node }, body }); toast(done); await draw(); });
  const composeHref = (t, extra = "") => `#/new?node=${encodeURIComponent(t.node)}&agent=${encodeURIComponent(t.packet.agent)}&workdir=${encodeURIComponent(t.workdir || "")}${extra}`;

  const draw = async () => {
    const t = await api(`/tasks/${id}`, { params: { node } });
    // Rebuild the summary only when something it shows changed (the run time is updated in
    // place), and never while a "tap again to confirm" button is waiting for its second tap.
    const key = JSON.stringify([t.status, t.error, t.summary, t.session_id, t.exit_code, t.approval, cost(t), ago(t.created_at)]);
    if (key === lastKey || hasArmed(head)) {
      if (durEl) durEl.textContent = dur(t) || "";
    } else {
      lastKey = key; lastStatus = t.status;
      const p = t.packet, active = ACTIVE.includes(t.status), room = p.labels?.conversation;
      const open = !!head.querySelector("details")?.open;
      durEl = h("span", {}, dur(t) || "");
      fill(head,
        h("div", { class: "row" }, h("a", { href: room ? `#/rooms/${room}` : "#/tasks", class: "small" }, room ? "← Conversation" : "← Tasks"), pill(t.status)),
        h("div", { class: "card", style: "margin-top:10px" }, h("div", { class: "summary clamp-long" }, p.instruction),
          meta(`${p.agent} on ${t.node}`, `by ${t.requester}`, ago(t.created_at), durEl)),
        t.status === "pending_approval" ? h("div", { class: "banner warn" }, `Needs approval (rule “${t.policy_rule}”).`,
          can("approve") ? h("div", { class: "actions" },
            h("button", { class: "primary", onclick: act("approval", { decision: "approve" }, "Approved") }, "Approve"),
            confirmButton("Reject", "danger", act("approval", { decision: "reject" }, "Rejected"))) : " Ask an admin to approve it.") : null,
        t.error ? h("div", { class: "banner bad" }, t.error) : null,
        t.summary ? [h("h2", {}, "Result"), h("div", { class: "card summary" }, t.summary)] : null,
        can("run") ? h("div", { class: "actions" },
          active ? confirmButton("Cancel task", "danger", act("cancel", null, "Cancel requested")) : null,
          t.session_id ? h("button", { onclick: () => { location.hash = composeHref(t, "&resume=" + t.session_id); } }, "Continue this session") : null,
          !active ? h("button", { onclick: () => { prefs.set("draft", p.instruction); location.hash = composeHref(t); } }, "Run again") : null) : null,
        detailsList(t, open));
    }
    await log.pull(!ACTIVE.includes(t.status));
  };
  // On a wide screen the log sits beside the summary; on a phone it follows it.
  render(h("div", { class: "split" }, head,
    h("div", { class: "side" }, h("div", { class: "row" }, h("h2", {}, "Log"), log.toggle), log.el, log.more)));
  await draw();
  every(1500, async () => { if (ACTIVE.includes(lastStatus)) await draw(); });
}

export const view = (render, args, query) => (args.length ? detailView(render, args, query) : listView(render));
