// Fleet: which machines exist, are they alive and busy, and what they consumed.

import { api, every, guard, h, meta, nodes, pill, seconds, taskHref } from "../lib.js";

function remoteLink(n) {
  if (!n.remote?.length) return null;
  const href = n.self ? "/remote/" : n.url ? n.url.replace(/\/$/, "") + "/remote/" : null;
  return href ? h("a", { class: "chip linkchip", href }, "Control this PC →") : null;
}

function nodeCard(n) {
  if (!n.online) {
    return h("div", { class: "card" },
      h("div", { class: "row" }, h("span", { class: "title" }, n.name), pill("offline")),
      meta(n.error || "unreachable"));
  }
  const quickActions = n.agents.filter((a) => a.actions).flatMap((a) => a.actions.map((act) =>
    h("button", { class: "chip", onclick: guard(async () => {
      const t = await api("/quick/" + encodeURIComponent(act), { method: "POST", params: { node: n.name }, body: { agent: a.name } });
      location.hash = taskHref(t);
    }) }, "▶ " + act)));
  return h("div", { class: "card" },
    h("div", { class: "row" },
      h("span", { class: "title" }, n.name, n.self ? h("span", { class: "muted small" }, "  (this node)") : null),
      h("span", {}, h("span", { class: "pill kind" }, n.kind), " ", pill("online"))),
    meta(`${n.platform} · ${n.hostname}`, `${n.running}/${n.max_concurrent_tasks} running`, `${n.queued} queued`,
      n.pending_approval ? `${n.pending_approval} awaiting approval` : null,
      n.cloud ? `${n.cloud.provider}${n.cloud.region ? " " + n.cloud.region : ""} · tier ${n.cloud.tier}` : null),
    h("div", { class: "chips" },
      n.agents.map((a) => h("span", { class: "chip", title: a.kind }, a.name + (a.available ? "" : " (missing)"))),
      n.labels.filter((l) => l !== n.kind).map((l) => h("span", { class: "chip label" }, "#" + l))),
    quickActions.length || remoteLink(n) ? h("div", { class: "chips" }, quickActions, remoteLink(n)) : null);
}

// Shown until a node with kind "cloud" joins the fleet.
const cloudPlaceholder = () => h("div", { class: "card dashed" },
  h("div", { class: "row" }, h("span", { class: "title" }, "Cloud hub"), h("span", { class: "pill" }, "not open yet")),
  h("p", { class: "muted small", style: "margin:6px 0 0" },
    "No cloud node is connected. Everything runs on your own machines. A cloud hub (planned on AWS) can join later as one more node, and machines behind NAT reach it by dialling out."));

function usageTable(rows) {
  if (!rows.length) return h("div", { class: "card muted small" }, "No tasks in the last 7 days.");
  return h("div", { class: "card scroll" }, h("table", {},
    h("tr", {}, ["Node", "Caller", "Agent", "Tasks", "Run time", "Cost"].map((t, i) => h("th", { class: i > 2 ? "num" : "" }, t))),
    rows.map((u) => h("tr", {}, h("td", {}, u.node), h("td", {}, u.requester), h("td", {}, u.agent),
      h("td", { class: "num" }, `${u.succeeded}/${u.tasks}`), h("td", { class: "num" }, seconds(u.run_seconds)),
      h("td", { class: "num" }, u.cost_usd ? "$" + u.cost_usd.toFixed(2) : "–")))));
}

export async function view(render) {
  const draw = async () => {
    const list = await nodes(true);
    const usage = (await Promise.all(list.filter((n) => n.online).map((n) =>
      api("/usage", { params: { node: n.name } }).then((rows) => rows.map((r) => ({ ...r, node: n.name }))).catch(() => [])))).flat();
    render(h("h1", {}, "Fleet"),
      list.map(nodeCard),
      list.some((n) => n.kind === "cloud") ? null : cloudPlaceholder(),
      h("h2", {}, "Usage · last 7 days"), usageTable(usage));
  };
  await draw();
  every(10000, draw);
}
