// Approvals: everything waiting for a human, across nodes, decidable in one tap.

import { ago, api, can, confirmButton, every, forgetNodes, guard, h, hasArmed, meta, taskHref, tasksAcross, toast } from "../lib.js";

export async function view(render) {
  const root = document.querySelector("#view");
  let lastKey = null;
  const decide = (t, decision) => guard(async () => {
    await api(`/tasks/${t.id}/approval`, { method: "POST", params: { node: t.node }, body: { decision } });
    toast(decision === "approve" ? "Approved" : "Rejected");
    forgetNodes();
    await draw(true);
  });
  const card = (t) => h("div", { class: "card" },
    h("a", { href: taskHref(t), class: "title plain" }, h("div", { class: "summary clamp-long" }, t.packet.instruction)),
    meta(`${t.packet.agent} on ${t.node}`, `by ${t.requester}`, `rule: ${t.policy_rule}`, ago(t.created_at)),
    h("div", { class: "meta mono" }, t.workdir),
    can("approve") ? h("div", { class: "actions" },
      h("button", { class: "primary", onclick: decide(t, "approve") }, "Approve"),
      confirmButton("Reject", "danger", decide(t, "reject"))) : null);
  // Redraw only when the list changed, and not while a Reject is waiting for its second tap.
  const draw = async (force) => {
    const tasks = await tasksAcross("", "pending_approval");
    const key = JSON.stringify(tasks.map((t) => [t.id, t.node, ago(t.created_at)]));
    if (force !== true && (key === lastKey || hasArmed(root))) return;
    lastKey = key;
    render(h("h1", {}, "Approvals"),
      can("approve") ? null : h("div", { class: "banner warn" }, "Your token can view requests but not decide them."),
      tasks.length ? tasks.map(card) : h("div", { class: "empty" }, "Nothing is waiting for approval."));
  };
  await draw();
  every(5000, draw);
}
