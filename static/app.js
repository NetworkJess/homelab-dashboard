/* homelab // command centre — Cyber TUI frontend.
   Reads /api/status (sampler snapshot) and /api/system; renders client-side.
   services.json on the server is the only registry. Private overlays inject
   #irmc (before #proxmox), #openrouter / #gamesbox (after #proxmox). */

const POLL_MS = 10000;

const state = {
  status: null,
  sys: null,
  err: null,
  group: "all",
  filter: "",
  pal: { open: false, sel: 0, items: [] },
};

const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>\"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const pad2 = (n) => String(n).padStart(2, "0");

/* ---------- formatting ---------- */
function fmtMs(ms) {
  if (ms == null) return "–";
  return ms >= 1000 ? (ms / 1000).toFixed(1) + "s" : Math.round(ms) + "ms";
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
function pctTxt(u) { return u == null ? "–" : u >= 99.95 ? "100%" : u.toFixed(1) + "%"; }

/* ---------- sparkline ---------- */
function sparkSvg(samples, w = 82, h = 20) {
  const s = (samples || []).slice(-30);
  if (s.length < 2) return "";
  const vals = s.map((v) => (v == null ? null : Math.max(0, v)));
  const max = Math.max(1, ...vals.filter((v) => v != null));
  const n = s.length;
  const px = (i) => 1 + (i / (n - 1)) * (w - 2);
  const py = (v) => h - 2 - Math.min(1, v / max) * (h - 5);
  const segs = []; let cur = []; let last = null;
  vals.forEach((v, i) => {
    if (v == null) { if (cur.length > 1) segs.push(cur); cur = []; }
    else { const p = [px(i), py(v)]; cur.push(p); last = p; }
  });
  if (cur.length > 1) segs.push(cur);
  const lines = segs.map((pts) =>
    `<polyline points="${pts.map((p) => p[0].toFixed(1) + "," + p[1].toFixed(1)).join(" ")}" fill="none" stroke="var(--cyan)" stroke-width="1.3" stroke-linejoin="round" stroke-linecap="round" opacity=".85"/>`
  ).join("");
  const dot = last ? `<circle cx="${last[0].toFixed(1)}" cy="${last[1].toFixed(1)}" r="1.7" fill="var(--magenta)"/>` : "";
  return `<svg class="spark" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true">${lines}${dot}</svg>`;
}

/* ---------- uptime bar ---------- */
function uptimeBar(hours) {
  const hs = hours || [];
  const cells = hs.map((p, i) => {
    const ago = hs.length - 1 - i;
    const when = ago === 0 ? "this hour" : `${ago}h ago`;
    if (p == null) return `<i class="none" title="${when}: no data"></i>`;
    const cls = p >= 99.5 ? "ok" : p >= 90 ? "warn" : "bad";
    return `<i class="${cls}" title="${when}: ${p}% up"></i>`;
  }).join("");
  return `<div class="ubar" role="img" aria-label="24 hour uptime">${cells}</div>`;
}
function uptimePct(up) {
  const cls = up == null ? "" : up >= 99.5 ? "" : up >= 90 ? "low" : "bad";
  return `<span class="upct ${cls}">${pctTxt(up)}</span>`;
}

/* ---------- service card ---------- */
function serviceCard(s) {
  const down = s.state === "down";
  const href = s.url || (s.host ? "http://" + s.host : "");
  const lat = down ? "no reply" : s.ms != null ? fmtMs(s.ms) : "–";
  const sub = s.host ? `${esc(s.host)}${s.group ? " · " + esc(s.group) : ""}` : esc(s.desc || "");
  return `<div class="card ${down ? "down" : ""}"${href ? ` data-href="${esc(href)}" tabindex="0" role="link" aria-label="${esc(s.name)}"` : ""}>
    <div class="head"><span class="dot ${down ? "down" : "up"}"></span><span class="name">${esc(s.name)}</span></div>
    <div class="desc">${sub}</div>
    <div class="metrics">
      <span class="lat ${down ? "bad" : ""}"><b>${lat}</b></span>
      ${sparkSvg(s.samples, 62, 16)}
      ${uptimePct(s.uptime)}
    </div>
    ${uptimeBar(s.hours)}
  </div>`;
}

function deviceCard(s) {
  let down = s.state === "down";
  let note = down ? "no reply" : s.ms != null ? fmtMs(s.ms) : "–";
  // pve-main: the HTTP poke can succeed while the API behind it is dead (a hung
  // host still answers nothing) — so its row follows the Proxmox payload's
  // freshness instead of the check alone.
  if (s.id === "pve") {
    const px = state.status?.proxmox;
    const apiDown = !px || px.error;
    if (apiDown) {
      down = true;
      note = px && px.age ? `no API · ${Math.round(px.age)}s` : "no API answer";
    }
  }
  const href = s.url || (s.host ? "http://" + s.host : "");
  return `<div class="dev ${down ? "down" : ""}"${href ? ` data-href="${esc(href)}" tabindex="0" role="link" aria-label="${esc(s.name)}"` : ""}>
    <span class="dot ${down ? "down" : "up"}"></span>
    <span class="dev-name">${esc(s.name)}</span>
    <span class="dev-host">${esc(s.host || "")}</span>
    <span class="dev-lat ${down ? "bad" : ""}">${esc(note)}</span>
    <span class="dev-upt">${pctTxt(s.uptime)}</span>
  </div>`;
}

function renderDevices() {
  const svcs = state.status?.services || [];
  const devs = svcs.filter((s) => s.kind === "device");
  const wrap = $("#dev-cards");
  if (!wrap) return;
  wrap.innerHTML = devs.map(deviceCard).join("") || `<div class="panel">no hosts in the registry</div>`;
  const apiDown = !state.status?.proxmox || !!state.status?.proxmox?.error;
  const down = devs.filter((s) => s.state === "down" || (s.id === "pve" && apiDown)).length;
  $("#dev-legend").textContent = `${devs.length - down}/${devs.length} reachable · hosts, relays, out-of-band`;
}

function visibleServices() {
  const svcs = state.status?.services || [];
  const q = state.filter.trim().toLowerCase();
  return svcs.filter((s) => {
    if (s.kind === "device") return false; // shown under devices
    if (state.group !== "all" && state.group !== "apps" && s.group !== state.group) return false;
    if (!q) return true;
    return [s.name, s.desc, s.host, s.id].join(" ").toLowerCase().includes(q);
  });
}

function renderChips() {
  const svcs = state.status?.services || [];
  const counts = {};
  for (const s of svcs) counts[s.group] = (counts[s.group] || 0) + 1;
  // devices (core/compute) live in their own section, so the chips only offer
  // the app groups — otherwise "core" would render an empty service list
  const appGroups = (state.status?.groups || []).filter((g) => g.id !== "core" && g.id !== "compute");
  const nApps = svcs.filter((s) => s.kind !== "device").length;
  const items = [{ id: "all", label: "all apps", n: nApps }];
  // one app group needs no chip — "all apps" already is that filter
  if (appGroups.length > 1) items.push(...appGroups.map((g) => ({ id: g.id, label: g.label, n: counts[g.id] || 0 })));
  // a lone "all apps" chip is noise — hide the row when there is nothing to filter
  $("#chips").style.display = items.length > 1 ? "" : "none";
  $("#chips").innerHTML = items.map((g) =>
    `<button type="button" data-group="${esc(g.id)}" aria-pressed="${g.id === state.group}">${esc(g.label)}</button>`
  ).join("");
}

function renderServices() {
  const rows = visibleServices();
  const wrap = $("#svc-cards");
  if (!rows.length) {
    wrap.innerHTML = `<div class="panel">no services match “${esc(state.filter)}”</div>`;
    return;
  }
  wrap.innerHTML = rows.map(serviceCard).join("");
  const appTotal = (state.status?.services || []).filter((s) => s.kind !== "device").length;
  $("#svc-legend").textContent = `${rows.length} of ${appTotal} apps · spark = latency · bar = 24h`;
}

/* ---------- status strip ---------- */
function renderStats() {
  const st = state.status;
  if (!st) return;
  const svcs = st.services || [];
  const up = st.summary.up, total = st.summary.total;
  const avgs = svcs.filter((s) => s.state === "up" && s.avg_ms != null).map((s) => s.avg_ms);
  const avg = avgs.length ? avgs.reduce((a, b) => a + b, 0) / avgs.length : null;
  const cutoff = Date.now() / 1000 - 86400;
  const downs24 = (st.events || []).filter((e) => e.type === "down" && e.ts >= cutoff).length;
  const withUptime = svcs.filter((s) => s.uptime != null);
  const fleet = withUptime.length ? withUptime.reduce((a, s) => a + s.uptime, 0) / withUptime.length : null;

  const px = st.proxmox;
  let pveFig = "n/a", pveCap = "not configured", pveCls = "";
  if (px && px.node) {
    const cpu = Math.round(px.node.cpu);
    const age = px.age != null ? Math.round(px.age) : null;
    pveFig = cpu + "%";
    pveCap = `${px.node.status} · ${px.guests.length} guests` + (age != null && age > 30 ? ` · ${age}s old` : "");
    pveCls = cpu >= 90 ? "bad" : cpu >= 75 ? "warn" : "ok";
  } else if (px && px.error) {
    pveFig = "down";
    pveCap = px.age ? `no API answer · ${Math.round(px.age)}s` : "no API answer";
    pveCls = "bad";
  } else if (!px && st.proxmox_configured) {
    // token is configured but there is no payload at all: the host is not answering
    pveFig = "down";
    pveCap = "no API answer";
    pveCls = "bad";
  }

  const cells = [
    { k: "services", fig: `${up}/${total}`, cap: up === total ? "all reachable" : `${total - up} unreachable`, cls: up === total ? "ok" : up === 0 ? "bad" : "warn" },
    { k: "avg latency", fig: avg == null ? "–" : Math.round(avg) + "ms", cap: `${avgs.length} live checks`, cls: "" },
    { k: "pve-main", fig: pveFig, cap: pveCap, cls: pveCls },
    { k: "events · 24h", fig: String(downs24), cap: downs24 ? "down transitions" : "no transitions", cls: downs24 ? "warn" : "ok" },
    { k: "fleet uptime · 24h", fig: pctTxt(fleet), cap: `mean of ${withUptime.length} services`, cls: fleet == null ? "" : fleet >= 99.5 ? "ok" : fleet >= 95 ? "warn" : "bad" },
  ];
  $("#stats").innerHTML = cells.map((c) =>
    `<div class="stat"><span class="k">${esc(c.k)}</span><div class="figure ${c.cls}">${c.fig}</div><span class="cap">${esc(c.cap)}</span></div>`
  ).join("");
}

/* ---------- proxmox ---------- */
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
  const body = $("#pve-body"), meta = $("#pve-meta"), title = $("#pve-title");
  if (!px) {
    title.textContent = "proxmox";
    meta.textContent = "";
    body.innerHTML = `<div class="panel">proxmox metrics not configured — add <code>PVE_TOKEN</code> to the dashboard env.</div>`;
    return;
  }
  if (px.error) {
    title.textContent = "proxmox";
    meta.textContent = "";
    body.innerHTML = `<div class="panel bad">proxmox API: ${esc(px.error)}</div>`;
    return;
  }
  const n = px.node;
  const memP = (n.mem / n.maxmem) * 100;
  const diskP = (n.disk / n.maxdisk) * 100;
  title.textContent = `proxmox // ${n.name}`;
  meta.textContent = `${n.status} · ${n.cpus} cores · up ${fmtUptime(n.uptime)}`;

  const meters = [
    meter("cpu", Math.round(n.cpu) + "%", n.cpu, `${n.cpus} cores`, sparkSvg(px.history, 74, 18)),
    meter("memory", Math.round(memP) + "%", memP, `${fmtBytes(n.mem)} / ${fmtBytes(n.maxmem)}`),
    meter("disk", Math.round(diskP) + "%", diskP, `${fmtBytes(n.disk)} / ${fmtBytes(n.maxdisk)}`),
    meter("node uptime", fmtUptime(n.uptime), 0, `${n.status} · ${n.cpus} cores`),
  ].join("");

  const guests = (px.guests || []).map((g) => {
    const running = g.status === "running";
    const badge = running
      ? `<span class="badge badge-up">running</span>`
      : g.status === "stopped" ? `<span class="badge badge-off">stopped</span>`
      : `<span class="badge badge-warn">${esc(g.status)}</span>`;
    const memPct = g.maxmem ? (g.mem / g.maxmem) * 100 : 0;
    return `<tr>
      <td><div class="name">${esc(g.name)}</div></td>
      <td class="mono">${esc(g.kind)} ${esc(g.vmid)}</td>
      <td>${badge}</td>
      <td class="num mono">${running ? Math.round(g.cpu) + "%" : "–"}</td>
      <td class="num mono">${running ? `${fmtBytes(g.mem)} / ${fmtBytes(g.maxmem)}` : "–"}</td>
      <td class="num mono">${running ? fmtUptime(g.uptime) : "–"}</td>
    </tr>`;
  }).join("");

  body.innerHTML = `<div class="meters">${meters}</div>
    <div class="table-wrap"><table>
      <thead><tr><th>guest</th><th>type</th><th>state</th><th class="num">cpu</th><th class="num">memory</th><th class="num">uptime</th></tr></thead>
      <tbody>${guests || `<tr><td colspan="6" class="empty">no guests visible to the token</td></tr>`}</tbody>
    </table></div>`;
}

/* ---------- disks ---------- */
function fmtAge(s) {
  if (s == null) return "never";
  if (s < 90) return Math.round(s) + "s ago";
  if (s < 5400) return Math.round(s / 60) + "m ago";
  return Math.round(s / 3600) + "h ago";
}

function pctBar(pct) {
  const v = Math.max(0, Math.min(100, pct || 0));
  const cls = v >= 90 ? "crit" : v >= 75 ? "hot" : "";
  return `<div class="mini-bar"><i class="${cls}" style="width:${v.toFixed(1)}%"></i></div>`;
}

function diskRow(kind, label, sub, used, total) {
  const pct = total ? (used / total) * 100 : 0;
  const cls = pct >= 90 ? "bad" : pct >= 75 ? "warn" : "";
  return `<div class="disk-row" title="${esc(sub)}">
    <span class="dk">${esc(kind)}</span>
    <span class="dname">${esc(label)}</span>
    <span class="dnum ${cls}">${fmtBytes(used)} / ${fmtBytes(total)}</span>
    <span class="dpct ${cls}">${Math.round(pct)}%</span>
    ${pctBar(pct)}
  </div>`;
}

function driveRow(d) {
  const wear = typeof d.wear === "number" ? d.wear : null;
  const ok = (d.health || "").toUpperCase() === "PASSED";
  const health = ok ? "ok" : "bad";
  const size = d.size ? fmtBytes(d.size) : "?";
  const bits = [size, d.type || "", d.used || ""].filter(Boolean).join(" · ");
  return `<div class="disk-row" title="${esc((d.vendor + " " + d.model).trim())} · ${esc(d.serial)}">
    <span class="dk drv">drv</span>
    <span class="dname">${esc((d.model || d.dev || "").replace(/_/g, " "))}</span>
    <span class="dnum">${esc(bits)}</span>
    <span class="dpct ${health}">${esc(d.health || "?")}</span>
    ${wear != null ? pctBar(100 - wear) : pctBar(0)}
  </div>`;
}

function renderDisks() {
  const body = $("#disk-body");
  if (!body) return;
  const rows = [];
  const px = state.status?.proxmox;
  if (px && !px.error && (px.storages || []).length) {
    for (const st of px.storages) {
      rows.push(diskRow("pve", st.name, `${st.type} · ${st.content}${st.active ? "" : " · inactive"}`, st.used, st.total));
    }
  }
  for (const d of (state.sys?.disks || [])) {
    rows.push(diskRow("pi", d.mount, `${d.fs} · ${d.device}`, d.used, d.total));
  }
  const physical = state.sys?.physical || [];
  for (const d of physical) {
    rows.push(driveRow(d));
  }
  body.innerHTML = rows.length
    ? `<div class="disk-list">${rows.join("")}</div>`
    : `<div class="panel">no filesystem data yet</div>`;
  const legend = $("#disk-legend");
  if (legend) legend.textContent = `${rows.length} volumes · ${physical.length} drives ${physical.length ? "· health from SMART" : ""}`;
}

/* ---------- access (ssh) ---------- */
function personRow(u) {
  const rights = u.admin ? (u.sudo === "all" ? "admin · sudo ALL" : "admin")
                         : u.sudo && u.sudo !== "none" ? `sudo ${u.sudo}` : "no sudo";
  const keys = u.keys == null ? "no key file" : `${u.keys} key${u.keys === 1 ? "" : "s"}`;
  const last = !u.last_login || u.last_login === "never" || u.last_login === "unknown"
    ? (u.last_login || "unknown") : u.last_login;
  return `<div class="person ${u.admin ? "wadmin" : ""}" title="${esc(u.shell || "")}">
    <span class="pname">${esc(u.name)}</span>
    <span class="ppurpose">${esc(u.purpose || "—")}</span>
    <span class="prights ${u.admin ? "ok" : ""}">${esc(rights)}</span>
    <span class="pmeta">${esc(keys)}</span>
    <span class="plast">${esc(last)}</span>
  </div>`;
}

function renderPeople() {
  const box = $("#people-body");
  if (!box) return;
  const p = state.sys?.people;
  if (!p || p.error) {
    box.innerHTML = `<div class="panel dim">${esc(p?.error || "no inventory yet")}</div>`;
    return;
  }
  const hosts = (p.hosts || []).slice().sort((a, b) => (b.reachable ? 1 : 0) - (a.reachable ? 1 : 0));
  const reachable = hosts.filter((h) => h.reachable).length;
  const accounts = hosts.reduce((n, h) => n + (h.users || []).length, 0);
  const parts = hosts.map((h) => {
    if (!h.reachable) {
      return `<div class="phost"><div class="phead"><span class="dot down"></span>
        <span class="pname">${esc(h.name)}</span><span class="pmeta">${esc(h.target)}</span>
        <span class="plast bad">${esc(h.error || "not reachable")}</span></div></div>`;
    }
    const dh = (state.sys?.ansible?.hosts || []).find((x) => x.host === h.id);
    const badge = dh && (dh.changed || dh.unreachable || dh.failed)
      ? `<span class="drift-badge">${dh.unreachable ? "unreachable" : dh.changed + " to change"}</span>` : "";
    return `<div class="phost"><div class="phead"><span class="dot up"></span>
      <span class="pname">${esc(h.name)}</span><span class="pmeta">${esc(h.target)}</span>
      ${badge}
      <span class="plast">${(h.users || []).length} account${(h.users || []).length === 1 ? "" : "s"}</span></div>
      ${(h.users || []).map(personRow).join("")}</div>`;
  }).join("");
  const tn = (p.tailnet?.devices || []).map((d) =>
    `<span class="tchip ${d.online ? "on" : ""}">${esc(d.name)}${d.user ? " · " + esc(d.user) : ""}</span>`).join("");
  box.innerHTML = `<div class="panel people-panel">${parts}</div>
    ${tn ? `<div class="panel tailnet"><span class="dim">tailnet</span> ${tn}</div>` : ""}`;
  const applyBtn = $("#ppl-apply");
  if (applyBtn) {
    const pending = (state.sys?.ansible?.total_changes || 0) > 0 ||
      (state.sys?.ansible?.hosts || []).some((h) => h.unreachable || h.failed);
    // always visible: with drift it applies, converged it re-checks on demand
    applyBtn.classList.remove("hidden");
    applyBtn.textContent = pending ? "apply drift" : "recheck";
    applyBtn.dataset.mode = pending ? "apply" : "check";
  }
  const drift = state.sys?.ansible;
  let driftTxt = "";
  if (drift && !drift.error) {
    const pending = drift.total_changes || 0;
    const flagged = (drift.hosts || []).filter((h) => h.changed || h.unreachable || h.failed);
    driftTxt = pending || flagged.length
      ? ` · drift: ${pending} change${pending === 1 ? "" : "s"} (${flagged.map((h) => h.host).join(", ")})`
      : " · drift: converged";
  } else if (drift && drift.error) {
    driftTxt = " · drift: unchecked";
  }
  const legend = $("#ppl-legend");
  if (legend) legend.textContent =
    `${reachable}/${hosts.length} hosts · ${accounts} accounts · collected ${fmtAge(p.age)}${driftTxt}`;
}

function fmtRate(b) {
  if (b == null) return "–";
  const u = ["B/s", "KB/s", "MB/s", "GB/s"];
  let i = 0, v = b;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return `${v < 10 ? v.toFixed(1) : Math.round(v)} ${u[i]}`;
}

function fmtGb(n) {
  if (n == null) return "–";
  return n >= 100 ? `${Math.round(n)} GB` : `${n.toFixed(1)} GB`;
}

function metBar(pct, cls) {
  const v = Math.max(0, Math.min(100, pct || 0));
  return `<div class="met-bar"><i class="${cls || ""}" style="width:${v}%"></i></div>`;
}

function renderMetrics() {
  const body = $("#met-body");
  if (!body) return;
  const m = state.sys?.metrics;
  const legend = $("#met-legend");
  const hosts = m?.hosts || [];
  if (!m || (m.error && !hosts.length)) {
    if (legend) legend.textContent = "per-host cpu · memory · disk · net";
    body.innerHTML = `<div class="panel dim">${esc(m?.error || "no metrics yet")}</div>`;
    return;
  }
  if (legend) {
    const stale = m.stale ? " · stale" : "";
    legend.textContent = `${hosts.length} hosts · beszel · ${m.age != null ? fmtAge(m.age) : ""}${stale}`;
  }
  body.innerHTML = `<div class="panel met-panel">${hosts.map((h) => {
    const up = h.status === "up";
    const upd = h.updates || { total: 0, security: 0 };
    const svc = h.services || { total: 0, failed: 0 };
    const badges = [];
    if (upd.total) {
      badges.push(`<span class="badge ${upd.security ? "bad" : "warn"}">${upd.total} updates${upd.security ? ` · ${upd.security} security` : ""}</span>`);
    } else if (up) {
      badges.push(`<span class="badge ok">up to date</span>`);
    }
    if (svc.failed) badges.push(`<span class="badge bad">${svc.failed} failed units</span>`);
    return `<div class="met-row ${up ? "" : "off"}">
      <div class="met-id">
        <span class="dot ${up ? "up" : "down"}"></span>
        <span class="met-name">${esc(h.name)}</span>
        <span class="met-sub">${esc(h.cores ? h.cores + " cores" : "")}${h.uptime ? " · " + fmtUptime(h.uptime) : ""}</span>
      </div>
      <div class="met-meters">
        <div class="meter"><span class="met-k">cpu</span><span class="met-v">${h.cpu != null ? Math.round(h.cpu) : "–"}%</span>${metBar(h.cpu)}</div>
        <div class="meter"><span class="met-k">mem</span><span class="met-v">${h.mem_pct != null ? Math.round(h.mem_pct) : "–"}%</span>${metBar(h.mem_pct)}<span class="met-sub">${fmtGb(h.mem_used)}/${fmtGb(h.mem_total)}</span></div>
        <div class="meter"><span class="met-k">disk</span><span class="met-v">${h.disk_pct != null ? Math.round(h.disk_pct) : "–"}%</span>${metBar(h.disk_pct)}<span class="met-sub">${fmtGb(h.disk_used)}/${fmtGb(h.disk_total)}</span></div>
      </div>
      <div class="met-net"><span class="met-k">net</span><span>↓ ${fmtRate(h.net_rx)}</span><span>↑ ${fmtRate(h.net_tx)}</span>
        <span class="met-k">load</span><span>${Array.isArray(h.load) ? h.load[0].toFixed(2) : (h.load ?? "–")}</span></div>
      <div class="met-badges">${badges.join("") || '<span class="dim">–</span>'}</div>
    </div>`;
  }).join("")}</div>`;
}

function renderDocker() {
  const body = $("#dock-body");
  if (!body) return;
  const d = state.sys?.metrics?.docker;
  const legend = $("#dock-legend");
  if (!d || !d.available) {
    if (legend) legend.textContent = "containers on this host";
    body.innerHTML = `<div class="panel dim">no docker on the metrics host</div>`;
    return;
  }
  if (legend) legend.textContent = `media CT · ${d.running}/${d.total} running`;
  body.innerHTML = `<div class="panel dock-panel">${d.containers.map((c) => `
    <div class="dock-row ${c.state === "running" ? "" : "off"}">
      <span class="dot ${c.state === "running" ? "up" : "down"}"></span>
      <span class="dock-name">${esc(c.name)}</span>
      <span class="dock-status">${esc(c.status || c.state)}</span>
      <span class="dock-image">${esc(c.image)}</span>
    </div>`).join("")}</div>`;
}

function renderSamba() {
  const usersBox = $("#smb-users");
  const sharesBox = $("#smb-shares");
  if (!usersBox || !sharesBox) return;
  const s = state.sys?.samba;
  const legend = $("#smb-legend");
  if (!s || s.error) {
    if (legend) legend.textContent = "accounts & shares on dev-homelab";
    usersBox.innerHTML = `<span class="dim">${esc(s?.error || "no data")}</span>`;
    sharesBox.innerHTML = "";
    return;
  }
  const users = Object.keys(s.users || {});
  const shares = s.shares || {};
  if (legend) legend.textContent =
    `${users.length} account${users.length === 1 ? "" : "s"} · ${Object.keys(shares).length} share${Object.keys(shares).length === 1 ? "" : "s"}`;

  usersBox.innerHTML = users.map((u) => {
    const enabled = (s.users?.[u] || {}).enabled === true;
    return `<span class="smb-user ${enabled ? "" : "off"}">
      <span>${esc(u)}</span>
      <button class="chip-x" data-op="passwd" data-user="${esc(u)}" title="new password">↻</button>
      <button class="chip-x" data-op="${enabled ? "disable" : "enable"}" data-user="${esc(u)}" title="${enabled ? "disable" : "enable"}">${enabled ? "⏸" : "▶"}</button>
      <button class="chip-x" data-op="delete" data-user="${esc(u)}" title="delete account">✕</button>
    </span>`;
  }).join("") || `<span class="dim">none yet — create one above</span>`;

  sharesBox.innerHTML = Object.entries(shares).map(([name, sh]) => {
    const members = (sh.users || []).map((u) => `<span class="smb-chip">${esc(u)}
        <button class="chip-x" data-op="revoke" data-user="${esc(u)}" data-share="${esc(name)}" title="revoke">×</button></span>`).join("");
    const missing = users.filter((u) => !(sh.users || []).includes(u));
    const adder = missing.length
      ? `<select class="mini-input mini-select" data-share="${esc(name)}">
           <option value="">grant…</option>${missing.map((u) => `<option value="${esc(u)}">${esc(u)}</option>`).join("")}
         </select>`
      : `<span class="dim">everyone has it</span>`;
    return `<div class="smb-share">
      <div class="smb-head-row">
        <span class="pname">${esc(name)}</span>
        <span class="pmeta">${esc(sh.path || "")}</span>
        <span class="pmeta ${sh.writable ? "" : "warn"}">${sh.writable ? "read/write" : "read only"}</span>
        <span class="spacer"></span>
        ${name === "homelab" ? `<span class="dim">main share</span>` : `<button class="chip-x" data-op="share-del" data-share="${esc(name)}" title="remove share">✕</button>`}
      </div>
      <div class="smb-members">${members || '<span class="dim">nobody yet</span>'} ${adder}</div>
    </div>`;
  }).join("") || `<span class="dim">no shares</span>`;
}

async function sambaOp(op, user, share, extra) {
  const msg = $("#smb-msg") || $("#ns-msg");
  if (msg) { msg.textContent = ""; msg.className = "apply-msg"; }
  try {
    const r = await fetch("/api/samba", {
      method: "POST",
      headers: { "X-Requested-With": "dashboard", "Content-Type": "application/json" },
      body: JSON.stringify(Object.assign({ op, user, share }, extra || {})),
    });
    const d = await r.json();
    if (d.password && msg) {
      msg.textContent = `${user} created — password: ${d.password}  (copy it now, shown once)`;
      msg.className = "apply-msg ok";
    } else if (msg) {
      msg.textContent = d.ok ? `${op} ${user || ""} ${d.error ? "· " + d.error : ""}`.trim() : (d.error || "failed");
      msg.className = "apply-msg " + (d.ok ? "ok" : "bad");
    }
    load();
  } catch (e) {
    if (msg) { msg.textContent = "request failed"; msg.className = "apply-msg bad"; }
  }
}

function renderImage() {
  const body = $("#img-body");
  if (!body) return;
  const img = state.sys?.image;
  const legend = $("#img-legend");
  if (!img || img.error) {
    if (legend) legend.textContent = "sd card · newest";
    body.innerHTML = `<div class="panel dim">${esc(img?.error || "no image yet")}</div>`;
    return;
  }
  const mb = (img.size / 1e9).toFixed(1);
  if (legend) legend.textContent = `sd card · ${fmtAge(img.age)}`;
  body.innerHTML = `<div class="panel img-panel">
    <div class="img-name">${esc(img.name)}</div>
    <div class="img-meta">${mb} GB${img.sha ? " · sha " + esc(img.sha) : ""}${img.older ? " · " + img.older + " older" : ""}</div>
    <a class="img-btn" href="${esc(img.url)}" download>download image</a>
    ${(img.others || []).map((o) => `<a class="img-alt" href="${esc(o.url)}" download>${esc(o.name.replace("pi-monitor-", ""))} · ${(o.size / 1e9).toFixed(1)} GB</a>`).join("")}
  </div>`;
}

function renderActions() {
  const body = $("#act-body");
  if (!body) return;
  const acts = state.sys?.actions || [];
  const legend = $("#act-legend");
  if (legend) legend.textContent = acts.length ? `${acts.length} recent · newest first` : "what the dashboard did";
  if (!acts.length) {
    body.innerHTML = `<div class="panel dim">nothing yet — power, apply and ssh actions land here</div>`;
    return;
  }
  body.innerHTML = `<div class="panel act-list">${acts.map((a) => `
    <div class="act">
      <span class="act-dot ${a.ok ? "ok" : "bad"}"></span>
      <span class="act-name">${esc(a.action)}</span>
      <span class="act-detail">${esc(a.detail || "")}</span>
      <span class="act-ago">${fmtAge(a.ago)}</span>
    </div>`).join("")}</div>`;
}

async function applyDrift() {
  const btn = $("#ppl-apply");
  const msg = $("#ppl-apply-msg");
  const drift = state.sys?.ansible || {};
  const hosts = (drift.hosts || []).filter((h) => h.changed || h.unreachable || h.failed).map((h) => h.host);
  const n = drift.total_changes || 0;
  if (!confirm(`Apply ${n} change${n === 1 ? "" : "s"} to ${hosts.join(", ") || "the lab"}?\n\nThis runs users.yml for real (accounts + keys + sudoers).`)) return;
  btn.disabled = true;
  btn.textContent = btn.dataset.mode === "check" ? "checking…" : "applying…";
  if (msg) { msg.textContent = ""; msg.className = "apply-msg"; }
  try {
    const endpoint = btn.dataset.mode === "check" ? "/api/drift-check" : "/api/apply-drift";
    const r = await fetch(endpoint, {
      method: "POST",
      headers: { "X-Requested-With": "dashboard", "Content-Type": "application/json" },
      body: "{}",
    });
    const d = await r.json();
    if (msg) {
      const left = d.drift?.total_changes ?? 0;
      msg.textContent = d.ok
        ? (btn.dataset.mode === "check" ? `checked · ${left} pending` : `applied in ${d.seconds}s · ${left} left`)
        : `failed (exit ${d.exit})`;
      msg.className = "apply-msg " + (d.ok ? "ok" : "bad");
    }
  } catch (e) {
    if (msg) { msg.textContent = "request failed"; msg.className = "apply-msg bad"; }
  }
  btn.disabled = false;
  btn.textContent = "recheck";
  load();
}

function renderAccess() {
  const body = $("#access-body");
  if (!body) return;
  const hosts = state.sys?.access || [];
  const t = state.sys?.sshterm;
  const term = t
    ? location.protocol === "https:"
      ? `https://${location.hostname}:${t.https_port}`
      : `http://${location.hostname}:${t.http_port}`
    : "";
  if (!hosts.length) {
    body.innerHTML = `<div class="panel">no hosts in access.json</div>`;
    return;
  }
  body.innerHTML = `<div class="access-list">${hosts.map((h) => {
    const target = `${h.user}@${h.host}`;
    return `<div class="acc-row">
      <span class="acc-name">${esc(h.name)}</span>
      <span class="acc-target">${esc(target)}</span>
      <span class="acc-btns">
        ${term ? `<a class="acc-btn" href="${esc(term)}/?arg=${encodeURIComponent(target)}" target="_blank" rel="noopener">terminal</a>` : ""}
        <button class="acc-btn" data-copy="${esc("ssh " + target)}">copy</button>
      </span>
    </div>`;
  }).join("")}</div>`;
  const legend = $("#access-legend");
  if (legend) legend.textContent = term ? `${hosts.length} hosts · web terminal` : `${hosts.length} hosts · copy ssh`;
}

/* ---------- activity rail ---------- */
function renderEvents() {
  const evs = (state.status?.events || []).slice().reverse().slice(0, 14);
  const body = $("#ev-body");
  if (!evs.length) {
    body.innerHTML = `<div class="panel">no state changes yet — the sampler writes here when a service goes down or comes back.</div>`;
    return;
  }
  body.innerHTML = `<div class="ev-list">${evs.map((ev) => {
    const t = new Date(ev.ts * 1000);
    const when = `${pad2(t.getHours())}:${pad2(t.getMinutes())}`;
    const detail = ev.type === "up" && ev.after != null ? `back after ${fmtUptime(ev.after)}` : ev.type === "down" ? "no reply" : "back";
    return `<div class="ev-item ${ev.type === "down" ? "down" : "up"}">
      <span class="ev-when">${when}</span>
      <span class="ev-what"><span class="svc">${esc(ev.name)}</span> <span class="det">· ${esc(detail)}</span></span>
    </div>`;
  }).join("")}</div>`;
}

/* ---------- header / live ---------- */
function renderHeader() {
  const st = state.status;
  if (!st) return;
  const interval = st.sampler?.interval || 20;
  const down = st.services.filter((s) => s.state === "down");
  $("#f-int").textContent = interval;
  $("#live-text").textContent = state.sys ? `${state.sys.host} · ${interval}s` : `${interval}s sample`;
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
  renderDevices();
  renderServices();
  renderDisks();
  renderPeople();
  renderActions();
  renderImage();
  renderSamba();
  renderMetrics();
  renderDocker();
  renderAccess();
  renderStats();
  renderProxmox();
  renderEvents();
  renderHeader();
}

/* ---------- palette ---------- */
function paletteItems(q) {
  const items = [];
  const svcs = state.status?.services || [];
  const match = (s) => !q || [s.name, s.desc, s.host, s.id, s.group].join(" ").toLowerCase().includes(q);
  for (const s of svcs.filter(match).sort((a, b) => (a.group === "apps") - (b.group === "apps"))) {
    items.push({ kind: "service", label: s.name, hint: s.host || s.desc || "", href: s.url || (s.host ? "http://" + s.host : ""), state: s.state });
  }
  const cmds = [
    { kind: "action", label: "refresh now", hint: "r", run: () => load(true) },
    { kind: "action", label: "jump to proxmox", hint: "", run: () => $("#proxmox")?.scrollIntoView({ behavior: "smooth", block: "start" }) },
    { kind: "action", label: "jump to activity", hint: "", run: () => $("#events")?.scrollIntoView({ behavior: "smooth", block: "start" }) },
    { kind: "action", label: "all groups", hint: "1", run: () => setGroup("all") },
    ...(state.status?.groups || []).map((g) => ({ kind: "action", label: `only ${g.label}`, hint: "", run: () => setGroup(g.id) })),
  ].filter((c) => !q || c.label.toLowerCase().includes(q));
  return items.concat(cmds).slice(0, 40);
}

function setGroup(id) { state.group = id; renderChips(); renderServices(); }

function renderPalette() {
  const q = $("#pinput").value.trim().toLowerCase();
  state.pal.items = paletteItems(q);
  state.pal.sel = Math.min(state.pal.sel, Math.max(0, state.pal.items.length - 1));
  const box = $("#presults");
  if (!state.pal.items.length) {
    box.innerHTML = `<div class="pempty">nothing matches “${esc(q)}”</div>`;
    return;
  }
  box.innerHTML = state.pal.items.map((it, i) =>
    `<div class="presult ${i === state.pal.sel ? "sel" : ""} ${it.kind}" data-i="${i}">
      <span class="kind">${it.kind === "service" ? (it.state === "down" ? "down" : "service") : "action"}</span>
      <span class="lab">${esc(it.label)}</span>
      <span class="hint">${esc(it.hint || "")}</span>
    </div>`
  ).join("");
}

function openPalette(mode) {
  state.pal.open = true;
  state.pal.sel = 0;
  $("#palette").classList.add("active");
  $("#palette").setAttribute("aria-hidden", "false");
  const input = $("#pinput");
  input.value = mode === "filter" ? state.filter : "";
  input.focus();
  renderPalette();
}

function closePalette() {
  state.pal.open = false;
  $("#palette").classList.remove("active");
  $("#palette").setAttribute("aria-hidden", "true");
  $("#pinput").value = "";
}

function runPalette(index) {
  const it = state.pal.items[index];
  if (!it) return;
  if (it.kind === "service") {
    if (it.href) window.open(it.href, "_blank", "noopener");
    closePalette();
  } else {
    closePalette();
    it.run();
  }
}

/* ---------- data loop ---------- */
async function load(manual) {
  try {
    const [res, sysRes] = await Promise.all([
      fetch("/api/status", { cache: "no-store" }),
      fetch("/api/system", { cache: "no-store" }),
    ]);
    if (res.status === 401 || sysRes.status === 401) {
      // session gone (expired or the service restarted) — the right answer is the
      // login page, not a dead dashboard saying "api not answering"
      location.href = "/login?expired=1";
      return;
    }
    const [st, sys] = await Promise.all([res.json(), sysRes.json()]);
    state.status = st;
    state.sys = sys;
    state.err = null;
    $("#live").classList.remove("stale");
    renderAll();
  } catch (e) {
    state.err = e.message || "api down";
    $("#live").classList.add("stale");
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
    $("#live").classList.toggle("stale", age > (state.status.sampler?.interval || 20) * 3);
  }
}

/* ---------- interaction ---------- */
$("#access-body").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-copy]");
  if (!b) return;
  const text = b.dataset.copy;
  try {
    await navigator.clipboard.writeText(text);
    b.textContent = "copied";
  } catch {
    b.textContent = text;
  }
  setTimeout(() => (b.textContent = "copy"), 1500);
});

$("#chips").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-group]");
  if (!b) return;
  setGroup(b.dataset.group);
});

$("#dev-cards").addEventListener("click", (e) => {
  const dev = e.target.closest(".dev[data-href]");
  if (!dev) return;
  window.open(dev.dataset.href, "_blank", "noopener");
});
$("#dev-cards").addEventListener("keydown", (e) => {
  const dev = e.target.closest(".dev[data-href]");
  if (dev && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); dev.click(); }
});

$("#svc-cards").addEventListener("click", (e) => {
  const card = e.target.closest(".card[data-href]");
  if (!card) return;
  window.open(card.dataset.href, "_blank", "noopener");
});
$("#svc-cards").addEventListener("keydown", (e) => {
  const card = e.target.closest(".card[data-href]");
  if (card && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); card.click(); }
});

$("#palette").addEventListener("click", (e) => {
  const row = e.target.closest(".presult");
  if (row) { runPalette(Number(row.dataset.i)); return; }
  if (e.target.id === "palette" || e.target.closest(".palette-row")) $("#pinput").focus();
});

$("#pinput").addEventListener("input", () => {
  state.pal.sel = 0;
  renderPalette();
  if (!state.pal.open) openPalette();
});
$("#pinput").addEventListener("keydown", (e) => {
  const n = state.pal.items.length;
  if (e.key === "ArrowDown") { e.preventDefault(); state.pal.sel = (state.pal.sel + 1) % Math.max(1, n); renderPalette(); }
  else if (e.key === "ArrowUp") { e.preventDefault(); state.pal.sel = (state.pal.sel - 1 + n) % Math.max(1, n); renderPalette(); }
  else if (e.key === "Enter") { e.preventDefault(); runPalette(state.pal.sel); }
  else if (e.key === "Escape") { e.preventDefault(); closePalette(); }
});

document.addEventListener("keydown", (e) => {
  const mod = e.ctrlKey || e.metaKey;
  if (mod && e.key.toLowerCase() === "k") { e.preventDefault(); state.pal.open ? closePalette() : openPalette(); return; }
  const inInput = e.target instanceof HTMLInputElement;
  if (inInput) return;
  if (e.key === "/") { e.preventDefault(); openPalette("filter"); return; }
  if (e.key === "r") { load(true); return; }
  if (e.key === "Escape") { closePalette(); return; }
  const chips = [...document.querySelectorAll("#chips button[data-group]")];
  const idx = parseInt(e.key, 10) - 1;
  if (idx >= 0 && idx < chips.length) setGroup(chips[idx].dataset.group);
});

/* PWA: installable shell. Service workers need a secure context, so this only
   registers over HTTPS (the tailnet name) or localhost — plain LAN HTTP skips
   it silently, which is why nothing breaks on plain LAN HTTP. */
if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "localhost")) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("sw.js").catch(() => {});
  });
}

const NS_ADD = $("#ns-add");
if (NS_ADD) NS_ADD.addEventListener("click", () => {
  const name = ($("#ns-name")?.value || "").trim().toLowerCase();
  const dir = ($("#ns-dir")?.value || "").trim().replace(/^\/+|\/+$/g, "");
  const ro = !!$("#ns-ro")?.checked;
  const msg = $("#ns-msg");
  if (!/^[a-z][a-z0-9_-]{1,31}$/.test(name)) {
    if (msg) { msg.textContent = "share: 2-32 chars, a-z 0-9 _ -"; msg.className = "apply-msg bad"; }
    return;
  }
  if (!/^[A-Za-z0-9._-]{1,80}$/.test(dir)) {
    if (msg) { msg.textContent = "folder: letters, digits, . _ - only"; msg.className = "apply-msg bad"; }
    return;
  }
  if (!confirm(`Create share "${name}" at /workspace/${dir} (${ro ? "read only" : "read/write"})?`)) return;
  sambaOp("share-add", "", name, { subdir: dir, ro });
  if ($("#ns-name")) $("#ns-name").value = "";
  if ($("#ns-dir")) $("#ns-dir").value = "";
});

const SMB_BTN = $("#smb-create");
if (SMB_BTN) SMB_BTN.addEventListener("click", () => {
  const name = ($("#smb-user")?.value || "").trim().toLowerCase();
  if (!/^[a-z][a-z0-9_-]{2,31}$/.test(name)) {
    const m = $("#smb-msg"); if (m) { m.textContent = "3-32 chars, a-z 0-9 _ -"; m.className = "apply-msg bad"; }
    return;
  }
  if (!confirm(`Create SMB account "${name}" and a password for it?`)) return;
  sambaOp("create", name);
  if ($("#smb-user")) $("#smb-user").value = "";
});
document.addEventListener("click", (e) => {
  const b = e.target.closest("#smb-body button.chip-x");
  if (!b) return;
  const { op, user, share } = b.dataset;
  if (op !== "passwd" && !confirm(`${op} ${user || share}?`)) return;
  sambaOp(op, user, share);
});
document.addEventListener("change", (e) => {
  const sel = e.target.closest("#smb-body select[data-share]");
  if (!sel || !sel.value) return;
  sambaOp("grant", sel.value, sel.dataset.share);
});

const APPLY_BTN = $("#ppl-apply");
if (APPLY_BTN) APPLY_BTN.addEventListener("click", applyDrift);

load();
setInterval(load, POLL_MS);
setInterval(tick, 1000);
tick();