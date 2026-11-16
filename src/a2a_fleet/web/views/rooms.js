// Rooms: conversations between agents, possibly on different machines and
// different harnesses. List, start, and a chat view a human can join.

import { ago, api, can, chatAgents, confirmButton, every, fill, guard, h, meta, onlineNodes, option, pill, submitOnCtrlEnter, toast } from "../lib.js";

const who = (p, host) => `${p.agent} on ${p.node || host}`;
// Speakers who are not participants: "human:<token>" (this UI, the CLI) or
// "agent:<token>" (an interactive harness using ask_agent).
const outside = (author) => {
  const [kind, name] = author.split(":");
  return name && (kind === "human" || kind === "agent") ? { kind, name } : null;
};

// ---- list ----
async function listView(render) {
  const draw = async () => {
    const convs = await api("/conversations");
    render(h("h1", {}, "Conversations"),
      h("p", { class: "muted small" }, "Agents on your machines talk to each other, each turn governed like any task."),
      convs.length ? h("div", { class: "cards" }, convs.map((c) => h("a", { class: "card", href: `#/rooms/${c.id}` },
        h("div", { class: "row" }, h("span", { class: "title clamp", style: "flex:1 1 200px" }, c.topic), pill(c.status)),
        h("div", { class: "chips" }, c.kind === "direct" ? h("span", { class: "chip label" }, "direct line") : null,
          c.participants.map((p) => h("span", { class: "chip" }, `${p.name} · ${who(p, c.host_node)}`))),
        meta(`turn ${c.turn}/${c.max_turns}`, `by ${c.requester}`, ago(c.created_at)),
        c.last_message ? h("div", { class: "small muted clamp", style: "margin-top:6px" }, `${c.last_message.author}: ${c.last_message.text}`) : null)))
        : h("div", { class: "empty" }, "No conversations yet. Tap “New conversation” to put two agents in a room."));
  };
  await draw();
  every(5000, draw);
}

// ---- start ----
function participantRow(list, preset, onRemove) {
  const name = h("input", { placeholder: "name", value: preset.name, required: true, "aria-label": "Participant name", autocapitalize: "off" });
  const node = h("select", { "aria-label": "Node" }, option("auto", "Auto"), list.map((n) => option(n.name)));
  const agent = h("select", { "aria-label": "Agent" });
  const role = h("input", { placeholder: "role (optional), e.g. writes the code", value: preset.role || "", "aria-label": "Role" });
  const sync = () => {
    const n = list.find((x) => x.name === node.value);
    const names = n ? chatAgents(n).map((a) => a.name) : [...new Set(list.flatMap((x) => chatAgents(x).map((a) => a.name)))];
    const keep = agent.value || preset.agent;
    fill(agent, names.map((a) => option(a)));
    if (names.includes(keep)) agent.value = keep;
  };
  if (list.some((n) => n.name === preset.node)) node.value = preset.node;
  node.onchange = sync; sync();
  const el = h("div", { class: "card participant" },
    h("div", { class: "grid3" }, name, node, agent), role,
    h("button", { type: "button", class: "link", onclick: () => onRemove(row) }, "Remove"));
  const row = { el, value: () => ({ name: name.value.trim(), node: node.value, agent: agent.value, role: role.value.trim() }) };
  return row;
}

async function newView(render) {
  const list = await onlineNodes();
  // Default: two different harnesses, on two machines when there are two.
  const has = (n, a) => chatAgents(n).some((x) => x.name === a);
  const first = list.find((n) => has(n, "claude")) || list[0];
  const second = list.find((n) => n !== first && has(n, "codex")) || list.find((n) => has(n, "codex")) || first;
  let rows = [];
  const box = h("div");
  const redraw = () => fill(box, rows.map((r) => r.el));
  const remove = (row) => { if (rows.length > 2) { rows = rows.filter((r) => r !== row); redraw(); } else toast("A conversation needs at least two participants"); };
  const add = (preset) => { rows.push(participantRow(list, preset, remove)); redraw(); };
  add({ name: "claude", node: first?.name, agent: "claude" });
  add({ name: "codex", node: second?.name, agent: has(second || {agents: []}, "codex") ? "codex" : "claude" });

  const topic = h("textarea", { id: "r-topic", required: true, placeholder: "What should they work out together? e.g. Design the retry policy for the upload API, then agree on the test cases." });
  const turns = h("input", { id: "r-turns", type: "number", min: 1, max: 100, value: 6 });
  const submit = h("button", { class: "primary" }, "Start conversation");
  render(h("form", { class: "narrow", onsubmit: guard(async (e) => {
    e.preventDefault(); submit.disabled = true;
    try {
      const c = await api("/conversations", { method: "POST", body: { topic: topic.value, participants: rows.map((r) => r.value()), max_turns: Number(turns.value) } });
      location.hash = `#/rooms/${c.id}`;
    } finally { submit.disabled = false; }
  }) },
    h("h1", {}, "New conversation"),
    h("label", { htmlFor: "r-topic" }, "Goal"), topic,
    h("h2", {}, "Participants · they speak in this order"), box,
    h("button", { type: "button", onclick: () => add({ name: "agent" + (rows.length + 1), node: first?.name, agent: "claude" }) }, "Add participant"),
    h("label", { htmlFor: "r-turns" }, "Stop after this many messages"), turns,
    h("div", { class: "actions" }, h("button", { type: "button", onclick: () => history.back() }, "Back"), submit)));
}

// ---- one conversation ----
async function roomView(render, id) {
  const head = h("div"), thread = h("div", { class: "thread" }), status = h("div");
  const text = submitOnCtrlEnter(h("textarea", { id: "r-say", class: "say", placeholder: "Add your own message…", rows: 2 }));
  const more = h("select", { id: "r-more", "aria-label": "Then continue" }, option("0", "Just add it"), [2, 4, 8].map((n) => option(String(n), `+${n} turns`)));
  const send = h("button", { class: "primary" }, "Send");
  const composer = h("form", { class: "composer", onsubmit: guard(async (e) => {
    e.preventDefault();
    if (!text.value.trim() || send.disabled) return;
    send.disabled = true;
    try {
      // On a direct line every message asks for exactly one answer.
      await api(`/conversations/${id}/messages`, { method: "POST", body: { text: text.value, more_turns: direct ? 1 : Number(more.value) } });
      text.value = ""; more.value = "0"; shown = -1; toBottom = true;
    } finally { send.disabled = false; }
    await draw();
  }) }, text, h("div", { class: "row" }, more, send));
  // toBottom: scroll to the newest message on the next draw (first view, and after sending).
  let shown = -1, running = true, direct = false, toBottom = true, headKey = null;
  // Built once and only shown or hidden, so a poll never resets its "tap again" state.
  const stop = h("div", { class: "actions", hidden: true },
    confirmButton("Stop conversation", "danger", async () => { await api(`/conversations/${id}/stop`, { method: "POST" }); await draw(); }));

  const bubble = (m, c) => {
    const out = outside(m.author);
    const p = c.participants.find((x) => x.name === m.author);
    return h("div", { class: "bubble " + (out ? "human" : "p" + (c.participants.indexOf(p) % 4)) },
      h("div", { class: "by" }, h("b", {}, out ? `${out.name} (${out.kind === "agent" ? "harness" : "person"})` : m.author),
        p ? h("span", { class: "muted" }, " · " + who({ ...p, node: m.node || p.node }, c.host_node)) : null,
        m.task_id ? h("a", { href: `#/tasks/${m.task_id}/${encodeURIComponent(m.node || c.host_node)}`, class: "muted" }, "log") : null),
      h("div", { class: "summary" }, m.text));
  };

  const draw = async () => {
    const c = await api(`/conversations/${id}`);
    // Follow new messages only if the reader is already at the bottom (measured before any change).
    const stick = window.innerHeight + window.scrollY >= document.body.scrollHeight - 80;
    const grew = c.messages.length !== shown;
    running = c.status === "running";
    direct = c.kind === "direct";
    more.hidden = direct;
    const key = JSON.stringify([c.status, c.turn, c.max_turns, c.topic, c.participants, ago(c.created_at)]);
    if (key !== headKey) { headKey = key; fill(head,
      h("div", { class: "row" }, h("a", { href: "#/rooms", class: "small" }, "← Conversations"), pill(c.status)),
      h("div", { class: "card", style: "margin-top:10px" }, h("div", { class: "summary clamp-long" }, c.topic),
        meta(direct ? "direct line" : `turn ${c.turn}/${c.max_turns}`, `by ${c.requester}`, ago(c.created_at)),
        h("div", { class: "chips" }, c.participants.map((p, i) => h("span", { class: "chip p" + (i % 4) }, `${p.name} · ${who(p, c.host_node)}`))))); }
    if (grew) {
      fill(thread, c.messages.map((m) => bubble(m, c)));
      shown = c.messages.length;
    }
    const cur = c.current;
    fill(status,
      running && cur ? h("div", { class: "typing" },
        cur.state === "waiting_for_node" ? `Waiting for ${cur.participant}'s machine to come online…`
          : cur.state === "pending_approval" ? [`${cur.participant}'s turn needs approval. `, h("a", { href: `#/tasks/${cur.task_id}/${encodeURIComponent(cur.node)}` }, "Review")]
          : [`${cur.participant} is working… `, cur.task_id ? h("a", { href: `#/tasks/${cur.task_id}/${encodeURIComponent(cur.node)}` }, "watch") : null]) : null,
      !running && c.reason && !(direct && c.status === "completed")
        ? h("div", { class: "banner " + (c.status === "failed" ? "bad" : "ok") }, `Ended: ${c.reason}.`) : null);
    stop.hidden = !(running && can("run"));
    composer.hidden = !can("run");
    if (grew && (stick || toBottom)) window.scrollTo(0, document.body.scrollHeight);
    if (grew) toBottom = false;
  };
  render(head, thread, status, stop, composer);
  await draw();
  every(1500, async () => { if (running) await draw(); });
}

export const view = (render, args) => (args[0] === "new" ? newView(render) : args.length ? roomView(render, args[0]) : listView(render));
