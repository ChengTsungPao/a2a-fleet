// Audit: is the record intact, and what happened.

import { api, fill, guard, h, meta, onlineNodes, option } from "../lib.js";

export async function view(render) {
  const sel = h("select", { id: "audit-node", "aria-label": "Node" }, (await onlineNodes()).map((n) => option(n.name)));
  const out = h("div");
  const draw = guard(async () => {
    const node = sel.value;
    const [v, events] = await Promise.all([api("/audit/verify", { params: { node } }), api("/audit", { params: { node, limit: 200 } })]);
    fill(out,
      h("div", { class: "banner " + (v.ok ? "ok" : "bad") },
        v.ok ? `Chain intact · ${v.events} events` : `Chain broken at event #${v.broken_at_seq}: the log was altered.`),
      events.map((e) => h("div", { class: "card" },
        h("div", { class: "row" }, h("span", { class: "title mono" }, e.action), h("span", { class: "muted small" }, new Date(e.ts * 1000).toLocaleString())),
        meta(`#${e.seq}`, `actor: ${e.actor}`, e.task_id ? h("a", { href: `#/tasks/${e.task_id}/${encodeURIComponent(node)}` }, e.task_id) : null),
        Object.keys(e.detail).length ? h("div", { class: "meta mono" }, JSON.stringify(e.detail)) : null)));
  });
  sel.onchange = draw;
  render(h("h1", {}, "Audit log"), h("div", { style: "margin-bottom:12px" }, sel), out);
  await draw();
}
