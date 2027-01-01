// Settings: what is installed on each computer, ZeroTier first (nothing else works across
// machines without it), then the agent CLIs. Installing acts on the computer you are signed in
// to; another computer is changed from its own page, since a node never installs on a peer.

import { api, can, every, fill, guard, h, nodes, toast } from "../lib.js";

// A status badge in this page's own words (the pill colours: succeeded = green, pending_approval = amber, failed = red).
const badge = (tone, words) => h("span", { class: "pill " + tone }, words);
const ZT_STATE = {  // ZeroTier's network status
  OK: ["succeeded", "connected"], REQUESTING_CONFIGURATION: ["pending_approval", "waiting for approval"],
  ACCESS_DENIED: ["failed", "not approved"], NOT_FOUND: ["failed", "no such network"],
};
const ztBadge = (status) => badge(...(ZT_STATE[status] || ["", status]));

function jobBox(job) {
  if (!job) return null;
  const label = { running: "Installing…", succeeded: "Installed", failed: "The installer failed" }[job.state];
  return h("div", { class: "job" }, h("div", { class: "small" }, badge(job.state, label)),
    job.output ? h("pre", { class: "log small" }, job.output) : null);
}

const step = (n, title, done, ...body) =>
  h("div", { class: "step" + (done ? " done" : "") }, h("div", { class: "num" }, done ? "✓" : String(n)),
    h("div", { class: "body" }, h("div", { class: "title" }, title), ...body));

// ---- ZeroTier on this computer: install, join, approve, listen ----
function zerotierHere(s, act) {
  const zt = s.zerotier, job = s.jobs.find((j) => j.name === "zerotier"), admin = can("admin");
  const network = h("input", { placeholder: "network ID, 16 characters", "aria-label": "ZeroTier network ID",
    autocapitalize: "off", spellcheck: false, maxlength: 16 });
  const joined = zt.networks.filter((n) => n.status !== "NOT_FOUND");
  const ok = joined.find((n) => n.status === "OK");
  return h("div", { class: "card steps" },
    step(1, "Install ZeroTier", zt.installed,
      zt.installed ? h("div", { class: "small muted" }, zt.service ? "Installed and running." : "Installed, but its service is not answering yet.")
        : [h("div", { class: "small muted" }, "ZeroTier puts your computers on one private network, wherever they are."),
           admin ? h("div", { class: "actions" }, h("button", { class: "primary", disabled: job?.state === "running",
             onclick: act("/settings/install", { what: "zerotier" }, "Installing ZeroTier") }, "Install ZeroTier")) : null,
           h("div", { class: "small muted" }, s.node.platform === "Windows" ? "Windows asks for permission on this computer: someone there clicks Yes."
             : "It asks for an administrator password; if nothing happens, run `fleet zerotier` in a terminal there.")],
      jobBox(job)),
    step(2, "Join your network", !!ok,
      joined.map((n) => h("div", { class: "line small" }, ztBadge(n.status), h("span", { class: "mono" }, n.id), n.name ? h("span", {}, n.name) : null,
        n.addresses.length ? h("span", { class: "mono" }, n.addresses.join(", ")) : null,
        n.status === "REQUESTING_CONFIGURATION" ? h("a", { href: n.central, target: "_blank", rel: "noopener" }, "Approve it in ZeroTier Central →") : null)),
      zt.installed && admin && !ok ? h("form", { class: "inline", onsubmit: (e) => { e.preventDefault(); act("/settings/zerotier/join", { network: network.value }, "Joined")(); } },
        network, h("button", {}, "Join")) : null,
      !zt.installed ? h("div", { class: "small muted" }, "After installing.") : null),
    step(3, "Reachable from your other computers", s.node.on_overlay,
      s.node.on_overlay ? h("div", { class: "small" }, "This node listens on ", h("span", { class: "mono" }, s.node.url), ".")
        : zt.overlay_address ? h("div", { class: "small" }, "ZeroTier gave this computer ", h("span", { class: "mono" }, zt.overlay_address),
            ", but the node still listens on 127.0.0.1, so only this computer can reach it. Installed with the Windows setup program: it switches by itself within a minute, "
            + "once no task is running. Otherwise run ", h("code", {}, "fleet setup"), " and restart the node.")
          : h("div", { class: "small muted" }, "Not yet: until ZeroTier is set up, only this computer can open this page (",
            h("span", { class: "mono" }, `http://127.0.0.1:${s.node.port}`), ").")));
}

// ---- the agent CLIs ----
function agentRows(s, local, act, peerUrl) {
  return h("div", { class: "card" }, s.agents.map((a) => {
    const job = s.jobs.find((j) => j.name === a.kind);
    const state = a.installed && a.configured ? ["succeeded", "ready"] : a.installed ? ["pending_approval", "installed, not used here"] : ["", "not installed"];
    const action = !local ? (!a.configured && peerUrl ? h("a", { class: "chip", href: peerUrl + "/#/settings", target: "_blank", rel: "noopener" }, "Open its page to install →") : null)
      : !can("admin") ? null
      : !a.installed ? h("button", { class: "chip", disabled: job?.state === "running", onclick: act("/settings/install", { what: a.kind }, `Installing ${a.kind}`) }, "Install")
      : !a.configured ? h("button", { class: "chip", onclick: act(`/settings/agents/${a.kind}/enable`, null, `${a.kind} is offered now`) }, "Use on this node")
      : null;
    return h("div", { class: "agent" },
      h("div", { class: "line" }, h("span", { class: "title" }, a.kind), badge(...state), action),
      a.path ? h("div", { class: "small muted mono" }, a.path) : !a.installed && local ? h("div", { class: "small muted mono" }, a.install) : null,
      jobBox(job));
  }));
}

export async function view(render) {
  const root = document.querySelector("#view");
  const out = h("div");
  let busy = false;
  const act = (path, body, done) => guard(async () => {
    await api(path, { method: "POST", body: body || {} });
    toast(done);
    await draw();
  });
  const draw = async () => {
    if (root.contains(document.activeElement) && document.activeElement.tagName === "INPUT") return;  // typing a network ID
    const list = await nodes(true);
    const here = await api("/settings");
    const others = await Promise.all(list.filter((n) => !n.self).map(async (n) => {
      if (!n.online) return { n, error: n.error || "offline" };
      try { return { n, s: await api("/settings", { params: { node: n.name } }) }; }
      catch (e) { return { n, error: e.status === 404 ? "runs an older fleet: update it (run the install script there again) to see its settings" : e.message }; }
    }));
    busy = [here, ...others.map((o) => o.s).filter(Boolean)].some((s) => s.jobs.some((j) => j.state === "running"));
    fill(out,
      h("h2", {}, "ZeroTier"),
      h("p", { class: "small muted" }, "The private network your computers use to reach each other. Set it up first on every computer."),
      h("h3", {}, `${here.node.name} (this computer)`), zerotierHere(here, act),
      others.map(({ n, s, error }) => [h("h3", {}, n.name), h("div", { class: "card small" }, error ? h("span", { class: "muted" }, error)
        : s.zerotier.networks.length ? s.zerotier.networks.map((z) => h("div", { class: "line" }, ztBadge(z.status),
            h("span", { class: "mono" }, z.id), h("span", { class: "mono" }, z.addresses.join(", "))))
          : h("span", { class: "muted" }, s.zerotier.installed ? "Installed, not on a network." : "Not installed."))]),

      h("h2", {}, "Agents"),
      h("p", { class: "small muted" }, "The coding agents each computer can run. Installing uses each vendor's official installer; the agent is offered right after, no restart."),
      h("h3", {}, `${here.node.name} (this computer)`), agentRows(here, true, act),
      others.map(({ n, s, error }) => [h("h3", {}, n.name), error ? h("div", { class: "card small muted" }, error) : agentRows(s, false, act, n.url)]),

      h("h2", {}, "This node"),
      h("div", { class: "card" }, h("dl", { class: "kv" },
        [["Name", here.node.name], ["Version", here.node.version], ["Computer", `${here.node.platform} · ${here.node.hostname}`],
          ["Address", here.node.url]].flatMap(([k, v]) => [h("dt", {}, k), h("dd", { class: "mono" }, v)])),
        h("p", { class: "small muted", style: "margin:10px 0 0" }, "To update fleet on a computer, run the install script there again; it keeps the settings and restarts nothing by itself.")),
      can("admin") ? null : h("div", { class: "banner warn" }, "Your token can view these settings but not change them."));
  };
  render(h("h1", {}, "Settings"), out);
  await draw();
  const tick = async () => { await draw(); };
  every(3000, async () => { if (busy) await tick(); });
  every(15000, async () => { if (!busy) await tick(); });
}
