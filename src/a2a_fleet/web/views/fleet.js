// Fleet: which machines exist, are they alive and busy, what they consumed,
// and (for admins) pairing a new computer.

import { api, avatar, can, every, fill, forgetNodes, guard, h, meta, nodes, pill, remoteHref, seconds, talkHref, taskHref, toast } from "../lib.js";

function remoteLink(n) {
  const href = remoteHref(n);
  return href ? h("a", { class: "chip linkchip", href }, "Control this PC →") : null;
}

// `idle`: agents whose CLI is on that computer but which it does not offer. They were invisible here.
function nodeCard(n, idle = []) {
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
  return h("div", { class: "card machine" },
    h("div", { class: "row" },
      h("span", { class: "title big" }, n.name, n.self ? h("span", { class: "muted small" }, "  (this node)") : null), pill("online")),
    meta(`${n.platform} · ${n.hostname}`, `${n.running}/${n.max_concurrent_tasks} running`, `${n.queued} queued`,
      n.pending_approval ? `${n.pending_approval} awaiting approval` : null,
      n.cloud ? `${n.cloud.provider}${n.cloud.region ? " " + n.cloud.region : ""} · tier ${n.cloud.tier}` : null),
    h("div", { class: "chips" },
      n.agents.map((a) => h("span", { class: "agent-tag" + (a.available ? "" : " off"), title: a.kind }, avatar(a.name), a.name + (a.available ? "" : " (missing)"))),
      n.labels.filter((l) => l !== n.kind).map((l) => h("span", { class: "chip label" }, "#" + l))),
    idle.length ? h("p", { class: "small muted", style: "margin:8px 0 0" }, `Installed but not used here: ${idle.join(", ")}. `,
      h("a", { href: "#/settings" }, "Turn on in Settings →")) : null,
    quickActions.length || remoteLink(n) || talkHref(n) ? h("div", { class: "chips" }, quickActions,
      talkHref(n) ? h("a", { class: "chip linkchip", href: talkHref(n) }, "Start a conversation here") : null, remoteLink(n)) : null);
}

// Shown until a node with kind "cloud" joins the fleet.
const cloudPlaceholder = () => h("div", { class: "card dashed" },
  h("div", { class: "row" }, h("span", { class: "title" }, "Cloud hub"), h("span", { class: "pill" }, "not open yet")),
  h("p", { class: "muted small", style: "margin:6px 0 0" },
    "No cloud node is connected. Everything runs on your own machines. A cloud hub (planned on AWS) can join later as one more node, and machines behind NAT reach it by dialling out."));

// The fleet in four numbers, above the machines.
function overview(list, usage) {
  const on = list.filter((n) => n.online), sum = (k) => on.reduce((s, n) => s + (n[k] || 0), 0);
  const stat = (value, label, tone) => h("div", { class: "stat" + (tone ? " " + tone : "") }, h("b", {}, String(value)), h("span", {}, label));
  return h("div", { class: "stats" }, stat(`${on.length}/${list.length}`, "machines online"), stat(sum("running"), "running now"),
    stat(sum("pending_approval"), "waiting for you", sum("pending_approval") ? "attn" : ""), stat(usage.reduce((s, u) => s + u.tasks, 0), "tasks in 7 days"));
}

function usageTable(rows) {
  if (!rows.length) return h("div", { class: "card muted small" }, "No tasks in the last 7 days.");
  const most = Math.max(...rows.map((u) => u.tasks));
  rows = [...rows].sort((a, b) => b.tasks - a.tasks);
  return h("div", { class: "card scroll" }, h("table", {},
    h("tr", {}, ["Agent", "Tasks", "Run time", "Cost"].map((t, i) => h("th", { class: i > 0 ? "num" : "" }, t))),
    rows.map((u) => h("tr", {}, h("td", { class: "usage-who" }, h("div", { class: "agent-tag" }, avatar(u.agent), h("span", {}, u.agent, h("span", { class: "muted small sub" }, `${u.node} · by ${u.requester}`))),
        h("div", { class: "bar", "aria-hidden": "true" }, h("i", { style: `width:${Math.max(3, (100 * u.tasks) / most)}%` }))),
      h("td", { class: "num" }, `${u.succeeded}/${u.tasks}`), h("td", { class: "num" }, seconds(u.run_seconds)),
      h("td", { class: "num" }, u.cost_usd ? "$" + u.cost_usd.toFixed(2) : "–")))));
}

// Pairing lives in one long-lived element so the periodic redraw of the page
// does not wipe a code that is being shown or typed.
function pairingCard(onPaired) {
  const body = h("div");
  // One status poll at most, stopped whenever the card leaves the "showing a code" state.
  let poll = null;
  const stopPoll = () => { clearInterval(poll); poll = null; };
  const done = (name) => { toast(`Paired with ${name}`); forgetNodes(); reset(); onPaired(); };
  const reset = () => { stopPoll(); fill(body,
    h("p", { class: "muted small", style: "margin:6px 0 10px" }, "Both computers must be on the same ZeroTier network and running fleet."),
    h("div", { class: "actions" },
      h("button", { onclick: guard(showCode) }, "Show a code here"),
      h("button", { onclick: () => joinForm() }, "Enter a code from the other computer"))); };

  async function showCode() {
    stopPoll();
    const w = await api("/pair/open", { method: "POST", body: { role: "operator" } });
    fill(body,
      h("div", { class: "paircode" }, w.code),
      h("p", { class: "muted small" }, "On the other computer run ", h("code", {}, `fleet pair ${w.code}`),
        ", or choose “Enter a code” in its Fleet page. The code works once, for 10 minutes."),
      h("button", { class: "link", onclick: reset }, "Cancel"));
    stopPoll();
    const mine = poll = setInterval(async () => {
      if (!body.isConnected) return stopPoll();
      try {
        const s = await api("/pair/status");
        if (mine !== poll) return;  // cancelled while the request was in flight
        if (s.last_paired) done(s.last_paired);
        else if (!s.open) { toast("The code expired. Show a new one."); reset(); }
      } catch { if (mine === poll) stopPoll(); }
    }, 2000);
  }

  function joinForm() {
    stopPoll();
    const code = h("input", { id: "pair-code", placeholder: "123-456", inputMode: "numeric", autocomplete: "off", required: true });
    const address = h("input", { id: "pair-url", placeholder: "http://10.147.0.2:8765", autocapitalize: "off", spellcheck: false });
    const found = h("div");
    const join = (url) => guard(async () => {
      if (!code.value.trim()) return toast("Type the code shown on the other computer");
      const r = await api("/pair/join", { method: "POST", body: { url, code: code.value.trim(), role: "operator" } });
      done(r.node);
    });
    const find = guard(async () => {
      fill(found, h("p", { class: "muted small" }, "Looking on the ZeroTier network…"));
      const r = await api("/discover");
      const others = r.nodes.filter((n) => !n.self);
      fill(found,
        r.networks.length ? null : h("p", { class: "muted small" }, "This computer has no ZeroTier interface, so nothing can be found automatically. Type the address below."),
        others.map((n) => h("div", { class: "row found" },
          h("span", {}, h("b", {}, n.node), h("span", { class: "muted small" }, `  ${n.url}`),
            n.paired ? h("span", { class: "muted small" }, "  · already paired") : n.pairing_open ? null : h("span", { class: "muted small" }, "  · not showing a code")),
          n.pairing_open ? h("button", { class: "primary", onclick: join(n.url) }, "Pair") : null)),
        r.networks.length && !others.length ? h("p", { class: "muted small" }, "No other fleet computer answered. Is it running, and showing a code?") : null);
    });
    fill(body,
      h("label", { htmlFor: "pair-code" }, "Code shown on the other computer"), code,
      h("div", { class: "actions" }, h("button", { type: "button", onclick: find }, "Find computers")),
      found,
      h("details", {}, h("summary", {}, "Or type its address"),
        h("label", { htmlFor: "pair-url" }, "Address"), address,
        h("div", { class: "actions" }, h("button", { type: "button", onclick: () => join(address.value.trim())() }, "Pair with this address"))),
      h("button", { class: "link", onclick: reset }, "Cancel"));
    code.focus();
  }

  reset();
  return h("details", { class: "card pairing" }, h("summary", {}, "Pair a computer"), body);
}

export async function view(render) {
  const pairing = can("admin") ? pairingCard(() => draw()) : null;
  const idle = {};  // node name -> agent kinds; asked once per visit, since it changes only in Settings
  const findIdle = async (list) => Promise.all(list.filter((n) => n.online && !idle[n.name]).map(async (n) => {
    const s = await api("/settings", { params: { node: n.name } }).catch(() => null);  // an older fleet has no /settings
    idle[n.name] = (s?.agents || []).filter((a) => a.installed && !a.configured).map((a) => a.kind);
  }));
  const draw = async () => {
    const list = await nodes(true);
    await findIdle(list);
    const usage = (await Promise.all(list.filter((n) => n.online).map((n) =>
      api("/usage", { params: { node: n.name } }).then((rows) => rows.map((r) => ({ ...r, node: n.name }))).catch(() => [])))).flat();
    render(h("h1", {}, "Fleet"), overview(list, usage),
      h("h2", {}, "Machines"),
      h("div", { class: "cards" }, list.map((n) => nodeCard(n, idle[n.name])), list.some((n) => n.kind === "cloud") ? null : cloudPlaceholder()),
      pairing,
      h("h2", {}, "Usage · last 7 days"), usageTable(usage));
  };
  await draw();
  every(10000, draw);
}
