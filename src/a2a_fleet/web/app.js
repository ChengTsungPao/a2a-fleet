// Fleet web UI. No build step: one ES module, hash routing, polling (no long-lived
// sockets, so it survives phone lock screens). All remote text is inserted with
// textContent, never innerHTML: task logs are untrusted input.

const $ = (s) => document.querySelector(s);
const ACTIVE = ["queued", "running", "pending_approval"];

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k in el && k !== "list") el[k] = v;
    else el.setAttribute(k, v);
  }
  el.append(...clean(kids));
  return el;
}
// Flatten nested arrays and drop empty values, so views can use `cond ? node : null`.
const clean = (kids) => kids.flat(Infinity).filter((k) => k != null && k !== false);
const fill = (el, ...kids) => el.replaceChildren(...clean(kids));
// Each item becomes its own flex child, so the gap separates them.
const meta = (...items) => h("div", { class: "meta" }, clean(items).map((i) => h("span", {}, i)));

const prefs = {
  get(k, d = "") { try { return localStorage.getItem("fleet." + k) ?? d; } catch { return d; } },
  set(k, v) { try { v == null ? localStorage.removeItem("fleet." + k) : localStorage.setItem("fleet." + k, v); } catch {} },
};

class ApiError extends Error { constructor(status, msg) { super(msg); this.status = status; } }

async function api(path, { method = "GET", body, params } = {}) {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params || {})) if (v != null && v !== "") qs.append(k, v);
  const r = await fetch("/api/v1" + path + (qs.size ? "?" + qs : ""), {
    method,
    headers: { Authorization: "Bearer " + prefs.get("token"), ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (r.status === 401) { prefs.set("token", null); route(); throw new ApiError(401, "Signed out"); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new ApiError(r.status, typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail));
  return data;
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast.timer); toast.timer = setTimeout(() => (t.hidden = true), 3500);
}
const guard = (fn) => async (...a) => { try { return await fn(...a); } catch (e) { if (e.status !== 401) toast(e.message); } };

const ago = (ts) => {
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return "just now";
  if (s < 3600) return Math.floor(s / 60) + "m ago";
  if (s < 86400) return Math.floor(s / 3600) + "h ago";
  return new Date(ts * 1000).toLocaleDateString();
};
const dur = (t) => {
  if (!t.started_at) return null;
  const s = Math.round((t.finished_at || Date.now() / 1000) - t.started_at);
  return s < 60 ? s + "s" : Math.floor(s / 60) + "m " + (s % 60) + "s";
};
const pill = (status) => h("span", { class: "pill " + status }, status.replace("_", " "));
const taskHref = (t) => `#/tasks/${t.id}/${encodeURIComponent(t.node)}`;

// ---- data helpers ----
let me = null, nodesCache = { at: 0, list: [] };
async function nodes(force) {
  if (force || Date.now() - nodesCache.at > 8000) nodesCache = { at: Date.now(), list: await api("/nodes") };
  return nodesCache.list;
}
async function tasksAcross(node, status, limit = 50) {
  const targets = node ? [node] : (await nodes()).filter((n) => n.online).map((n) => n.name);
  const lists = await Promise.all(targets.map((n) =>
    api("/tasks", { params: { node: n, limit, ...(status ? { status } : {}) } }).catch(() => [])));
  return lists.flat().sort((a, b) => b.created_at - a.created_at);
}
async function refreshBadge() {
  if (!prefs.get("token")) return;
  try {
    const n = (await nodes()).reduce((s, x) => s + (x.pending_approval || 0), 0);
    $("#badge").textContent = n; $("#badge").hidden = !n;
  } catch {}
}

// ---- router ----
let gen = 0, timers = [];
function every(ms, fn) {
  const mine = gen;
  const tick = async () => {
    if (mine !== gen) return;
    if (!document.hidden) { try { await fn(); } catch {} }
    if (mine === gen) timers.push(setTimeout(tick, ms));
  };
  timers.push(setTimeout(tick, ms));
}

async function route() {
  gen++; timers.forEach(clearTimeout); timers = [];
  const view = $("#view");
  const [path, query] = (location.hash.slice(2) || "fleet").split("?");
  const [name, ...args] = path.split("/").map(decodeURIComponent);
  const signedIn = !!prefs.get("token");
  document.querySelectorAll(".tabs a").forEach((a) =>
    a.dataset.tab === name ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  $(".tabs").hidden = $(".fab").hidden = !signedIn;
  if (!signedIn) return view.replaceChildren(loginView());
  $(".fab").hidden = name === "new";
  const mine = gen;
  try {
    if (!me) me = await api("/me");
    fill($("#whoami"), `${me.name} · ${me.role}`,
      h("button", { class: "link", onclick: () => { prefs.set("token", null); me = null; route(); } }, "Sign out"));
    const render = (...kids) => { if (mine === gen) fill(view, kids); };
    await (VIEWS[name] || VIEWS.fleet)(render, args, new URLSearchParams(query || ""));
  } catch (e) {
    if (mine === gen && e.status !== 401) view.replaceChildren(h("div", { class: "banner bad" }, e.message));
  }
  refreshBadge();
}

function loginView() {
  const input = h("input", { type: "password", placeholder: "flt_…", autocomplete: "current-password", required: true });
  const err = h("p", { class: "small", style: "color:var(--no)" });
  return h("form", {
    class: "card", style: "max-width:420px;margin:12vh auto 0",
    onsubmit: async (e) => {
      e.preventDefault();
      prefs.set("token", input.value.trim());
      const r = await fetch("/api/v1/me", { headers: { Authorization: "Bearer " + input.value.trim() } });
      if (r.ok) { me = await r.json(); route(); } else { prefs.set("token", null); err.textContent = "That token was not accepted."; }
    },
  }, h("h1", {}, "Sign in"),
    h("p", { class: "muted small" }, "Paste an access token for this node. Create one with ", h("code", {}, "fleet token new"), "."),
    h("label", {}, "Access token", input), err,
    h("div", { class: "actions" }, h("button", { class: "primary" }, "Sign in")));
}

// ---- views ----
const VIEWS = {
  async fleet(render) {
    const draw = async (force) => {
      const list = await nodes(force);
      render(h("h1", {}, "Fleet"), list.map((n) => h("div", { class: "card" },
        h("div", { class: "row" },
          h("span", { class: "title" }, n.name, n.self ? h("span", { class: "muted small" }, "  (this node)") : null),
          h("span", { class: "pill " + (n.online ? "online" : "offline") }, n.online ? "online" : "offline")),
        n.online
          ? [meta(`${n.platform} · ${n.hostname}`, `${n.running}/${n.max_concurrent_tasks} running`,
              `${n.queued} queued`, n.pending_approval ? `${n.pending_approval} awaiting approval` : null),
            h("div", { class: "chips" }, n.agents.map((a) =>
              h("span", { class: "chip", title: a.kind }, a.name + (a.available ? "" : " (missing)")))),
            n.agents.filter((a) => a.actions).map((a) => h("div", { class: "chips" }, a.actions.map((act) =>
              h("button", { class: "chip", onclick: guard(async () => {
                const t = await api("/quick/" + encodeURIComponent(act), { method: "POST", params: { node: n.name }, body: { agent: a.name } });
                location.hash = taskHref(t);
              }) }, "▶ " + act))))]
          : meta(n.error || "unreachable"))));
    };
    await draw(true);
    every(10000, () => draw(true));
  },

  async tasks(render) {
    const list = await nodes();
    const nodeSel = h("select", { "aria-label": "Node" }, h("option", { value: "" }, "All nodes"),
      list.map((n) => h("option", { value: n.name }, n.name)));
    const statusSel = h("select", { "aria-label": "Status" }, h("option", { value: "" }, "Any status"),
      ["running", "queued", "pending_approval", "succeeded", "failed", "cancelled", "rejected", "timed_out"].map((s) =>
        h("option", { value: s }, s.replace("_", " "))));
    nodeSel.value = prefs.get("f.node"); statusSel.value = prefs.get("f.status");
    const out = h("div");
    const draw = async () => {
      const tasks = await tasksAcross(nodeSel.value, statusSel.value);
      fill(out, tasks.length ? tasks.map(taskCard) : h("div", { class: "empty" }, "No tasks yet. Tap “New task” to delegate one."));
    };
    nodeSel.onchange = statusSel.onchange = guard(() => { prefs.set("f.node", nodeSel.value); prefs.set("f.status", statusSel.value); return draw(); });
    render(h("h1", {}, "Tasks"), h("div", { class: "grid2", style: "margin-bottom:12px" }, nodeSel, statusSel), out);
    await draw();
    every(5000, draw);
  },

  async task(render, [id, node]) {
    let offset = 0, raw = false, lastStatus = null, buffer = "";
    const logEl = h("pre", { class: "log", tabIndex: 0 });
    const head = h("div");
    const appendLog = (text) => {
      const stick = logEl.scrollTop + logEl.clientHeight >= logEl.scrollHeight - 30;
      buffer += text;
      const lines = buffer.split("\n"); buffer = lines.pop();
      for (const line of lines) logEl.append(...(raw ? [line + "\n"] : prettyLine(line)));
      if (stick) logEl.scrollTop = logEl.scrollHeight;
    };
    const pullLog = async () => {
      for (let i = 0; i < 20; i++) {
        const c = await api(`/tasks/${id}/log`, { params: { node, offset } });
        offset = c.next_offset; if (c.text) appendLog(c.text);
        if (c.eof) { if (buffer) { appendLog("\n"); } return; }
        if (!c.text) return;
      }
    };
    const act = (path, body, done) => guard(async () => { await api(`/tasks/${id}/${path}`, { method: "POST", params: { node }, body }); toast(done); await draw(); });
    const draw = async () => {
      const t = await api(`/tasks/${id}`, { params: { node } });
      if (t.status !== lastStatus || ACTIVE.includes(t.status)) {
        lastStatus = t.status;
        const p = t.packet, canApprove = me.scopes.includes("approve"), canRun = me.scopes.includes("run");
        fill(head,
          h("div", { class: "row" }, h("a", { href: "#/tasks", class: "small" }, "← Tasks"), pill(t.status)),
          h("div", { class: "card", style: "margin-top:10px" }, h("div", { class: "summary" }, p.instruction),
            meta(`${p.agent} on ${t.node}`, `by ${t.requester}`, ago(t.created_at), dur(t))),
          t.status === "pending_approval" ? h("div", { class: "banner warn" },
            `Needs approval (rule “${t.policy_rule}”).`,
            canApprove ? h("div", { class: "actions" },
              h("button", { class: "primary", onclick: act("approval", { decision: "approve" }, "Approved") }, "Approve"),
              h("button", { class: "danger", onclick: () => { const reason = prompt("Reason for rejecting (optional)"); if (reason !== null) act("approval", { decision: "reject", reason }, "Rejected")(); } }, "Reject")) : " Ask an admin to approve it.") : null,
          t.error ? h("div", { class: "banner bad" }, t.error) : null,
          t.summary ? [h("h2", {}, "Result"), h("div", { class: "card summary" }, t.summary)] : null,
          h("div", { class: "actions" },
            canRun && ACTIVE.includes(t.status) ? h("button", { class: "danger", onclick: () => confirm("Cancel this task?") && act("cancel", null, "Cancel requested")() }, "Cancel task") : null,
            canRun && t.session_id ? h("button", { onclick: () => { location.hash = `#/new?node=${encodeURIComponent(t.node)}&agent=${encodeURIComponent(p.agent)}&resume=${t.session_id}&workdir=${encodeURIComponent(t.workdir || "")}`; } }, "Continue this session") : null,
            canRun && !ACTIVE.includes(t.status) ? h("button", { onclick: () => { prefs.set("draft", p.instruction); location.hash = `#/new?node=${encodeURIComponent(t.node)}&agent=${encodeURIComponent(p.agent)}&workdir=${encodeURIComponent(t.workdir || "")}`; } }, "Run again") : null),
          h("details", {}, h("summary", {}, "Details"), h("dl", { class: "kv card", style: "margin-top:8px" },
            [["Task", t.id], ["Workdir", t.workdir], ["Session", t.session_id], ["Exit code", t.exit_code], ["Policy rule", t.policy_rule],
              ["Memory", p.memory_ref.join(", ")], ["Resumed from", p.resume_session],
              ["Approval", t.approval && `${t.approval.decision} by ${t.approval.decided_by}${t.approval.reason ? " — " + t.approval.reason : ""}`],
              ["Cost", t.meta.total_cost_usd != null ? "$" + t.meta.total_cost_usd.toFixed(4) : null]]
              .filter(([, v]) => v != null && v !== "").flatMap(([k, v]) => [h("dt", {}, k), h("dd", { class: "mono" }, String(v))]))));
      }
      await pullLog();
      return t;
    };
    render(head, h("div", { class: "row" }, h("h2", {}, "Log"),
      h("button", { class: "link", onclick: guard(async (e) => { raw = !raw; e.target.textContent = raw ? "Show readable" : "Show raw"; offset = 0; buffer = ""; logEl.replaceChildren(); await pullLog(); }) }, "Show raw")), logEl);
    await draw();
    every(1500, async () => { if (ACTIVE.includes(lastStatus)) await draw(); });
  },

  async approvals(render) {
    const decide = (t, decision, reason = "") => guard(async () => {
      await api(`/tasks/${t.id}/approval`, { method: "POST", params: { node: t.node }, body: { decision, reason } });
      toast(decision === "approve" ? "Approved" : "Rejected"); nodesCache.at = 0; await draw(); refreshBadge();
    });
    const draw = async () => {
      const tasks = await tasksAcross("", "pending_approval");
      const can = me.scopes.includes("approve");
      render(h("h1", {}, "Approvals"),
        can ? null : h("div", { class: "banner warn" }, "Your token can view requests but not decide them."),
        tasks.length ? tasks.map((t) => h("div", { class: "card" },
          h("a", { href: taskHref(t), class: "title", style: "color:inherit;text-decoration:none" }, h("div", { class: "summary" }, t.packet.instruction)),
          meta(`${t.packet.agent} on ${t.node}`, `by ${t.requester}`, `rule: ${t.policy_rule}`, ago(t.created_at)),
          h("div", { class: "meta mono" }, t.workdir),
          can ? h("div", { class: "actions" },
            h("button", { class: "primary", onclick: decide(t, "approve") }, "Approve"),
            h("button", { class: "danger", onclick: () => { const r = prompt("Reason for rejecting (optional)"); if (r !== null) decide(t, "reject", r)(); } }, "Reject")) : null))
          : h("div", { class: "empty" }, "Nothing is waiting for approval."));
    };
    await draw();
    every(5000, draw);
  },

  async audit(render) {
    const list = await nodes();
    const sel = h("select", { "aria-label": "Node" }, list.filter((n) => n.online).map((n) => h("option", { value: n.name }, n.name)));
    const out = h("div");
    const draw = guard(async () => {
      const [v, events] = await Promise.all([api("/audit/verify", { params: { node: sel.value } }), api("/audit", { params: { node: sel.value, limit: 200 } })]);
      fill(out,
        h("div", { class: "banner " + (v.ok ? "ok" : "bad") }, v.ok ? `Chain intact · ${v.events} events` : `Chain broken at event #${v.broken_at_seq}: the log was altered.`),
        events.map((e) => h("div", { class: "card" },
          h("div", { class: "row" }, h("span", { class: "title mono" }, e.action), h("span", { class: "muted small" }, new Date(e.ts * 1000).toLocaleString())),
          meta(`#${e.seq}`, `actor: ${e.actor}`, e.task_id ? h("a", { href: `#/tasks/${e.task_id}/${encodeURIComponent(sel.value)}` }, e.task_id) : null),
          Object.keys(e.detail).length ? h("div", { class: "meta mono" }, JSON.stringify(e.detail)) : null)));
    });
    sel.onchange = draw;
    render(h("h1", {}, "Audit log"), h("div", { style: "margin-bottom:12px" }, sel), out);
    await draw();
  },

  async new(render, _args, q) {
    const list = (await nodes()).filter((n) => n.online);
    const node = h("select", { id: "f-node" }, list.map((n) => h("option", { value: n.name }, n.name)));
    const agent = h("select", { id: "f-agent" });
    const workdir = h("input", { id: "f-workdir", placeholder: "node default", autocapitalize: "off", spellcheck: false });
    const instruction = h("textarea", { id: "f-inst", required: true, placeholder: "What should the agent do? It cannot see your other conversations, so be specific." });
    const mem = h("input", { id: "f-mem", placeholder: "mem://project/key, mem://…", autocapitalize: "off", spellcheck: false });
    const resume = h("input", { id: "f-resume", placeholder: "session id", autocapitalize: "off", spellcheck: false });
    const timeout = h("input", { id: "f-timeout", type: "number", min: 1, placeholder: "node default" });
    const fill = () => {
      const n = list.find((x) => x.name === node.value);
      fill(agent, (n ? n.agents.filter((a) => a.available && !a.actions) : []).map((a) => h("option", { value: a.name }, a.name)));
      workdir.placeholder = n?.default_workdir || "node default";
      if (q.get("agent") || prefs.get("agent")) agent.value = q.get("agent") || prefs.get("agent");
      if (!agent.value && agent.options.length) agent.selectedIndex = 0;
    };
    node.value = q.get("node") || prefs.get("node") || list[0]?.name; if (!node.value && list[0]) node.value = list[0].name;
    node.onchange = fill; fill();
    workdir.value = q.get("workdir") || ""; resume.value = q.get("resume") || "";
    instruction.value = prefs.get("draft"); instruction.oninput = () => prefs.set("draft", instruction.value);
    const submit = h("button", { class: "primary" }, "Delegate");
    render(h("form", {
      onsubmit: guard(async (e) => {
        e.preventDefault(); submit.disabled = true;
        try {
          const t = await api("/tasks", { method: "POST", body: {
            target_node: node.value, agent: agent.value, instruction: instruction.value, workdir: workdir.value || null,
            memory_ref: mem.value.split(/[,\s]+/).filter(Boolean), resume_session: resume.value || null,
            timeout_s: timeout.value ? Number(timeout.value) : null, idempotency_key: crypto.randomUUID?.() } });
          prefs.set("draft", null); prefs.set("node", node.value); prefs.set("agent", agent.value);
          location.hash = taskHref(t);
        } finally { submit.disabled = false; }
      }),
    }, h("h1", {}, resume.value ? "Continue session" : "New task"),
      h("div", { class: "grid2" }, h("div", {}, h("label", { htmlFor: "f-node" }, "Node"), node), h("div", {}, h("label", { htmlFor: "f-agent" }, "Agent"), agent)),
      h("label", { htmlFor: "f-inst" }, "Instruction"), instruction,
      h("details", { open: !!resume.value }, h("summary", {}, "Options"),
        h("label", { htmlFor: "f-workdir" }, "Working directory"), workdir,
        h("label", { htmlFor: "f-mem" }, "Memory references"), mem,
        h("label", { htmlFor: "f-resume" }, "Resume session"), resume,
        h("label", { htmlFor: "f-timeout" }, "Timeout (seconds)"), timeout),
      h("div", { class: "actions" }, h("button", { type: "button", onclick: () => history.back() }, "Back"), submit)));
    instruction.focus();
  },
};
const tasksView = VIEWS.tasks;
VIEWS.tasks = (render, args, q) => (args.length ? VIEWS.task(render, args, q) : tasksView(render, args, q));

function taskCard(t) {
  return h("a", { class: "card", href: taskHref(t) },
    h("div", { class: "row" }, h("span", { class: "title clamp", style: "flex:1 1 200px" }, t.packet.instruction), pill(t.status)),
    meta(`${t.packet.agent} on ${t.node}`, `by ${t.requester}`, ago(t.created_at), dur(t)),
    t.summary ? h("div", { class: "small muted clamp", style: "margin-top:6px" }, t.summary) : null);
}

// Turn agent event streams (Claude stream-json, Codex --json) into readable lines.
function prettyLine(line) {
  if (!line.startsWith("{")) return [line + "\n"];
  let ev; try { ev = JSON.parse(line); } catch { return [line + "\n"]; }
  const span = (cls, text) => h("span", { class: cls }, text + "\n");
  const brief = (o) => { const s = typeof o === "string" ? o : JSON.stringify(o); return s.length > 160 ? s.slice(0, 160) + "…" : s; };
  if (ev.type === "system") return ev.subtype === "init" ? [span("sys", `session ${ev.session_id || ""} started (${ev.model || "agent"})`)] : [];
  if (ev.type === "assistant" && ev.message?.content) return ev.message.content.flatMap((c) =>
    c.type === "text" ? [c.text + "\n"] : c.type === "tool_use" ? [span("tool", `▸ ${c.name} ${brief(c.input)}`)] : []);
  if (ev.type === "user" || ev.type === "result" || ev.type === "stream_event" || ev.type === "rate_limit_event") return [];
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

window.addEventListener("hashchange", route);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshBadge(); });
route();
