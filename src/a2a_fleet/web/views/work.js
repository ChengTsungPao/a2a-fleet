// Work: everything the agents do, in one place. A thread is one agent session (its turns are
// tasks that resume it), a task on its own, or a conversation between agents (a room or a
// direct line). Turns that wait for an approval are listed first, decidable in one tap.

import { ACTIVE, ago, api, avatar, can, confirmButton, cost, dur, every, fill, forgetNodes, guard, h, hasArmed, meta, nodes,
         onlineNodes, option, pill, prefs, spoken, submitOnCtrlEnter, taskHref, tasksAcross, toast } from "../lib.js";

const FILTERS = [["all", "All"], ["running", "Running"], ["done", "Finished"]];
const threadHref = (node, key) => `#/work/${encodeURIComponent(node)}/${encodeURIComponent(key)}`;
// The thread a task belongs to, as the node computes it (see FleetService.thread_key).
export function threadOf(t) {
  const room = t.packet.labels?.conversation;
  if (room) return `#/rooms/${room}`;
  const sid = t.packet.resume_session || t.session_id;
  return threadHref(t.node, sid ? `${t.packet.agent}:${sid}` : `task:${t.id}`);
}

const decide = (t, decision, after) => guard(async () => {
  await api(`/tasks/${t.id}/approval`, { method: "POST", params: { node: t.node }, body: { decision } });
  toast(decision === "approve" ? "Approved" : "Rejected");
  forgetNodes();
  await after();
});

function approvalCard(t, after) {
  return h("div", { class: "card attention" },
    h("div", { class: "row" }, h("a", { href: threadOf(t), class: "title plain clamp", style: "flex:1 1 200px" }, t.packet.instruction),
      pill("pending_approval")),
    meta(`${t.packet.agent} on ${t.node}`, `by ${t.requester}`, `rule: ${t.policy_rule}`, ago(t.created_at)),
    h("div", { class: "meta mono" }, t.workdir),
    can("approve") ? h("div", { class: "actions" },
      h("button", { class: "primary", onclick: decide(t, "approve", after) }, "Approve"),
      confirmButton("Reject", "danger", decide(t, "reject", after))) : h("div", { class: "small muted" }, "Ask an admin to approve it."));
}

// Task threads (from every node) and conversations (hosted here) as one list of rows, and the
// machines whose threads could not be read (a node older than this page has no /threads).
async function rows(node) {
  const targets = node ? [node] : (await onlineNodes()).map((n) => n.name);
  const missed = [];
  const [threads, convs] = await Promise.all([
    Promise.all(targets.map((n) => api("/threads", { params: { node: n } }).catch(() => { missed.push(n); return []; })))
      .then((x) => x.flat()),
    api("/conversations").catch(() => [])]);
  const fromThreads = threads.map((t) => ({
    href: threadHref(t.node, t.key), title: t.title, at: t.last_at, preview: t.last_summary,
    status: t.in_use ? "running" : t.last_status, running: t.in_use || t.pending_approval.length > 0,
    agents: [t.agent], where: [t.node], count: t.turns, unit: "turn", kind: t.session_id ? null : "single task" }));
  const fromConvs = convs.filter((c) => !node || c.participants.some((p) => (p.node || c.host_node) === node)).map((c) => ({
    href: `#/rooms/${c.id}`, title: c.kind === "direct" ? c.participants[0].agent : c.topic, at: c.last_message?.ts || c.created_at,
    preview: c.last_message ? (c.kind === "direct" ? "" : `${c.last_message.author}: `) + spoken(c.last_message.text) : "",
    status: c.status, running: c.status === "running",
    agents: c.participants.map((p) => p.agent), where: [...new Set(c.participants.map((p) => p.node || c.host_node))], count: c.message_count, unit: "message",
    kind: c.kind === "direct" ? "direct line" : "room" }));
  return { list: [...fromThreads, ...fromConvs].sort((a, b) => b.at - a.at), missed: missed.sort() };
}

function rowCard(r) {
  const agents = [...new Set(r.agents)];
  // Finished is the normal case, so only the other states get a badge.
  const settled = r.status === "succeeded" || r.status === "completed";
  return h("a", { class: "item", href: r.href },
    h("span", { class: "avatars" + (agents.length > 1 ? " many" : "") }, agents.slice(0, 2).map(avatar)),
    h("span", { class: "item-body" },
      h("span", { class: "item-top" }, h("span", { class: "title ellipsis" }, r.title || "(no instruction)"), h("span", { class: "when" }, ago(r.at))),
      r.preview ? h("span", { class: "preview" }, r.preview) : null,
      h("span", { class: "item-meta" }, settled ? null : pill(r.status),
        h("span", {}, `${agents.join(" + ")} on ${r.where.join(", ")}`), h("span", {}, `${r.count} ${r.unit}${r.count === 1 ? "" : "s"}`),
        r.kind ? h("span", {}, r.kind) : null)));
}

// Rows under "Today", "Yesterday" and "Earlier", like an inbox.
function byDay(list) {
  const midnight = new Date().setHours(0, 0, 0, 0) / 1000;
  const label = (r) => (r.at >= midnight ? "Today" : r.at >= midnight - 86400 ? "Yesterday" : "Earlier");
  return ["Today", "Yesterday", "Earlier"].map((d) => [d, list.filter((r) => label(r) === d)]).filter(([, rows]) => rows.length)
    .map(([d, rows]) => [h("h2", {}, d), h("div", { class: "list" }, rows.map(rowCard))]);
}

async function listView(render) {
  const root = document.querySelector("#view");
  const list = await nodes();
  const nodeSel = h("select", { "aria-label": "Node" }, option("", "All machines"), list.map((n) => option(n.name)));
  nodeSel.value = prefs.get("w.node");
  let filter = prefs.get("w.filter", "all"), lastKey = null;
  const seg = h("div", { class: "seg", role: "group", "aria-label": "Show" });
  const needs = h("div"), note = h("div"), out = h("div");
  const draw = async (force) => {
    const [pending, all] = await Promise.all([tasksAcross(nodeSel.value, "pending_approval"), rows(nodeSel.value)]);
    // "Running" is everything not finished: working, queued, or waiting for an approval
    const shown = all.list.filter((r) => filter === "all" || (filter === "running") === r.running);
    const key = JSON.stringify([filter, all.missed, pending.map((t) => t.id), shown.map((r) => [r.href, r.status, r.count, ago(r.at)])]);
    if (force !== true && (key === lastKey || hasArmed(root))) return;
    lastKey = key;
    fill(seg, FILTERS.map(([v, label]) => h("button", { type: "button", "aria-pressed": String(v === filter),
      onclick: () => { filter = v; prefs.set("w.filter", v); draw(true); } }, label)));
    fill(note, all.missed.length ? h("div", { class: "banner warn" },
      `${all.missed.join(", ")} runs an older fleet, so its threads are not listed here. Update it (run the install script there again) and restart it.`) : null);
    fill(needs, pending.length ? [h("h2", {}, `Needs you (${pending.length})`), h("div", { class: "cards" }, pending.map((t) => approvalCard(t, () => draw(true))))] : null);
    fill(out, shown.length ? byDay(shown)
      : h("div", { class: "empty" }, filter === "all" ? "Nothing yet. Tap “New task” to give an agent some work." : "Nothing here."));
  };
  nodeSel.onchange = guard(() => { prefs.set("w.node", nodeSel.value); return draw(true); });
  render(h("div", { class: "pagehead" }, h("h1", {}, "Work"),
      can("run") ? h("a", { class: "btn", href: "#/rooms/new" }, "New conversation") : null),
    h("div", { class: "toolbar" }, seg, nodeSel), needs, note, out);
  await draw(true);
  every(5000, draw);
}

// ---- one thread: its turns as a chat, and a box to continue the session ----
function turn(t, redraw) {
  const active = ACTIVE.includes(t.status);
  const act = (path, body, done) => guard(async () => { await api(`/tasks/${t.id}/${path}`, { method: "POST", params: { node: t.node }, body }); toast(done); await redraw(); });
  return [
    h("div", { class: "bubble human" }, h("div", { class: "by" }, h("b", {}, t.requester)), h("div", { class: "summary" }, t.packet.instruction)),
    h("div", { class: "msg" }, avatar(t.packet.agent), h("div", { class: "bubble" },
      h("div", { class: "by" }, h("b", {}, t.packet.agent), h("span", { class: "muted" }, "on " + t.node), pill(t.status)),
      t.summary ? h("div", { class: "summary" }, t.summary) : null,
      t.error ? h("div", { class: "banner bad" }, t.error) : null,
      t.status === "queued" && t.meta?.waiting_for ? h("div", { class: "small muted" }, "Waiting for the session’s previous turn to finish.") : null,
      meta(dur(t), cost(t) != null ? "$" + cost(t).toFixed(4) : null, ago(t.created_at)),
      h("div", { class: "chips" },
        h("a", { class: "chip", href: taskHref(t) }, active ? "Live log →" : "Details & log →"),
        t.status === "pending_approval" && can("approve") ? [
          h("button", { class: "chip", onclick: decide(t, "approve", redraw) }, "Approve"),
          confirmButton("Reject", "chip", decide(t, "reject", redraw))] : null,
        active && can("run") ? confirmButton("Cancel", "chip", act("cancel", null, "Cancel requested")) : null))),
  ];
}

async function threadView(render, [node, key]) {
  const root = document.querySelector("#view");
  const head = h("div"), body = h("div", { class: "thread" });
  const say = h("textarea", { class: "say", placeholder: "Continue the session… (the agent remembers the earlier turns)", "aria-label": "Message", rows: 2 });
  let last = null, lastKey = null, sid = null;
  const draw = async () => {
    const th = await api("/thread", { params: { key, node } });
    if (th.key !== key) { key = th.key; history.replaceState(null, "", threadHref(node, key)); }
    const tasks = th.tasks;
    last = tasks[tasks.length - 1];
    const stamp = JSON.stringify(tasks.map((t) => [t.id, t.status, t.summary, t.error, t.meta?.waiting_for]));
    if (stamp === lastKey || hasArmed(root)) return;
    lastKey = stamp;
    sid = tasks.map((t) => t.session_id || t.packet.resume_session).reverse().find(Boolean) || null;
    fill(head,
      h("a", { href: "#/work", class: "small back" }, "← Work"),
      h("h1", { class: "clamp" }, tasks[0].packet.instruction),
      meta(`${last.packet.agent} on ${node}`, `${tasks.length} ${tasks.length === 1 ? "turn" : "turns"}`, last.workdir,
        sid ? h("span", { class: "mono" }, `session ${sid}`) : "no session (this agent does not keep one)"));
    fill(body, tasks.flatMap((t) => turn(t, draw)));
    composer.hidden = !(sid && can("run"));
  };
  const sendButton = h("button", { class: "primary" }, "Send");
  const send = guard(async () => {
    const text = say.value.trim();
    if (!text || !last || !sid || sendButton.disabled) return;
    sendButton.disabled = true;  // a double tap must not start two turns
    try {
      await api("/tasks", { method: "POST", body: { target_node: node, agent: last.packet.agent, workdir: last.workdir,
        instruction: text, resume_session: sid } });
      say.value = ""; lastKey = null;
    } finally { sendButton.disabled = false; }
    await draw();
  });
  submitOnCtrlEnter(say);
  const composer = h("form", { class: "composer", onsubmit: (e) => { e.preventDefault(); send(); } },
    say, h("div", { class: "row" }, h("span", { class: "small muted", style: "flex:1" }, "Same agent, same session. If a turn is running, this one waits for it."),
      sendButton));
  render(head, body, composer);
  await draw();
  every(2000, async () => { if (ACTIVE.includes(last?.status)) await draw(); });
}

export const view = (render, args) => (args.length >= 2 ? threadView(render, args) : listView(render));
