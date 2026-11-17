// PC Remote web UI. Talks only to /api/v1/remote, so a native app can replace
// this page without any server change. Remote text is always set with
// textContent.

const API = "/api/v1/remote";
const $ = (s) => document.querySelector(s);
const clean = (kids) => kids.flat(Infinity).filter((k) => k != null && k !== false);
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k in el) el[k] = v;
    else el.setAttribute(k, v);
  }
  el.append(...clean(kids));
  return el;
}
const fill = (el, ...kids) => el.replaceChildren(...clean(kids));

const saved = {
  get(k) { try { return localStorage.getItem(k) || ""; } catch { return ""; } },
  set(k, v) { try { v ? localStorage.setItem(k, v) : localStorage.removeItem(k); } catch {} },
};
// The host names the localStorage key that holds the token. When this page is embedded
// in another app, that is the app's own key, so one sign-in serves both. The name is
// needed before the first authenticated call: it comes from host.json (no token needed)
// and is remembered here in case that file cannot be fetched.
const KEY_NAME = "pc_remote.token_key";
let tokenKey = saved.get(KEY_NAME) || "pc_remote.token";
const token = { get: () => saved.get(tokenKey), set: (v) => saved.set(tokenKey, v) };
function useTokenKey(key) {
  if (!key || key === tokenKey) return;
  const current = token.get();
  token.set("");
  tokenKey = key;
  saved.set(KEY_NAME, key);
  if (current) token.set(current);  // carry a token over; never erase the one the host already keeps there
}

// After a few requests in a row cannot reach the computer, say so; the next answer clears it.
let failures = 0;
function connection(ok) {
  failures = ok ? 0 : failures + 1;
  const b = $("#offline"), down = failures >= 2;
  if (down === !b.hidden) return;
  b.textContent = down ? "Connection lost, retrying…" : "";
  b.hidden = !down;
}
const UNREACHABLE = "Could not reach this computer. Check the connection and try again.";

async function call(path, { method = "GET", json, body, params, raw } = {}) {
  const qs = new URLSearchParams(params || {});
  let r;
  try {
    r = await fetch(API + path + (qs.size ? "?" + qs : ""), {
      method, body: json ? JSON.stringify(json) : body,
      headers: { Authorization: "Bearer " + token.get(), ...(json ? { "Content-Type": "application/json" } : {}) },
    });
  } catch { connection(false); throw new Error(UNREACHABLE); }
  connection(true);
  if (r.status === 401) { token.set(""); route(); throw new Error("Signed out"); }
  if (!r.ok) {
    const d = await r.json().catch(() => ({}));
    throw new Error(typeof d.detail === "string" ? d.detail : `Request failed (${r.status})`);
  }
  return raw ? r : r.json();
}

// The live region stays in the page; clearing it first makes a repeated message be announced again.
function toast(msg) {
  const t = $("#toast");
  clearTimeout(toast.timer);
  t.textContent = ""; t.classList.remove("show");
  toast.timer = setTimeout(() => {
    t.textContent = msg; t.classList.add("show");
    toast.timer = setTimeout(() => { t.classList.remove("show"); t.textContent = ""; }, 3000);
  }, 50);
}
const guard = (fn) => async (...a) => { try { return await fn(...a); } catch (e) { toast(e.message); } };

// Destructive buttons need a second tap within 4 seconds instead of a dialog.
function confirmButton(label, cls, action) {
  let armed = null;
  const b = h("button", { class: cls }, label);
  b.onclick = guard(async () => {
    if (!armed) {
      b.textContent = "Tap again to confirm"; b.classList.add("armed");
      armed = setTimeout(() => { armed = null; b.textContent = label; b.classList.remove("armed"); }, 4000);
      return;
    }
    clearTimeout(armed); armed = null; b.textContent = label; b.classList.remove("armed");
    await action();
  });
  return b;
}

// Copy a text box to this device's clipboard. Over plain http (a phone on ZeroTier)
// navigator.clipboard does not exist, so fall back to selecting the text and copying it.
async function copyHere(box) {
  if (window.isSecureContext && navigator.clipboard?.writeText) return navigator.clipboard.writeText(box.value);
  box.focus(); box.select();
  const ok = document.execCommand("copy");
  box.setSelectionRange(box.value.length, box.value.length);
  if (!ok) throw new Error("This browser blocked copying. Select the text and copy it by hand.");
}

const size = (n) => n < 1024 ? n + " B" : n < 2 ** 20 ? (n / 1024).toFixed(0) + " KB" : n < 2 ** 30 ? (n / 2 ** 20).toFixed(1) + " MB" : (n / 2 ** 30).toFixed(1) + " GB";
const uptime = (s) => { const d = Math.floor(s / 86400), hh = Math.floor((s % 86400) / 3600); return d ? `${d}d ${hh}h` : `${hh}h ${Math.floor((s % 3600) / 60)}m`; };
const meter = (pct) => h("div", { class: "meter" + (pct >= 90 ? " hot" : "") }, h("i", { style: `width:${Math.min(100, pct)}%` }));

let info = null, gen = 0, timers = [];
const TABS = [
  ["status", "Status", "◔", (i) => i.features.includes("status")],
  ["controls", "Controls", "▶", (i) => i.actions.length || i.media.length || i.power.length],
  ["clipboard", "Clipboard", "⎘", (i) => i.features.includes("clipboard")],
  ["files", "Files", "▤", (i) => i.features.includes("files")],
  ["screen", "Screen", "▣", (i) => i.features.includes("screenshot")],
];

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
  const view = $("#view"), mine = gen;
  if (!token.get()) {
    $("#tabs").hidden = $("#signout").hidden = $("#home").hidden = true;
    $("#caller").textContent = "";
    return fill(view, loginView());
  }
  try {
    if (!info) info = await call("/info");
  } catch (e) { return fill(view, h("div", { class: "banner bad" }, e.message)); }
  useTokenKey(info.token_key);
  $("#host").textContent = info.hostname;
  $("#caller").textContent = info.caller?.name || "";
  $("#signout").hidden = false;
  const home = $("#home"), href = info.home?.href || "";
  home.hidden = !/^(\/|https?:\/\/)/.test(href);  // a link to a page, never a javascript: URL
  if (!home.hidden) { home.href = href; home.textContent = info.home.label || "Home"; }
  const tabs = TABS.filter(([, , , on]) => on(info));
  const name = tabs.some(([n]) => n === location.hash.slice(1)) ? location.hash.slice(1) : tabs[0]?.[0];
  $("#tabs").hidden = tabs.length < 2;
  fill($("#tabs"), tabs.map(([n, label, ico]) => h("a", { href: "#" + n, "aria-current": n === name ? "page" : null }, h("span", { class: "ico" }, ico), label)));
  if (!name) return fill(view, h("div", { class: "empty" }, "No remote features are enabled on this computer. Turn them on in the [remote] section of its config."));
  try { await VIEWS[name]((...k) => { if (mine === gen) fill(view, k); }); }
  catch (e) { if (mine === gen) fill(view, h("div", { class: "banner bad" }, e.message)); }
}

function loginView() {
  const input = h("input", { id: "token", type: "password", placeholder: "Access token", autocomplete: "current-password", required: true });
  const err = h("p", { class: "small", style: "color:var(--no)" });
  return h("form", { class: "card", style: "max-width:420px;margin:12vh auto 0", onsubmit: async (e) => {
    e.preventDefault();
    let r;
    try { r = await fetch(API + "/info", { headers: { Authorization: "Bearer " + input.value.trim() } }); }
    catch { err.textContent = UNREACHABLE; return; }
    if (r.ok) { token.set(input.value.trim()); info = null; route(); } else err.textContent = "That token was not accepted.";
  } }, h("h1", {}, "PC Remote"), h("p", { class: "muted small" }, "Paste the access token for this computer."),
    h("label", { htmlFor: "token" }, "Access token"), input, err, h("div", { class: "actions" }, h("button", { class: "primary" }, "Sign in")));
}

const VIEWS = {
  async status(render) {
    const draw = async () => {
      const s = await call("/status");
      render(
        h("div", { class: "grid" },
          h("div", { class: "card stat" }, h("div", { class: "muted small" }, `CPU · ${s.cpu.cores} cores`), h("b", {}, Math.round(s.cpu.percent) + "%"), meter(s.cpu.percent)),
          h("div", { class: "card stat" }, h("div", { class: "muted small" }, `Memory · ${s.memory.used_gb}/${s.memory.total_gb} GB`), h("b", {}, Math.round(s.memory.percent) + "%"), meter(s.memory.percent)),
          s.gpus.map((g) => h("div", { class: "card stat" }, h("div", { class: "muted small" }, g.name), h("b", {}, (g.util_percent ?? 0) + "%"),
            h("div", { class: "muted small" }, `${Math.round(g.memory_used_mb / 1024 * 10) / 10}/${Math.round(g.memory_total_mb / 1024 * 10) / 10} GB · ${g.temperature_c}°C`), meter(g.memory_used_mb / g.memory_total_mb * 100))),
          s.battery ? h("div", { class: "card stat" }, h("div", { class: "muted small" }, s.battery.plugged ? "Battery · charging" : "Battery"), h("b", {}, s.battery.percent + "%"), meter(s.battery.percent)) : null,
          s.disks.map((d) => h("div", { class: "card stat" }, h("div", { class: "muted small" }, `Disk ${d.mount} · ${d.used_gb}/${d.total_gb} GB`), h("b", {}, Math.round(d.percent) + "%"), meter(d.percent)))),
        h("p", { class: "muted small" }, `${s.platform} ${s.release} · up ${uptime(s.uptime_s)}`),
        h("h2", {}, "Busiest processes"),
        s.top_processes_age_s == null
          ? h("div", { class: "card muted small" }, "Measuring… the first ranking takes a few seconds on a busy computer.")
          : h("div", { class: "card" }, h("table", {}, h("tr", {}, h("th", {}, "Process"), h("th", { class: "num" }, "CPU"), h("th", { class: "num" }, "Memory")),
          s.top_processes.map((p) => h("tr", {}, h("td", { class: "name" }, p.name), h("td", { class: "num" }, p.cpu_percent + "%"), h("td", { class: "num" }, p.memory_mb + " MB"))))));
    };
    await draw();
    every(4000, draw);
  },

  async controls(render) {
    const out = h("pre", { class: "out", hidden: true });
    const MEDIA = [["prev", "⏮", "Previous"], ["play_pause", "⏯", "Play or pause"], ["next", "⏭", "Next"], ["vol_down", "🔉", "Volume down"], ["mute", "🔇", "Mute"], ["vol_up", "🔊", "Volume up"]];
    render(
      info.actions.length ? [h("h2", {}, "Actions"), h("div", { class: "grid" }, info.actions.map((name) => {
        const b = h("button", { class: "big" }, name);
        b.onclick = guard(async () => {
          b.disabled = true; out.hidden = false; out.textContent = "Running " + name + "…";
          try { const r = await call("/actions/" + encodeURIComponent(name), { method: "POST" }); out.textContent = (r.output || "(no output)") + (r.exit_code ? `\n[exit code ${r.exit_code}]` : ""); }
          finally { b.disabled = false; }
        });
        return b;
      })), out] : null,
      info.media.length ? [h("h2", {}, "Media"), h("div", { class: "grid3" }, MEDIA.filter(([k]) => info.media.includes(k)).map(([k, ico, label]) =>
        h("button", { class: "key", "aria-label": label, title: label, onclick: guard(() => call("/media/" + k, { method: "POST" })) }, ico)))] : null,
      info.power.length ? [h("h2", {}, "Power"), h("div", { class: "actions" }, info.power.map((p) =>
        confirmButton(p[0].toUpperCase() + p.slice(1), p === "lock" ? "" : "danger", async () => { await call("/power/" + p, { method: "POST", json: { confirm: true } }); toast(p + " started"); })))] : null);
  },

  async clipboard(render) {
    const box = h("textarea", { id: "clip", placeholder: "Type or paste here, then send it to the computer." });
    try { box.value = sessionStorage.getItem("remote.clip") || ""; } catch {}
    box.oninput = () => { try { sessionStorage.setItem("remote.clip", box.value); } catch {} };
    render(h("h1", {}, "Clipboard"), h("label", { htmlFor: "clip" }, "Text"), box,
      h("div", { class: "actions" },
        h("button", { class: "primary", onclick: guard(async () => { const r = await call("/clipboard", { method: "PUT", json: { text: box.value } }); toast(`Sent ${r.chars} characters to the computer`); }) }, "Send to computer"),
        h("button", { onclick: guard(async () => { box.value = (await call("/clipboard")).text; box.oninput(); toast("Fetched from the computer"); }) }, "Get from computer")),
      h("button", { class: "link", onclick: guard(async () => { await copyHere(box); toast("Copied on this phone"); }) }, "Copy to this phone's clipboard"));
  },

  async files(render) {
    const list = h("div"), crumbs = h("p", { class: "muted small mono" });
    const picker = h("input", { type: "file", id: "pick", multiple: true, hidden: true });
    const open = guard(async (path) => {
      const d = await call("/files", { params: path ? { path } : {} });
      crumbs.textContent = d.path || "Shared folders";
      fill(list,
        d.path ? h("button", { class: "file", onclick: () => open(d.parent) }, h("span", {}, "↩"), h("span", { class: "n" }, d.parent ? "Up one level" : "Shared folders")) : null,
        d.entries.map((e) => h("button", { class: "file", onclick: () => (e.is_dir ? open(e.path) : download(e)) },
          h("span", {}, e.is_dir ? "📁" : "📄"), h("span", { class: "n" }, e.name), e.is_dir ? null : h("span", { class: "s" }, size(e.size)))),
        d.entries.length ? null : h("div", { class: "empty" }, d.path ? "This folder is empty." : "No folders are shared. Add file_roots to the [remote] config."));
    });
    const download = guard(async (e) => {
      toast("Downloading " + e.name + "…");
      const blob = await (await call("/files/download", { params: { path: e.path }, raw: true })).blob();
      const a = h("a", { href: URL.createObjectURL(blob), download: e.name });
      document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    });
    picker.onchange = guard(async () => {
      for (const f of picker.files) { toast("Sending " + f.name + "…"); await call("/files/upload", { method: "PUT", body: f, params: { name: f.name } }); }
      toast(`Sent ${picker.files.length} file(s) to the computer's inbox`); picker.value = "";
    });
    render(h("div", { class: "row" }, h("h1", {}, "Files"), info.can_upload ? h("button", { class: "primary", onclick: () => picker.click() }, "Send a file") : null), picker, crumbs, list);
    await open(null);
  },

  async screen(render) {
    const img = h("img", { class: "screen", alt: "Screenshot of the computer" });
    const wrap = h("div", { class: "screen-wrap" }, img);
    const when = h("span", { class: "muted small" });
    let live = false, busy = false;
    const shot = guard(async () => {
      if (busy) return; busy = true;
      try {
        const blob = await (await call("/screenshot", { params: { scale: wrap.classList.contains("zoom") ? 1 : 0.5 }, raw: true })).blob();
        const old = img.src; img.src = URL.createObjectURL(blob); if (old) URL.revokeObjectURL(old);
        when.textContent = "Captured " + new Date().toLocaleTimeString();
      } finally { busy = false; }
    });
    const liveBtn = h("button", { onclick: () => { live = !live; liveBtn.textContent = live ? "Stop live view" : "Live view"; } }, "Live view");
    render(h("div", { class: "row" }, h("h1", {}, "Screen"), when),
      h("p", { class: "muted small" }, "A still image, captured only when you ask. Each capture is recorded in the audit log."),
      h("div", { class: "actions" }, h("button", { class: "primary", onclick: shot }, "Capture"), liveBtn,
        h("button", { onclick: () => { wrap.classList.toggle("zoom"); shot(); } }, "Full size")), wrap);
    await shot();
    every(2500, async () => { if (live) await shot(); });
  },
};

$("#signout").onclick = () => { token.set(""); info = null; route(); };
window.addEventListener("hashchange", route);
(async () => {
  try { const r = await fetch("host.json"); if (r.ok) useTokenKey((await r.json()).token_key); } catch {}
  route();
})();
