/* power — private dashboard overlay: one place for host power control.

   Two rows, two back-ends:
     pve-main  → irmc-ctl on the Pi (:8795, IPMI over LAN to the iRMC S3)
     gamesbox  → gamesbox-ctl on the Pi (:8794, magic packet + ssh systemctl)

   pve-main's state comes from the iRMC, so it is truthful when the host is down.
   gamesbox's state is its stats API: unreachable means asleep or off.

   Private on purpose: hardcoded to this lab. Applied to the runtime copy only. */
(function () {
  const PVE = "http://192.168.1.50:8795";
  const GB = "http://192.168.1.50:8794";
  const POLL_MS = 15000;

  const style = document.createElement("style");
  style.textContent = `
    #power .sec-head{padding:11px 14px}
    .pw-row{display:grid;grid-template-columns:96px minmax(0,1fr) auto;gap:12px;align-items:center;
      padding:10px 14px;border-bottom:1px solid #1e1c2c}
    .pw-row:last-child{border-bottom:0}
    .pw-name{font-size:12px;letter-spacing:.06em}
    .pw-state{font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:var(--muted,#a7a9be)}
    .pw-state.on{color:var(--ok,#00e676)}
    .pw-state.off{color:#ff5555}
    .pw-btns{display:flex;gap:8px;flex-wrap:wrap;justify-content:flex-end}
    .pw-btn{font-family:inherit;font-size:11px;letter-spacing:.08em;text-transform:uppercase;
      color:var(--ink,#fffffe);background:#161522;border:1px solid #2e2b44;border-radius:6px;
      padding:6px 11px;cursor:pointer;transition:border-color .15s,color .15s;white-space:nowrap}
    .pw-btn:hover{border-color:#00f0ff;color:#00f0ff}
    .pw-btn:disabled{opacity:.45;cursor:default}
    .pw-danger:hover{border-color:#ff007f;color:#ff007f}
    .pw-msg{grid-column:1 / -1;font-size:11px;color:var(--grey,#8b949e);letter-spacing:.05em;margin-top:2px}
    @media (max-width:760px){
      .pw-row{grid-template-columns:1fr;gap:6px}
      .pw-btns{justify-content:flex-start}
    }`;
  document.head.appendChild(style);

  const section = document.createElement("section");
  section.id = "power";
  section.innerHTML = `
    <div class="sec-head">
      <h2>power</h2>
      <span class="legend" id="pw-legend">one place for host power</span>
    </div>
    <div class="pw-row" data-host="pve">
      <span class="pw-name">pve-main</span>
      <span class="pw-state" id="pw-pve">checking…</span>
      <span class="pw-btns">
        <button class="pw-btn" data-act="on">power on</button>
        <button class="pw-btn" data-act="off">graceful off</button>
        <button class="pw-btn pw-danger" data-act="off-hard">hard off</button>
        <button class="pw-btn pw-danger" data-act="cycle">cycle</button>
      </span>
      <span class="pw-msg" id="pw-pve-msg"></span>
    </div>
    <div class="pw-row" data-host="gb">
      <span class="pw-name">gamesbox</span>
      <span class="pw-state" id="pw-gb">checking…</span>
      <span class="pw-btns">
        <button class="pw-btn" data-act="wake">wake</button>
        <button class="pw-btn" data-act="sleep">sleep</button>
        <button class="pw-btn" data-act="reboot">reboot</button>
        <button class="pw-btn pw-danger" data-act="poweroff">shut down</button>
      </span>
      <span class="pw-msg" id="pw-gb-msg"></span>
    </div>`;

  const anchor = document.querySelector("#proxmox");
  if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(section, anchor);
  else document.querySelector("#services")?.after(section);

  const el = (id) => section.querySelector("#" + id);
  const msg = (id, t) => { const m = el(id); if (m) m.textContent = t; };
  const lock = (on) => section.querySelectorAll(".pw-btn").forEach((b) => (b.disabled = on));

  function setState(node, text, cls) {
    if (!node) return;
    node.textContent = text;
    node.className = "pw-state " + (cls || "");
  }

  async function pollPve() {
    const node = el("pw-pve");
    try {
      const res = await fetch(`${PVE}/status`, { cache: "no-store" });
      const d = await res.json();
      if (!res.ok) throw new Error(d.error || "HTTP " + res.status);
      const on = d.power === "on";
      setState(node, on ? "powered on" : d.power === "off" ? "powered off" : "state unknown", on ? "on" : "off");
    } catch (err) {
      setState(node, "unknown — " + (err.message || "no answer"), "");
    }
  }

  async function pollGb() {
    const node = el("pw-gb");
    try {
      const res = await fetch(`${GB}/status`, { cache: "no-store" });
      if (!res.ok) throw new Error("asleep");
      const d = await res.json();
      const streaming = d.streaming;
      setState(node, streaming ? "streaming · awake" : "awake · idle", "on");
      el("pw-legend").textContent = `iRMC + gamesbox-ctl · ${streaming ? "session active" : "both reachable"}`;
    } catch (err) {
      setState(node, "asleep / off", "off");
    }
  }

  async function poll() {
    await Promise.all([pollPve(), pollGb()]);
    setTimeout(poll, POLL_MS);
  }

  const PVE_LABEL = { on: "power on", off: "graceful shutdown", "off-hard": "HARD power off", cycle: "power cycle" };
  const GB_LABEL = { wake: "wake", sleep: "suspend", reboot: "reboot", poweroff: "shut down" };

  section.addEventListener("click", async (e) => {
    const btn = e.target.closest(".pw-btn");
    if (!btn) return;
    const host = btn.closest(".pw-row").dataset.host;
    const act = btn.dataset.act;
    const base = host === "pve" ? PVE : GB;

    if (host === "pve") {
      const label = PVE_LABEL[act];
      if (act !== "on") {
        if (!confirm(`${label} pve-main? Every VM and container goes down with it.`)) return;
        if (act !== "off" && !confirm(`Really ${label}? This is not a graceful shutdown.`)) return;
      }
      lock(true);
      msg("pw-pve-msg", `${label}…`);
      try {
        const res = await fetch(`${base}/${act === "off-hard" ? "off?hard=1" : act}`, { cache: "no-store" });
        const d = await res.json();
        if (!res.ok) throw new Error(d.error || "HTTP " + res.status);
        msg("pw-pve-msg", `${d.fired} requested — the iRMC takes it from here`);
        setTimeout(pollPve, 4000);
      } catch (err) {
        msg("pw-pve-msg", `${label} failed: ${err.message}`);
      } finally {
        setTimeout(() => lock(false), 3000);
      }
      return;
    }

    const label = GB_LABEL[act];
    if (act !== "wake" && !confirm(`${label} gamesbox?`)) return;
    lock(true);
    msg("pw-gb-msg", `${label}…`);
    try {
      const res = await fetch(`${base}/${act}`, { cache: "no-store" });
      const d = await res.json();
      if (!res.ok) throw new Error(d.error || "HTTP " + res.status);
      msg("pw-gb-msg", act === "wake" ? `magic packet sent (${(d.woke || []).length} targets)` : `${d.verb} scheduled`);
      setTimeout(pollGb, act === "wake" ? 12000 : 4000);
    } catch (err) {
      msg("pw-gb-msg", `${label} failed: ${err.message}`);
    } finally {
      setTimeout(() => lock(false), 2500);
    }
  });

  poll();
})();