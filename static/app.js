/* homelab // node map — Cyber TUI dashboard frontend.
   Reads /api/status (sampler snapshot) and /api/system; renders sections
   client-side. services.json on the server is the only registry. */

const POLL_MS = 10000;

const state = {
  status: null,
  sys: null,
  err: null,
  filter: "",
  group: "all",
};

const $ = (sel) => document.querySelector(sel);
const esc = (s) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const pad2 = (n) => String(n).padStart(2, "0");

/* ---------- formatting ---------- */

function fmtMs(ms) {
  if (ms == null) return "–";
  return ms >= 1000 ? (ms / 1000).toFixed(1) + " s" : Math.round(ms) + " ms";
}

function fmtBytes(n) {
  if (n == null) return "–";
  const u = ["B", "K", "M", "G", "T"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return (n < 10 && i ? n.toFixed(1) : Math.round(n)) + u[i];
}

function fmtUptime(sec) {
  if (sec == null) return "–";
  sec = Math.round(sec);
  const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60);
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${pad2(m)}m`;
  return `${m}m`;
}

function pctTxt(u) {
  if (u == null) return "–";
  return u >= 99.95 ? "100%" : u.toFixed(1) + "%";
}

/* ---------- sparkline ---------- */

function sparkSvg(samples, w = 96, h = 22) {
  const s = (samples || []).slice(-30);
  const empty = `<svg class="spark" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true"></svg>`;
  if (s.length < 2) return empty;

  const vals = s.map((v) => (v == null ? null : Math.max(0, v)));
  const max = Math.max(1, ...vals.filter((v) => v != null));
  const n = s.length;
  const px = (i) => 1 + (i / (n - 1)) * (w - 2);
  const py = (v) => h - 2 - Math.min(1, v / max) * (h - 5);

  const segs = [];
  let cur = [];
  let last = null;
  vals.forEach((v, i) => {
    if (v == null) {
      if (cur.length > 1) segs.push(cur);
      cur = [];
    } else {
      const p = [px(i), py(v)];
      cur.push(p);
      last = p;
    }
  });
  if (cur.length > 1) segs.push(cur);

  const lines = segs
    .map(
      (pts) =>
        `<polyline points="${pts.map((p) => p[0].toFixed(1) + "," + p[1].toFixed(1)).join(" ")}" fill="none" stroke="var(--cyan)" stroke-width="1.4" stroke-linejoin="round" stroke-linecap="round" opacity="0.85"/>`
    )
    .join("");
  const dot = last ? `<circle cx="${last[0].toFixed(1)}" cy="${last[1].toFixed(1)}" r="1.9" fill="var(--magenta)"/>` : "";
  return `<svg class="spark" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true">${lines}${dot}</svg>`;
}

/* ---------- uptime bar ---------- */

function uptimeBar(hours) {
  const hs = hours || [];
  const cells = hs
    .map((p, i) => {
      const ago = hs.length - 1 - i;
      const when = ago === 0 ? "this hour" : `${ago}h ago`;
      if (p == null) return `<i class="none" title="${when}: no data"></i>`;
      const cls = p >= 99.5 ? "ok" : p >= 90 ? "warn" : "bad";
      return `<i class="${cls}" title="${when}: ${p}% up"></i>`;
    })
    .join("");
  return `<div class="ubar" role="img" aria-label="24 hour uptime">${cells}</div>`;
}

function uptimePct(up) {
  if (up == null) return `<span class="upct">–</span>`;
  const cls = up >= 99.5 ? "" : up >= 90 ? "low" : "bad";
  return `<span class="upct ${cls}">${pctTxt(up)}</span>`;
}

/* ---------- sections ---------- */

function serviceRow(s) {
  const down = s.state === "down";
  const href = s.url || (s.host ? "http://" + s.host : "");
  const badge = down
    ? `<span class="badge badge-down">down</span>`
    : `<span class="badge badge-up">up</span>`;
  const lat = down ? "no reply" : s.state === "up" ? fmtMs(s.ms) : "–";
  return `<tr class="svc-row ${down ? "down" : ""}"${href ? ` data-href="${esc(href)}" tabindex="0" role="link"` : ""}>
    <td>${badge}</td>
    <td><div class="name">${esc(s.name)}</div><div class="desc">${esc(s.desc || "")}</div></td>
    <td class="mono col-host">${esc(s.host || "")}</td>
    <td class="num"><div class="lat">${sparkSvg(s.samples)}<span class="ms ${down ? "down" : ""}">${lat}</span></div></td>
    <td>${uptimeBar(s.hours)}</td>
    <td class="num">${uptimePct(s.uptime)}</td>
    <td class="go">&#8599;</td>
  </tr>`;
}

function visibleServices() {
  const svcs = state.status?.services || [];
  const q = state.filter.trim().toLowerCase();
  return svcs.filter((s) => {
    if (state.group !== "all" && s.group !== state.group) return false;
    if (!q) return true;
    return [s.name, s.desc, s.host, s.id].join(" ").toLowerCase().includes(q);
  });
}

function renderChips() {
  const svcs = state.status?.services || [];
  const counts = {};
  for (const s of svcs) counts[s.group] = (counts[s.group] || 0) + 1;
  const items = [{ id: "all", label: "all", n: svcs.length }, ...(state.status?.groups || []).map((g) => ({ id: g.id, label: g.label, n: counts[g.id] || 0 }))];
  $("#chips").innerHTML = items
    .map(
      (g) =>
        `<button class="chip" type="button" data-group="${esc(g.id)}" aria-pressed="${g.id === state.group}">${esc(g.label)}<span class="n">${g.n}</span></button>`
    )
    .join("");
}

function renderServices() {
  const rows = visibleServices();
  const body = $("#svc-rows");
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="7" class="empty">no services match “${esc(state.filter)}”</td></tr>`;
    return;
  }
  body.innerHTML = rows.map(serviceRow).join("");
}

function renderStats() {
  const st = state.status;
  if (!st) return;
  const svcs = st.services || [];
  const up = st.summary.up, total = st.summary.total;

  const avgs = svcs.filter((s) => s.state === "up" && s.avg_ms != null).map((s) => s.avg_ms);
  const avg = avgs.length ? avgs.reduce((a, b) => a + b, 0) / avgs.length : null;

  const cutoff = Date.now() / 1000 - 86400;
  const downs24 = (st.events || []).filter((e) => e.type === "down" && e.ts >= cutoff).length;

  const px = st.proxmox;
  let pveFigure = "n/a", pveCap = "not configured", pveCls = "";
  if (px && px.node) {
    const cpu = Math.round(px.node.cpu);
    const mem = Math.round((px.node.mem / px.node.maxmem) * 100);
    pveFigure = `${cpu}<span class="of">% cpu</span>`;
    pveCap = `mem ${mem}% · ${px.guests.length} guests · up ${fmtUptime(px.node.uptime)}`;
    pveCls = cpu >= 90 ? "bad" : cpu >= 75 ? "warn" : "";
  }

  const cards = [
    {
      k: "services",
      fig: `${up}<span class="of">/${total}</span>`,
      cap: up === total ? "all reachable" : `${total - up} unreachable`,
      cls: up === total ? "" : up === 0 ? "bad" : "warn",
    },
    {
      k: "avg latency",
      fig: avg == null ? "–" : `${avg.toFixed(1)}<span class="of"> ms</span>`,
      cap: `mean of ${avgs.length} live checks · 10 min window`,
      cls: "",
    },
    { k: "proxmox", fig: pveFigure, cap: pveCap, cls: pveCls },
    {
      k: "events · 24h",
      fig: `${downs24}`,
      cap: downs24 ? "down transitions" : "no transitions",
      cls: downs24 ? "warn" : "",
    },
  ];

  $("#stats").innerHTML = cards
    .map(
      (c) => `<div class="stat">
        <span class="k">${esc(c.k)}</span>
        <div class="figure ${c.cls}">${c.fig}</div>
        <span class="cap">${esc(c.cap)}</span>
      </div>`
    )
    .join("");
}

function meter(k, value, pct, cap, extra = "") {
  const v = Math.max(0, Math.min(100, pct ?? 0));
  const cls = v >= 90 ? "crit" : v >= 75 ? "hot" : "";
  return `<div class="meter">
    <span class="k">${esc(k)}</span>
    <div class="row"><span class="v ${cls}">${value}</span>${extra}</div>
    <div class="bar"><i class="${cls}" style="width:${v.toFixed(1)}%"></i></div>
    <div class="cap">${esc(cap)}</div>
  </div>`;
}

function renderProxmox() {
  const px = state.status?.proxmox;
  const body = $("#pve-body");
  const meta = $("#pve-meta");
  const title = $("#pve-title");

  if (!px) {
    title.textContent = "Proxmox";
    meta.textContent = "";
    body.innerHTML = `<div class="panel">Proxmox metrics not configured — add <code>PVE_TOKEN</code> to the dashboard env file.</div>`;
    return;
  }
  if (px.error) {
    title.textContent = "Proxmox";
    meta.textContent = "";
    body.innerHTML = `<div class="panel bad">Proxmox API: ${esc(px.error)}</div>`;
    return;
  }

  const n = px.node;
  const memP = (n.mem / n.maxmem) * 100;
  const diskP = (n.disk / n.maxdisk) * 100;
  title.textContent = `Proxmox // ${n.name}`;
  meta.textContent = `${n.status} · ${n.cpus} cores · node up ${fmtUptime(n.uptime)}`;

  const meters = [
    meter("cpu", `${Math.round(n.cpu)}%`, n.cpu, `${n.cpus} cores`, sparkSvg(px.history, 90, 20)),
    meter("memory", `${Math.round(memP)}%`, memP, `${fmtBytes(n.mem)} / ${fmtBytes(n.maxmem)}`),
    meter("disk", `${Math.round(diskP)}%`, diskP, `${fmtBytes(n.disk)} / ${fmtBytes(n.maxdisk)}`),
    meter("node uptime", fmtUptime(n.uptime), 0, `${n.status} · ${n.cpus} cores`),
  ].join("");

  const guests = (px.guests || [])
    .map((g) => {
      const running = g.status === "running";
      const badge = running
        ? `<span class="badge badge-up">running</span>`
        : g.status === "stopped"
        ? `<span class="badge badge-off">stopped</span>`
        : `<span class="badge badge-warn">${esc(g.status)}</span>`;
      const memPct = g.maxmem ? (g.mem / g.maxmem) * 100 : 0;
      return `<tr>
        <td><div class="name">${esc(g.name)}</div></td>
        <td class="mono">${esc(g.kind)} ${esc(g.vmid)}</td>
        <td>${badge}</td>
        <td class="num mono">${running ? Math.round(g.cpu) + "%" : "–"}</td>
        <td class="num mono">${running ? `${fmtBytes(g.mem)} / ${fmtBytes(g.maxmem)}` : "–"} <span class="upct" style="opacity:.6">${running ? Math.round(memPct) + "%" : ""}</span></td>
        <td class="num mono">${running ? fmtUptime(g.uptime) : "–"}</td>
      </tr>`;
    })
    .join("");

  body.innerHTML = `<div class="meters">${meters}</div>
    <div class="table-wrap"><table>
      <thead><tr><th>Guest</th><th>Type</th><th>State</th><th class="num">CPU</th><th class="num">Memory</th><th class="num">Uptime</th></tr></thead>
      <tbody>${guests || `<tr><td colspan="6" class="empty">no guests visible to the token</td></tr>`}</tbody>
    </table></div>`;
}

function renderEvents() {
  const evs = (state.status?.events || []).slice().reverse();
  const body = $("#ev-body");
  if (!evs.length) {
    body.innerHTML = `<div class="panel">No state changes recorded yet — the sampler writes here when a service goes down or comes back.</div>`;
    return;
  }
  const rows = evs
    .slice(0, 8)
    .map((ev) => {
      const t = new Date(ev.ts * 1000);
      const when = `${pad2(t.getHours())}:${pad2(t.getMinutes())}:${pad2(t.getSeconds())}`;
      const date = `${t.getFullYear()}-${pad2(t.getMonth() + 1)}-${pad2(t.getDate())}`;
      const badge = ev.type === "down" ? `<span class="badge badge-down">down</span>` : `<span class="badge badge-up">up</span>`;
      const detail = ev.type === "up" && ev.after != null ? `back after ${fmtUptime(ev.after)}` : ev.type === "down" ? "no reply" : "back";
      return `<tr>
        <td class="mono ev-time">${date} ${when}</td>
        <td>${badge}</td>
        <td>${esc(ev.name)}</td>
        <td class="ev-detail">${esc(detail)}</td>
      </tr>`;
    })
    .join("");
  body.innerHTML = `<div class="table-wrap"><table>
    <thead><tr><th>Time</th><th>Event</th><th>Service</th><th>Detail</th></tr></thead>
    <tbody>${rows}</tbody>
  </table></div>`;
}

function renderHeader() {
  const st = state.status;
  const sys = state.sys;
  if (!st) return;
  const site = st.site || {};
  const interval = st.sampler?.interval || 20;
  $("#subtitle").textContent =
    `${site.subtitle || "lan"} · watching ${st.summary.total} services · sampled every ${interval}s from ${sys ? sys.host : "the lab"}`;
  $("#f-int").textContent = interval;

  const down = st.services.filter((s) => s.state === "down");
  const alert = $("#alert");
  if (down.length) {
    alert.hidden = false;
    alert.textContent = `! ${down.length} unreachable — ${down.map((s) => s.name).join(", ")}`;
  } else {
    alert.hidden = true;
  }
}

function renderAll() {
  if (!state.status) return;
  renderChips();
  renderServices();
  renderStats();
  renderProxmox();
  renderEvents();
  renderHeader();
}

/* ---------- data loop ---------- */

async function load(manual) {
  try {
    const [st, sys] = await Promise.all([
      fetch("/api/status", { cache: "no-store" }).then((r) => r.json()),
      fetch("/api/system", { cache: "no-store" }).then((r) => r.json()),
    ]);
    state.status = st;
    state.sys = sys;
    state.err = null;
    document.querySelector("#live-dot").classList.remove("stale");
    renderAll();
  } catch (e) {
    state.err = e.message || "api down";
    document.querySelector("#live-dot").classList.add("stale");
    const alert = $("#alert");
    alert.hidden = false;
    alert.textContent = `! dashboard API not answering — retrying (${state.err})`;
  }
}

function tick() {
  const now = new Date();
  $("#clock").textContent = `${pad2(now.getHours())}:${pad2(now.getMinutes())}:${pad2(now.getSeconds())}`;
  if (state.status) {
    const age = Math.max(0, Math.round(Date.now() / 1000 - state.status.ts));
    $("#f-age").textContent = age < 2 ? "just now" : `${age}s ago`;
    const stale = age > (state.status.sampler?.interval || 20) * 3;
    document.querySelector("#live-dot").classList.toggle("stale", stale);
  }
}

/* ---------- interaction ---------- */

$("#chips").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-group]");
  if (!b) return;
  state.group = b.dataset.group;
  renderChips();
  renderServices();
});

$("#filter").addEventListener("input", (e) => {
  state.filter = e.target.value;
  renderServices();
});

$("#svc-rows").addEventListener("click", (e) => {
  const row = e.target.closest(".svc-row[data-href]");
  if (!row) return;
  const href = row.dataset.href;
  if (href.startsWith("/")) location.href = href;
  else window.open(href, "_blank", "noopener");
});

$("#svc-rows").addEventListener("keydown", (e) => {
  const row = e.target.closest(".svc-row[data-href]");
  if (row && (e.key === "Enter" || e.key === " ")) {
    e.preventDefault();
    row.click();
  }
});

document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const inInput = e.target instanceof HTMLInputElement;
  if (e.key === "/" && !inInput) {
    e.preventDefault();
    $("#filter").focus();
    return;
  }
  if (e.key === "Escape" && inInput) {
    $("#filter").value = "";
    state.filter = "";
    $("#filter").blur();
    renderServices();
    return;
  }
  if (inInput) return;
  if (e.key === "r") {
    load();
    return;
  }
  const chips = [...document.querySelectorAll("#chips .chip")];
  const idx = parseInt(e.key, 10) - 1;
  if (idx >= 0 && idx < chips.length) {
    state.group = chips[idx].dataset.group;
    renderChips();
    renderServices();
  }
});

load();
setInterval(load, POLL_MS);
setInterval(tick, 1000);
tick();
