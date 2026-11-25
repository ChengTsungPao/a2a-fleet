// Sessions: every agent session the fleet's tasks used, per machine, so one can be
// found again and continued (the agent then remembers the earlier turns).

import { ago, api, can, every, fill, guard, h, meta, nodes, onlineNodes, option, pill, prefs, toast } from "../lib.js";

const composeHref = (s) => `#/new?node=${encodeURIComponent(s.node)}&agent=${encodeURIComponent(s.agent)}` +
  `&workdir=${encodeURIComponent(s.workdir || "")}&resume=${encodeURIComponent(s.session_id)}`;

async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast("Session id copied"); }
  catch { toast(text); }  // no clipboard (plain http on a phone): show it to copy by hand
}

function sessionCard(s) {
  return h("div", { class: "card" },
    h("div", { class: "row" },
      h("span", { class: "title clamp", style: "flex:1 1 200px" }, s.title || "(no instruction)"),
      s.in_use ? pill("running") : pill(s.last_status)),
    meta(`${s.agent} on ${s.node}`, `${s.tasks} turn${s.tasks === 1 ? "" : "s"}`, `last ${ago(s.last_at)}`,
      `by ${s.requesters.join(", ")}`),
    s.last_summary ? h("div", { class: "small muted clamp", style: "margin-top:6px" }, s.last_summary) : null,
    h("div", { class: "chips", style: "margin-top:8px" },
      h("button", { class: "chip mono", title: "Copy the session id", onclick: () => copy(s.session_id) }, s.session_id),
      h("a", { class: "chip", href: `#/tasks/${s.last_task}/${encodeURIComponent(s.node)}` }, "Last turn"),
      s.conversation ? h("a", { class: "chip", href: `#/rooms/${s.conversation}` }, "Conversation") : null,
      can("run") ? h("a", { class: "chip linkchip", href: composeHref(s) }, s.in_use ? "Continue (waits its turn) →" : "Continue →") : null));
}

export async function view(render) {
  const list = await nodes();
  const nodeSel = h("select", { "aria-label": "Node" }, option("", "All nodes"), list.map((n) => option(n.name)));
  nodeSel.value = prefs.get("s.node");
  const out = h("div", { class: "cards" });
  const draw = async () => {
    const targets = nodeSel.value ? [nodeSel.value] : (await onlineNodes()).map((n) => n.name);
    const rows = (await Promise.all(targets.map((n) => api("/sessions", { params: { node: n } }).catch(() => []))))
      .flat().sort((a, b) => b.last_at - a.last_at);
    fill(out, rows.length ? rows.map(sessionCard)
      : h("div", { class: "empty" }, "No sessions yet. Each task an agent runs starts one; it shows up here to continue later."));
  };
  nodeSel.onchange = guard(() => { prefs.set("s.node", nodeSel.value); return draw(); });
  render(h("h1", {}, "Sessions"),
    h("p", { class: "muted small" }, "Agent sessions the fleet ran on each machine. Continue one and the agent remembers its earlier turns; ",
      "a session takes one turn at a time, so a second request waits for the first."),
    h("div", { style: "margin-bottom:12px;max-width:320px" }, nodeSel), out);
  await draw();
  every(5000, draw);
}
