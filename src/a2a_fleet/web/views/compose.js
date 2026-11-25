// New task: node, agent and instruction are required; everything else is optional.

import { api, chatAgents, fill, guard, h, onlineNodes, option, prefs, submitOnCtrlEnter, uuid } from "../lib.js";
import { threadOf } from "./work.js";

export async function view(render, _args, q) {
  const list = await onlineNodes();
  const node = h("select", { id: "f-node" }, option("auto", "Auto (least busy)"), list.map((n) => option(n.name)));
  const agent = h("select", { id: "f-agent" });
  const workdir = h("input", { id: "f-workdir", placeholder: "node default", autocapitalize: "off", spellcheck: false });
  const instruction = submitOnCtrlEnter(h("textarea", { id: "f-inst", required: true, placeholder: "What should the agent do? It cannot see your other conversations, so be specific." }));
  const requires = h("input", { id: "f-req", placeholder: "gpu, cloud, windows…", autocapitalize: "off", spellcheck: false });
  const mem = h("input", { id: "f-mem", placeholder: "mem://project/key, mem://…", autocapitalize: "off", spellcheck: false });
  const resume = h("input", { id: "f-resume", placeholder: "session id", autocapitalize: "off", spellcheck: false });
  const timeout = h("input", { id: "f-timeout", type: "number", min: 1, placeholder: "node default" });
  const words = (el) => el.value.split(/[,\s]+/).filter(Boolean);

  const syncAgents = () => {
    const n = list.find((x) => x.name === node.value);
    // "Auto" offers every agent that exists somewhere in the fleet.
    const names = n ? chatAgents(n).map((a) => a.name) : [...new Set(list.flatMap((x) => chatAgents(x).map((a) => a.name)))];
    const wanted = q.get("agent") || prefs.get("agent");
    fill(agent, names.map((a) => option(a)));
    if (names.includes(wanted)) agent.value = wanted;
    workdir.placeholder = n?.default_workdir || "node default";
    requires.closest("div").hidden = node.value !== "auto";
  };
  const reqRow = h("div", {}, h("label", { htmlFor: "f-req" }, "Required labels"), requires);
  const wantedNode = q.get("node") || prefs.get("node");
  node.value = [...node.options].some((o) => o.value === wantedNode) ? wantedNode : list[0]?.name || "auto";
  node.onchange = syncAgents;
  workdir.value = q.get("workdir") || ""; resume.value = q.get("resume") || "";
  instruction.value = prefs.get("draft"); instruction.oninput = () => prefs.set("draft", instruction.value);

  const submit = h("button", { class: "primary" }, "Delegate");
  render(h("form", {
    class: "narrow",
    onsubmit: guard(async (e) => {
      e.preventDefault(); submit.disabled = true;
      try {
        const t = await api("/tasks", { method: "POST", body: {
          target_node: node.value, agent: agent.value, instruction: instruction.value, workdir: workdir.value || null,
          requires: node.value === "auto" ? words(requires) : [], memory_ref: words(mem), resume_session: resume.value || null,
          timeout_s: timeout.value ? Number(timeout.value) : null, idempotency_key: uuid() } });
        prefs.set("draft", null); prefs.set("node", node.value); prefs.set("agent", agent.value);
        location.hash = threadOf(t);
      } finally { submit.disabled = false; }
    }),
  }, h("h1", {}, resume.value ? "Continue session" : "New task"),
    resume.value ? null : h("p", { class: "small muted" }, "One agent, one job. For several agents talking it over, ",
      h("a", { href: "#/rooms/new" }, "start a discussion"), "."),
    h("div", { class: "grid2" }, h("div", {}, h("label", { htmlFor: "f-node" }, "Node"), node), h("div", {}, h("label", { htmlFor: "f-agent" }, "Agent"), agent)),
    reqRow,
    h("label", { htmlFor: "f-inst" }, "Instruction"), instruction,
    h("details", { open: !!resume.value }, h("summary", {}, "Options"),
      h("label", { htmlFor: "f-workdir" }, "Working directory"), workdir,
      h("label", { htmlFor: "f-mem" }, "Memory references"), mem,
      h("label", { htmlFor: "f-resume" }, "Resume session"), resume,
      h("label", { htmlFor: "f-timeout" }, "Timeout (seconds)"), timeout),
    h("div", { class: "actions" }, h("button", { type: "button", onclick: () => history.back() }, "Back"), submit)));
  syncAgents();
  instruction.focus();
}
