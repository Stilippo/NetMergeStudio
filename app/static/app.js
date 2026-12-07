(() => {
  "use strict";

  const ADAPTER_PALETTE = [
    "#7dd3fc",
    "#e5a94c",
    "#b8a1f5",
    "#e88484",
    "#86d993",
    "#94a3b8",
  ];

  const state = {
    snapshot: null,
    chartMode: "both", // "both" | "down" | "up"
    showVirtual: false,
    configSynced: false,
    adaptersSig: "",
    pendingAdapterSave: false,
  };

  // DOM helpers
  const $ = (id) => document.getElementById(id);

  let toastTimer = null;
  function showToast(msg, type = "ok") {
    const el = $("toast");
    el.textContent = msg;
    el.className = `toast toast-${type}`;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 4200);
  }

  async function apiPost(url, payload = {}) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatSpeed(mbps) {
    const n = Number(mbps || 0);
    if (n >= 100) return n.toFixed(1);
    return n.toFixed(2);
  }

  function kindIcon(kind) {
    const attrs = 'width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"';
    switch (kind) {
      case "phone":
        return `<svg ${attrs}><rect x="5" y="2" width="14" height="20" rx="2" ry="2"/><line x1="12" y1="18" x2="12.01" y2="18"/></svg>`;
      case "wifi":
        return `<svg ${attrs}><path d="M5 12.55a11 11 0 0 1 14.08 0"/><path d="M1.42 9a16 16 0 0 1 21.16 0"/><path d="M8.53 16.11a6 6 0 0 1 6.95 0"/><line x1="12" y1="20" x2="12.01" y2="20"/></svg>`;
      case "ethernet":
        return `<svg ${attrs}><rect x="2" y="6" width="20" height="12" rx="2"/><path d="M6 12h.01M10 12h.01M14 12h.01M18 12h.01"/></svg>`;
      case "virtual":
        return `<svg ${attrs}><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>`;
      default:
        return `<svg ${attrs}><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>`;
    }
  }

  function kindLabel(kind) {
    switch (kind) {
      case "phone":
        return "Telefono / Tethering";
      case "wifi":
        return "Wi-Fi";
      case "ethernet":
        return "Ethernet";
      case "virtual":
        return "Virtuale / VPN";
      default:
        return "Rete";
    }
  }

  // ------------------------------------------------------------------
  // Render Topbar & KPIs
  // ------------------------------------------------------------------
  function renderHeaderAndKpis(snap) {
    const { engine, summary, policy } = snap;

    $("versionBadge").textContent = engine.netmerge_version || "net-merge";

    const adminBadge = $("adminBadge");
    if (engine.is_admin) {
      adminBadge.textContent = "Amministratore";
      adminBadge.className = "pill pill-ok";
    } else {
      adminBadge.textContent = "Utente Standard";
      adminBadge.className = "pill pill-muted";
    }

    // Mode buttons
    const curMode = engine.mode || snap.config.mode || "system";
    $("modeSystemBtn").classList.toggle("active", curMode === "system");
    $("modeSocksBtn").classList.toggle("active", curMode === "socks");

    // Master start/stop button
    const masterBtn = $("masterToggleBtn");
    const masterText = $("masterBtnText");
    const statePill = $("engineStatePill");

    if (engine.running) {
      masterBtn.classList.add("running");
      masterText.textContent = "Ferma Aggregazione";
      statePill.textContent =
        engine.mode === "socks"
          ? `SOCKS5 (${engine.socks_listen})`
          : "Attivo (Sistema)";
      statePill.className = "pill pill-ok";
    } else {
      masterBtn.classList.remove("running");
      masterText.textContent = "Avvia Aggregazione";
      statePill.textContent = "Inattivo";
      statePill.className = "pill pill-muted";
    }

    // KPIs
    const down = Number(summary.total_down_mbps || 0);
    const up = Number(summary.total_up_mbps || 0);
    $("kpiDown").textContent = formatSpeed(down);
    $("kpiDownMB").textContent = `${(down / 8).toFixed(2)} MB/s`;
    $("kpiUp").textContent = formatSpeed(up);
    $("kpiUpMB").textContent = `${(up / 8).toFixed(2)} MB/s`;

    $("kpiNets").textContent = `${summary.enabled_usable_adapters}`;
    $("kpiNetsSub").textContent = `su ${summary.usable_adapters} pronte`;
    const phoneTxt =
      summary.phone_adapters === 1
        ? "1 telefono USB/Hotspot collegato"
        : `${summary.phone_adapters} telefoni USB/Hotspot collegati`;
    $("kpiPhones").textContent = phoneTxt;

    // Show tether tip when fewer than 2 networks or no phones yet
    const tip = $("tetherTip");
    if (summary.usable_adapters < 2 || summary.phone_adapters === 0) {
      tip.classList.remove("hidden");
    } else {
      tip.classList.add("hidden");
    }

    // Windows Multi-Network Policy
    const policyCard = $("policyCard");
    const policyBadge = $("policyBadge");
    const policyFixBtn = $("policyFixBtn");
    $("policyDetail").textContent = policy.detail || "";

    if (policy.ok) {
      policyCard.classList.add("policy-ok");
      policyBadge.textContent = "Ottimale";
      policyBadge.className = "pill pill-ok";
      policyFixBtn.classList.add("hidden");
    } else {
      policyCard.classList.remove("policy-ok");
      policyBadge.textContent = "Da Sbloccare";
      policyBadge.className = "pill pill-warn";
      policyFixBtn.classList.remove("hidden");
    }
  }

  // ------------------------------------------------------------------
  // Sync Settings form once (or when not focused)
  // ------------------------------------------------------------------
  function syncSettings(cfg) {
    if (state.configSynced) return;
    $("cfgAutoWeight").checked = Boolean(cfg.auto_weight);
    $("cfgDedupRouter").checked = cfg.dedup_same_router !== false;
    $("cfgForceIpv4").checked = cfg.force_ipv4_anti_bypass !== false;
    $("cfgAutoCapture").checked = cfg.auto_capture_downloaders !== false;
    $("cfgAutoCheckDrivers").checked = cfg.auto_check_usb_drivers !== false;
    $("cfgPhoneCooling").checked = Boolean(cfg.phone_cooling);
    $("cfgPhoneCoolMbps").value = cfg.phone_cool_mbps ?? 20;
    $("cfgMtu").value = String(cfg.mtu || 9000);
    $("cfgIpv6").value = cfg.ipv6 || "auto";
    $("cfgSocksListen").value = cfg.socks_listen || "127.0.0.1:1080";
    state.configSynced = true;
  }

  // ------------------------------------------------------------------
  // Render Adapters (zero-flicker in-place updates; only rebuild DOM on structural change)
  // ------------------------------------------------------------------
  function buildAdapterMeta(a) {
    const metaParts = [];
    if (a.description) metaParts.push(a.description);
    if (a.ipv4) metaParts.push(`IP ${a.ipv4}`);
    if (a.public_ip_masked) metaParts.push(`Uscita ${a.public_ip_masked}`);
    if (a.link_speed) metaParts.push(a.link_speed);
    if (a.nm_total > 0 || a.nm_active > 0) {
      let extra = "";
      if (a.nm_weight !== null && a.nm_weight !== undefined) {
        extra += `, peso ${Number(a.nm_weight).toFixed(2)}`;
      }
      if (Number(a.nm_failed || 0) > 0) {
        extra += `, ${a.nm_failed} errori`;
      }
      metaParts.push(
        `Aggregatore: ${Number(a.nm_mbps || 0).toFixed(1)} Mbps (${a.nm_active} attive / ${a.nm_total} tot${extra})`
      );
    }
    return metaParts.join(" · ") || "Interfaccia di rete";
  }

  function renderAdapters(snap) {
    const container = $("adaptersList");
    const autoWeight = Boolean(snap.config.auto_weight);
    const list = (snap.adapters || []).filter((a) => {
      if (state.showVirtual) return true;
      if (a.dedup_shadowed_by) return false; // Merged into the single router card!
      return a.usable || a.kind === "phone";
    });

    if (!list.length) {
      state.adaptersSig = "";
      container.innerHTML = `<div class="empty-state">Nessuna interfaccia di rete attiva trovata. Collega Wi-Fi, Ethernet o un telefono in tethering USB.</div>`;
      return;
    }

    // Structural signature: only rebuild full HTML when cards/structure actually change
    const sig = JSON.stringify({
      autoWeight,
      items: list.map((a) => [
        a.name,
        a.display_name,
        a.kind,
        a.usable,
        a.enabled,
        a.is_phone,
        a.dedup_shadowed_by || "",
        a.router_key || "",
        (a.router_members || []).map((m) => `${m.name}:${m.active ? 1 : 0}`).join(","),
      ]),
    });

    if (sig === state.adaptersSig) {
      // Fast zero-flicker in-place update! Never disturbs open <select> or focused <input>
      const activeEl = document.activeElement;
      for (const a of list) {
        const esc = CSS.escape(a.name);
        const downEl = container.querySelector(`[data-speed-down="${esc}"]`);
        const upEl = container.querySelector(`[data-speed-up="${esc}"]`);
        const metaEl = container.querySelector(`[data-meta="${esc}"]`);
        const badgeEl = container.querySelector(`[data-limit-badge="${esc}"]`);
        const bypassEl = container.querySelector(`[data-bypass-badge="${esc}"]`);
        const samePubEl = container.querySelector(`[data-samepub-badge="${esc}"]`);
        if (downEl) downEl.textContent = `${formatSpeed(a.down_mbps)} Mbps`;
        if (upEl) upEl.textContent = `${formatSpeed(a.up_mbps)} Mbps`;
        if (metaEl) metaEl.textContent = buildAdapterMeta(a);

        const curLimit = Number(a.limit_mbps || 0);
        const liveLimit = Number(a.nm_limit || 0);
        const shownLimit = curLimit > 0 ? curLimit : liveLimit;
        if (badgeEl) {
          if (shownLimit > 0 && !a.dedup_shadowed_by) {
            badgeEl.textContent = `Max ${shownLimit} Mbps`;
            badgeEl.classList.remove("hidden");
          } else {
            badgeEl.classList.add("hidden");
          }
        }
        if (bypassEl) {
          const directMbps = Number(a.direct_bypass_mbps || 0);
          if (snap.engine?.running && !a.dedup_shadowed_by && directMbps >= 3.0) {
            bypassEl.textContent = `Diretto: ${directMbps.toFixed(1)} Mbps (fuori limite)`;
            bypassEl.classList.remove("hidden");
          } else {
            bypassEl.classList.add("hidden");
          }
        }
        if (samePubEl) {
          const peers = a.same_public_ip_with || [];
          if (peers.length && !a.dedup_shadowed_by) {
            samePubEl.textContent = a.is_phone
              ? `Stesso Wi-Fi di ${peers[0]} — spegni Wi-Fi sul telefono`
              : `Stessa linea Internet di ${peers[0]}`;
            samePubEl.classList.remove("hidden");
          } else {
            samePubEl.classList.add("hidden");
          }
        }

        if (!state.pendingAdapterSave) {
          const sel = container.querySelector(`.js-adapter-limit[data-name="${esc}"]`);
          const cust = container.querySelector(`.js-adapter-limit-custom[data-name="${esc}"]`);
          if (sel && activeEl !== sel && activeEl !== cust) {
            const presetVals = ["0", "1", "2", "5", "10", "15", "20", "30", "50", "100", "200"];
            const strVal = String(curLimit);
            sel.value = presetVals.includes(strVal) ? strVal : "custom";
          }
          if (cust && activeEl !== cust) {
            cust.value = curLimit > 0 ? String(curLimit) : "";
          }
        }
      }
      return;
    }

    // If user is mid-edit or mid-save, defer structural rebuild
    const activeEl = document.activeElement;
    if (
      state.pendingAdapterSave ||
      (activeEl && container.contains(activeEl) && (activeEl.tagName === "INPUT" || activeEl.tagName === "SELECT"))
    ) {
      return;
    }

    state.adaptersSig = sig;
    const html = list
      .map((a) => {
        const isShadowed = Boolean(a.dedup_shadowed_by);
        const usableBadge = isShadowed
          ? `<span class="pill pill-muted" title="Stesso router di ${escapeHtml(a.dedup_shadowed_by)}: esclusa automaticamente perché ${escapeHtml(a.dedup_shadowed_by)} è più stabile">Stesso router di ${escapeHtml(a.dedup_shadowed_by)} (esclusa)</span>`
          : a.usable
          ? `<span class="pill pill-ok">Pronta</span>`
          : `<span class="pill pill-muted">${escapeHtml(a.reason)}</span>`;

        const kindPill =
          a.kind === "phone"
            ? `<span class="pill pill-phone">Telefono</span>`
            : `<span class="pill pill-info">${escapeHtml(kindLabel(a.kind))}</span>`;

        const curLimit = Number(a.limit_mbps || 0);
        const limitPill = `<span class="pill pill-warn ${curLimit > 0 && !isShadowed ? "" : "hidden"}" data-limit-badge="${escapeHtml(a.name)}" title="Limite attivo sul traffico aggregato (download + upload)">Max ${curLimit} Mbps</span>`;
        const directMbps = Number(a.direct_bypass_mbps || 0);
        const showBypass = Boolean(snap.engine?.running && !isShadowed && directMbps >= 3.0);
        const bypassPill = `<span class="pill pill-warn ${showBypass ? "" : "hidden"}" data-bypass-badge="${escapeHtml(a.name)}" title="Traffico diretto che non sta passando attraverso net-merge (quindi ignora il limitatore). Usa Cattura qui sopra o metti in pausa e riprendi il download.">Diretto: ${directMbps.toFixed(1)} Mbps (fuori limite)</span>`;

        const pubPeers = a.same_public_ip_with || [];
        const samePubText = pubPeers.length
          ? a.is_phone
            ? `Stesso Wi-Fi di ${pubPeers[0]} — spegni Wi-Fi sul telefono`
            : `Stessa linea Internet di ${pubPeers[0]}`
          : "";
        const samePubPill = `<span class="pill pill-danger ${pubPeers.length && !isShadowed ? "" : "hidden"}" data-samepub-badge="${escapeHtml(a.name)}" title="Questa rete esce su Internet con lo stesso IP pubblico di ${escapeHtml(pubPeers.join(", "))}, quindi non aggiunge banda reale!">${escapeHtml(samePubText)}</span>`;

        const sameRouterPill =
          !isShadowed && a.router_members && a.router_members.length > 1
            ? `<span class="pill pill-info" title="Ethernet e Wi-Fi sono sullo stesso router: unite in una sola rete">Rete Unica (${a.router_members.length} vie)</span>`
            : "";

        const routerSelectorHtml =
          !isShadowed && a.router_members && a.router_members.length > 1 && a.router_key
            ? `
              <div class="router-selector-bar">
                <span class="router-selector-label">Stesso router rilevato — scegli quale interfaccia usare:</span>
                <div class="router-selector-btns">
                  ${a.router_members
                    .map(
                      (m) => `
                        <button type="button" class="router-opt-btn js-router-select ${m.active ? "active" : ""}" data-router-key="${escapeHtml(a.router_key)}" data-adapter="${escapeHtml(m.name)}">
                          ${kindIcon(m.kind)} ${escapeHtml(m.name)}${m.recommended ? " (Consigliata)" : ""}${m.link_speed ? ` (${escapeHtml(m.link_speed)})` : ""}
                        </button>
                      `
                    )
                    .join("")}
                </div>
              </div>
            `
            : "";

        const limitOptions = [0, 1, 2, 5, 10, 15, 20, 30, 50, 100, 200];
        const isPreset = limitOptions.includes(curLimit);

        return `
          <div class="adapter-card ${a.usable && !isShadowed ? "usable" : ""} ${!a.enabled || isShadowed ? "disabled-card" : ""}" data-adapter="${escapeHtml(a.name)}">
            <div class="adapter-top">
              <div class="adapter-id">
                <div class="adapter-icon kind-${escapeHtml(a.kind)}">${kindIcon(a.kind)}</div>
                <div>
                  <div class="adapter-title-row">
                    <span class="adapter-name">${escapeHtml(a.display_name)}</span>
                    ${a.alias ? `<span class="pill pill-muted">${escapeHtml(a.name)}</span>` : ""}
                    ${kindPill}
                    ${usableBadge}
                    ${sameRouterPill}
                    ${limitPill}
                    ${bypassPill}
                    ${samePubPill}
                  </div>
                  <div class="adapter-meta" data-meta="${escapeHtml(a.name)}">${escapeHtml(buildAdapterMeta(a))}</div>
                </div>
              </div>

              <div class="adapter-speeds">
                <div class="spd-pill">
                  <span class="spd-val spd-down" data-speed-down="${escapeHtml(a.name)}">${formatSpeed(a.down_mbps)} Mbps</span>
                  <span class="spd-lbl">↓ Download</span>
                </div>
                <div class="spd-pill">
                  <span class="spd-val spd-up" data-speed-up="${escapeHtml(a.name)}">${formatSpeed(a.up_mbps)} Mbps</span>
                  <span class="spd-lbl">↑ Upload</span>
                </div>
                ${
                  a.usable && !isShadowed
                    ? `<label class="switch" title="Includi questa rete nell'aggregazione">
                        <input type="checkbox" class="js-adapter-enable" data-name="${escapeHtml(a.name)}" ${a.enabled ? "checked" : ""} />
                        <span class="slider"></span>
                      </label>`
                    : ""
                }
              </div>
            </div>

            ${routerSelectorHtml}

            ${
              a.usable && !isShadowed
                ? `
              <div class="adapter-controls">
                <div class="ctrl-group">
                  <label>Nome personalizzato (Alias)</label>
                  <input type="text" class="js-adapter-alias" data-name="${escapeHtml(a.name)}" value="${escapeHtml(a.alias)}" placeholder="${escapeHtml(a.name)}" />
                </div>

                <div class="ctrl-group">
                  <label>Limite banda (Mbps · 0 = ∞)</label>
                  <div class="limit-input-row">
                    <select class="js-adapter-limit" data-name="${escapeHtml(a.name)}">
                      <option value="0" ${curLimit === 0 ? "selected" : ""}>Illimitata</option>
                      ${limitOptions
                        .filter((v) => v > 0)
                        .map((v) => `<option value="${v}" ${curLimit === v ? "selected" : ""}>${v} Mbps</option>`)
                        .join("")}
                      <option value="custom" ${!isPreset ? "selected" : ""}>Custom...</option>
                    </select>
                    <input type="number" class="limit-custom-input js-adapter-limit-custom" data-name="${escapeHtml(a.name)}" min="0" max="2000" step="1" placeholder="Mbps" value="${curLimit > 0 ? curLimit : ""}" title="Inserisci un limite personalizzato in Mbps (0 = illimitata)" />
                    <button type="button" class="btn btn-sm btn-secondary limit-apply-btn js-adapter-limit-apply" data-name="${escapeHtml(a.name)}" title="Applica limite personalizzato" aria-label="Applica limite personalizzato"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg></button>
                  </div>
                </div>

                <div class="ctrl-group">
                  <label>Peso ${autoWeight ? "(Auto)" : "(Manuale)"}</label>
                  <input type="number" class="js-adapter-weight" data-name="${escapeHtml(a.name)}" min="1" max="20" value="${a.weight || 1}" ${autoWeight ? "disabled title='Disattiva Auto-Weight per modificare il peso manuale'" : ""} />
                </div>

                <div class="ctrl-group">
                  <label>Tipo Telefono</label>
                  <button class="btn btn-sm ${a.is_phone ? "btn-accent" : "btn-ghost"} js-adapter-phone" data-name="${escapeHtml(a.name)}" data-phone="${a.is_phone ? "1" : "0"}" title="Tratta questa rete come hotspot telefono (risparmio radio e Cool-Down)">
                    ${a.is_phone ? "Sì" : "No"}
                  </button>
                </div>
              </div>
            `
                : ""
            }
          </div>
        `;
      })
      .join("");

    container.innerHTML = html;
  }

  // ------------------------------------------------------------------
  // Live Canvas Chart
  // ------------------------------------------------------------------
  function renderChart(snap) {
    const canvas = $("trafficChart");
    const rect = canvas.parentElement.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const width = Math.max(260, Math.floor(rect.width - 16));
    const height = Math.max(160, Math.floor(rect.height - 16));

    if (canvas.width !== width * dpr || canvas.height !== height * dpr) {
      canvas.width = width * dpr;
      canvas.height = height * dpr;
    }

    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);

    const history = snap.history || [];
    const padL = 48;
    const padR = 12;
    const padT = 12;
    const padB = 22;
    const plotW = width - padL - padR;
    const plotH = height - padT - padB;

    // Determine active unique adapter names present in history
    const adapterNames = (snap.adapters || [])
      .filter((a) => a.usable && !a.dedup_shadowed_by)
      .map((a) => a.name);

    // Compute Y scale
    let maxVal = 5;
    for (const pt of history) {
      if (state.chartMode !== "up") maxVal = Math.max(maxVal, pt.total_down_mbps || 0);
      if (state.chartMode !== "down") maxVal = Math.max(maxVal, pt.total_up_mbps || 0);
    }
    maxVal = Math.ceil((maxVal * 1.18) / 5) * 5;

    // Grid lines (horizontal-only hairlines, mono tick labels)
    ctx.strokeStyle = "rgba(237, 238, 240, 0.06)";
    ctx.lineWidth = 1;
    ctx.fillStyle = "#6e737f";
    ctx.font = '11px "IBM Plex Mono", Consolas, monospace';
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";

    const steps = 4;
    for (let i = 0; i <= steps; i++) {
      const y = Math.round(padT + (plotH / steps) * i) + 0.5;
      const val = maxVal - (maxVal / steps) * i;
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(padL + plotW, y);
      ctx.stroke();
      ctx.fillText(`${val.toFixed(0)} M`, padL - 8, y);
    }

    if (history.length < 2) return;

    const maxPoints = 90;
    const xForIndex = (idx) => {
      const offset = maxPoints - history.length;
      return padL + ((idx + offset) / (maxPoints - 1)) * plotW;
    };
    const yForVal = (v) => padT + plotH - Math.min(1, Math.max(0, v / maxVal)) * plotH;

    function drawSeries(values, color, fillTopColor = "", lineWidth = 2, dashed = false) {
      ctx.save();
      ctx.lineJoin = "round";
      ctx.lineCap = "round";
      if (dashed) ctx.setLineDash([4, 4]);
      ctx.beginPath();
      values.forEach((v, idx) => {
        const x = xForIndex(idx);
        const y = yForVal(v);
        if (idx === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.strokeStyle = color;
      ctx.lineWidth = lineWidth;
      ctx.stroke();

      if (fillTopColor) {
        const grad = ctx.createLinearGradient(0, padT, 0, padT + plotH);
        grad.addColorStop(0, fillTopColor);
        grad.addColorStop(1, "rgba(0, 0, 0, 0)");
        ctx.lineTo(xForIndex(values.length - 1), padT + plotH);
        ctx.lineTo(xForIndex(0), padT + plotH);
        ctx.closePath();
        ctx.fillStyle = grad;
        ctx.fill();
      }
      ctx.restore();
    }

    const legendItems = [];

    if (state.chartMode !== "up") {
      drawSeries(
        history.map((p) => p.total_down_mbps || 0),
        "#2dd4bf",
        "rgba(45, 212, 191, 0.18)",
        2.2
      );
      legendItems.push({ label: "Totale Download", color: "#2dd4bf" });
    }

    if (state.chartMode !== "down") {
      drawSeries(
        history.map((p) => p.total_up_mbps || 0),
        "#4cc38a",
        "rgba(76, 195, 138, 0.12)",
        2.0
      );
      legendItems.push({ label: "Totale Upload", color: "#4cc38a" });
    }

    // Per-adapter breakdown lines
    adapterNames.forEach((name, idx) => {
      const color = ADAPTER_PALETTE[idx % ADAPTER_PALETTE.length];
      const adapterObj = (snap.adapters || []).find((a) => a.name === name);
      const label = adapterObj ? adapterObj.display_name : name;
      const vals = history.map((p) => {
        const s = (p.per_adapter || {})[name];
        if (!s) return 0;
        if (state.chartMode === "down") return s.down || 0;
        if (state.chartMode === "up") return s.up || 0;
        return (s.down || 0) + (s.up || 0);
      });
      drawSeries(vals, color, 0, 1.5, true);
      legendItems.push({ label, color });
    });

    $("chartLegend").innerHTML = legendItems
      .map(
        (it) =>
          `<span class="legend-item"><span class="legend-swatch" style="background:${it.color}"></span>${escapeHtml(it.label)}</span>`
      )
      .join("");
  }

  // ------------------------------------------------------------------
  // Render Speedtest & Logs
  // ------------------------------------------------------------------
  function renderSpeedtest(st) {
    if (!st) return;
    const running = Boolean(st.running);
    $("stStartBtn").classList.toggle("hidden", running);
    $("stCancelBtn").classList.toggle("hidden", !running);
    $("stProgressBar").style.width = `${st.progress || 0}%`;

    const phaseMap = {
      idle: "Pronto per il test",
      ping: "Misurazione latenza (Ping)...",
      download: `Test Download in corso (${st.streams} flussi paralleli)...`,
      upload: `Test Upload in corso (${st.streams} flussi paralleli)...`,
      done: "Test completato!",
      error: st.error || "Test interrotto",
    };
    $("stPhaseLabel").textContent = phaseMap[st.phase] || st.phase;
    $("stPing").textContent = st.ping_ms !== null && st.ping_ms !== undefined ? st.ping_ms : "—";
    $("stDown").textContent = Number(st.download_mbps || 0).toFixed(1);
    $("stDownPeak").textContent = `Picco ${Number(st.download_peak_mbps || 0).toFixed(1)} Mbps`;
    $("stUp").textContent = Number(st.upload_mbps || 0).toFixed(1);
    $("stUpPeak").textContent = `Picco ${Number(st.upload_peak_mbps || 0).toFixed(1)} Mbps`;
  }

  function renderLogs(logs) {
    const el = $("engineLogs");
    const txt = logs && logs.length ? logs.join("\n") : "Nessun log ancora. Avvia l'aggregazione per vedere l'attività di net-merge.";
    if (el.textContent !== txt) {
      const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
      el.textContent = txt;
      if (atBottom) el.scrollTop = el.scrollHeight;
    }
  }

  function renderUpdate(upd) {
    if (!upd) return;
    if (upd.current_version) {
      $("appVersionBadge").textContent = `v${upd.current_version}`;
    }

    const checkBtn = $("checkUpdateBtn");
    checkBtn.disabled = Boolean(upd.checking || upd.installing);
    checkBtn.textContent = upd.checking ? "Controllo..." : "Aggiornamenti";

    const banner = $("updateBanner");
    if (!upd.update_available) {
      banner.classList.add("hidden");
      return;
    }

    banner.classList.remove("hidden");
    $("updateTitleText").textContent = `Disponibile v${upd.latest_version} (attuale v${upd.current_version})`;
    $("updateNotesText").textContent = upd.release_notes || "Nuova versione pronta su GitHub Releases.";
    $("openReleaseLink").href = upd.release_url || upd.releases_url || "#";

    const installBtn = $("installUpdateBtn");
    const progWrap = $("updateProgressWrap");

    if (upd.installing) {
      installBtn.disabled = true;
      installBtn.textContent = `Download ${upd.install_progress || 0}%`;
      progWrap.classList.remove("hidden");
      $("updateProgressBar").style.width = `${upd.install_progress || 0}%`;
      $("updatePhaseText").textContent = upd.install_phase || "Aggiornamento in corso...";
    } else {
      installBtn.disabled = false;
      installBtn.textContent = upd.can_self_update ? "Aggiorna Ora (Automatico)" : "Scarica Release .exe";
      progWrap.classList.add("hidden");
    }
  }

  function renderBypassBanner(snap) {
    const banner = $("bypassBanner");
    const listEl = $("bypassAppsList");
    const apps = snap.bypassing_apps || [];
    const hasHighBypass = (snap.adapters || []).some(
      (a) => !a.dedup_shadowed_by && Number(a.direct_bypass_mbps || 0) >= 3.0
    );
    const hasAnyLimit = (snap.adapters || []).some(
      (a) => !a.dedup_shadowed_by && Number(a.limit_mbps || 0) > 0
    );
    const hasDownloader = apps.some((a) => Boolean(a.is_downloader));
    const totalConns = apps.reduce((sum, a) => sum + Number(a.connections || 0), 0);

    if (!snap.engine?.running || !apps.length || (!hasHighBypass && !hasAnyLimit && !hasDownloader && totalConns < 3)) {
      banner.classList.add("hidden");
      return;
    }

    banner.classList.remove("hidden");
    listEl.innerHTML = apps
      .map(
        (app) => `
          <span class="bypass-chip">
            <span><strong>${escapeHtml(app.process_name)}</strong> · ${app.connections} conn (${escapeHtml((app.adapters || []).join(", "))})</span>
            <button type="button" class="js-capture-app" data-proc="${escapeHtml(app.process_name)}">Cattura</button>
          </span>
        `
      )
      .join("");
  }

  function renderSameWifiBanner(snap) {
    const banner = $("sameWifiBanner");
    const alerts = snap.shared_public_ip_alerts || [];
    if (!alerts.length) {
      banner.classList.add("hidden");
      return;
    }

    const first = alerts[0];
    banner.classList.remove("hidden");
    if (first.is_phone_on_home_wifi) {
      $("sameWifiTitle").textContent = "Telefono collegato alla stessa rete Wi-Fi del computer";
      $("sameWifiDetail").innerHTML =
        `Il telefono <strong>${escapeHtml(first.phones.join(", "))}</strong> sta uscendo su Internet con lo stesso IP pubblico di <strong>${escapeHtml(first.others.join(", "))}</strong> (${escapeHtml(first.public_ip_masked)}). ` +
        `Così non aggiunge velocità reale: <strong>disattiva il Wi-Fi sul telefono</strong> per passare ai dati mobili 4G/5G.`;
    } else {
      $("sameWifiTitle").textContent = "Due reti attive condividono la stessa linea Internet";
      $("sameWifiDetail").innerHTML =
        `Le interfacce <strong>${escapeHtml(first.adapters.join(" + "))}</strong> escono con lo stesso IP pubblico (${escapeHtml(first.public_ip_masked)}), quindi condividono lo stesso router/linea e non sommano la velocità.`;
    }
  }

  function renderDrivers(snap) {
    const drv = snap.drivers;
    if (!drv) return;
    const cfg = snap.config || {};

    // Recheck button state
    const recheckBtn = $("recheckDriversBtn");
    const recheckLabel = recheckBtn.querySelector("span") || recheckBtn;
    recheckBtn.disabled = Boolean(drv.checking || drv.installing);
    recheckLabel.textContent = drv.checking ? "Controllo..." : "Ricontrolla";

    // Apple row
    const apple = drv.apple || {};
    const appleBadge = $("drvAppleBadge");
    if (!drv.checked) {
      appleBadge.textContent = "Verifica...";
      appleBadge.className = "pill pill-muted";
    } else if (apple.installed) {
      appleBadge.textContent = "Installato";
      appleBadge.className = "pill pill-ok";
    } else {
      appleBadge.textContent = "Mancante";
      appleBadge.className = "pill pill-warn";
    }
    $("drvAppleDetail").textContent = apple.detail || "";

    const appleActions = $("drvAppleActions");
    if (drv.checked && !apple.installed) {
      appleActions.classList.remove("hidden");
    } else {
      appleActions.classList.add("hidden");
    }
    $("drvInstallItunesBtn").disabled = Boolean(drv.installing);
    $("drvInstallDevicesBtn").disabled = Boolean(drv.installing);

    // Android row
    const android = drv.android || {};
    const androidBadge = $("drvAndroidBadge");
    if (!drv.checked) {
      androidBadge.textContent = "Verifica...";
      androidBadge.className = "pill pill-muted";
    } else if (android.installed) {
      androidBadge.textContent = "Pronto";
      androidBadge.className = "pill pill-ok";
    } else {
      androidBadge.textContent = "Da verificare";
      androidBadge.className = "pill pill-warn";
    }
    $("drvAndroidDetail").textContent = android.detail || "";

    // USB error devices box
    const errBox = $("drvErrDevicesBox");
    const errDevs = drv.error_devices || [];
    if (errDevs.length) {
      errBox.classList.remove("hidden");
      errBox.innerHTML =
        `<strong>Dispositivi USB con driver mancante o errore:</strong> ` +
        errDevs.map((d) => escapeHtml(d.name)).join(", ");
    } else {
      errBox.classList.add("hidden");
    }

    // Live install progress/log box
    const instBox = $("drvInstallStatusBox");
    if (drv.installing || drv.install_phase || drv.last_error) {
      instBox.classList.remove("hidden");
      $("drvInstallPhase").textContent = drv.last_error || drv.install_phase || "Installazione in corso...";
      $("drvInstallLog").textContent = (drv.install_log || []).join("\n");
    } else {
      instBox.classList.add("hidden");
    }

    // Optional startup prompt banner (only if user allows auto-check and hasn't dismissed it)
    const promptBanner = $("driverPromptBanner");
    const shouldPrompt =
      drv.checked &&
      cfg.auto_check_usb_drivers !== false &&
      !cfg.dismiss_driver_prompt &&
      !drv.installing &&
      (!apple.installed || errDevs.length > 0);

    if (shouldPrompt) {
      promptBanner.classList.remove("hidden");
      if (!apple.installed) {
        $("driverPromptTitle").textContent = "Driver USB iPhone non rilevati su questo PC";
        $("driverPromptDesc").innerHTML =
          "Windows include già i driver Android (RNDIS), ma per usare un <strong>iPhone via cavo USB</strong> servono i driver ufficiali Apple. Vuoi installarli adesso?";
      } else {
        $("driverPromptTitle").textContent = "Dispositivo USB con driver mancante rilevato";
        $("driverPromptDesc").innerHTML =
          `Rilevato hardware USB con errore (${escapeHtml(errDevs[0].name)}). Puoi avviare la ricerca driver o installare i driver Apple.`;
      }
      $("promptInstallItunesBtn").disabled = Boolean(drv.installing);
    } else {
      promptBanner.classList.add("hidden");
    }
  }

  function applySnapshot(snap) {
    state.snapshot = snap;
    renderHeaderAndKpis(snap);
    syncSettings(snap.config || {});
    renderChart(snap);
    renderSameWifiBanner(snap);
    renderBypassBanner(snap);
    renderAdapters(snap);
    renderSpeedtest(snap.speedtest);
    renderDrivers(snap);
    renderUpdate(snap.update);
    renderLogs(snap.logs);
  }

  // ------------------------------------------------------------------
  // Event Bindings
  // ------------------------------------------------------------------
  function bindEvents() {
    // Mode switcher
    document.querySelectorAll(".mode-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const mode = btn.dataset.mode;
        await apiPost("/api/config", { mode });
        state.configSynced = false;
        showToast(
          mode === "system"
            ? "Modalità selezionata: Sistema (Tutte le App via Wintun)"
            : "Modalità selezionata: Proxy SOCKS5 (senza permessi Admin)"
        );
        if (state.snapshot?.engine?.running) {
          const res = await apiPost("/api/engine/start", { mode });
          showToast(res.message, res.ok ? "ok" : "err");
        }
      });
    });

    // Master Start / Stop
    $("masterToggleBtn").addEventListener("click", async () => {
      const running = Boolean(state.snapshot?.engine?.running);
      const btn = $("masterToggleBtn");
      btn.disabled = true;
      try {
        if (running) {
          const res = await apiPost("/api/engine/stop");
          showToast(res.message, res.ok ? "ok" : "err");
        } else {
          const mode = state.snapshot?.config?.mode || "system";
          const res = await apiPost("/api/engine/start", { mode });
          showToast(res.message, res.ok ? "ok" : "err");
        }
      } finally {
        btn.disabled = false;
      }
    });

    // Check for updates manually
    $("checkUpdateBtn").addEventListener("click", async () => {
      const btn = $("checkUpdateBtn");
      btn.disabled = true;
      btn.textContent = "Controllo...";
      await apiPost("/api/update/check");
      setTimeout(async () => {
        try {
          const upd = await (await fetch("/api/update")).json();
          renderUpdate(upd);
          if (upd.update_available) {
            showToast(`Nuova versione disponibile: v${upd.latest_version}!`, "ok");
          } else if (upd.error) {
            showToast(upd.error, "err");
          } else {
            showToast(`NetMerge Studio v${upd.current_version} è già aggiornato.`, "ok");
          }
        } catch (_) {}
      }, 1400);
    });

    // Install update (1-click auto-update in standalone .exe, or open download URL in source mode)
    $("installUpdateBtn").addEventListener("click", async () => {
      const upd = state.snapshot?.update;
      if (upd && !upd.can_self_update) {
        const targetUrl = upd.download_url || upd.release_url || upd.releases_url;
        if (targetUrl) window.open(targetUrl, "_blank", "noopener");
        showToast("Apertura download della nuova versione da GitHub...", "ok");
        return;
      }
      const res = await apiPost("/api/update/install");
      showToast(res.message, res.ok ? "ok" : "err");
    });

    // Cleanup routes
    $("cleanupBtn").addEventListener("click", async () => {
      const res = await apiPost("/api/engine/cleanup");
      showToast(res.message, res.ok ? "ok" : "err");
    });

    // Windows Policy Fix
    $("policyFixBtn").addEventListener("click", async () => {
      const btn = $("policyFixBtn");
      btn.disabled = true;
      btn.textContent = "Applicazione...";
      try {
        const res = await apiPost("/api/policy/fix");
        showToast(res.message, res.ok ? "ok" : "err");
      } finally {
        btn.disabled = false;
        btn.textContent = "Sblocca Ora";
      }
    });

    // Chart mode chips
    document.querySelectorAll("[data-chart-mode]").forEach((chip) => {
      chip.addEventListener("click", () => {
        state.chartMode = chip.dataset.chartMode;
        document.querySelectorAll("[data-chart-mode]").forEach((c) => c.classList.remove("active"));
        chip.classList.add("active");
        if (state.snapshot) renderChart(state.snapshot);
      });
    });

    // Virtual adapters toggle
    $("showVirtualToggle").addEventListener("change", (e) => {
      state.showVirtual = Boolean(e.target.checked);
      if (state.snapshot) renderAdapters(state.snapshot);
    });

    // Manual re-check of per-adapter public IPs (same-WiFi phone detection)
    $("recheckPubIpBtn").addEventListener("click", async () => {
      const btn = $("recheckPubIpBtn");
      const label = btn.querySelector("span") || btn;
      btn.disabled = true;
      label.textContent = "Controllo...";
      try {
        const res = await apiPost("/api/public-ip/check", {});
        showToast(res.message, "ok");
        setTimeout(() => {
          fetch("/api/snapshot").then((r) => r.json()).then(applySnapshot).catch(() => {});
          btn.disabled = false;
          label.textContent = "Ricontrolla Ora";
        }, 2500);
      } catch (_) {
        btn.disabled = false;
        label.textContent = "Ricontrolla Ora";
      }
    });

    // Capture bypassing direct TCP connections into net-merge
    $("captureAllBtn").addEventListener("click", async () => {
      const res = await apiPost("/api/capture", {});
      showToast(res.message, res.ok ? "ok" : "err");
      fetch("/api/snapshot").then((r) => r.json()).then(applySnapshot).catch(() => {});
    });

    $("bypassAppsList").addEventListener("click", async (e) => {
      const btn = e.target.closest(".js-capture-app");
      if (!btn) return;
      const proc = btn.dataset.proc;
      const res = await apiPost("/api/capture", { process_name: proc });
      showToast(res.message, res.ok ? "ok" : "err");
      fetch("/api/snapshot").then((r) => r.json()).then(applySnapshot).catch(() => {});
    });

    // Delegated adapter events
    const adaptersList = $("adaptersList");

    adaptersList.addEventListener("change", async (e) => {
      const target = e.target;
      const name = target.dataset.name;
      if (!name) return;

      if (target.classList.contains("js-adapter-limit") && target.value === "custom") {
        const cust = adaptersList.querySelector(`.js-adapter-limit-custom[data-name="${CSS.escape(name)}"]`);
        if (cust) {
          cust.focus();
          cust.select();
        }
        return;
      }

      state.pendingAdapterSave = true;
      try {
        if (target.classList.contains("js-adapter-enable")) {
          await apiPost("/api/adapter", { name, enabled: target.checked });
          showToast(`${name}: ${target.checked ? "inclusa" : "esclusa"} dall'aggregazione.`);
        } else if (target.classList.contains("js-adapter-limit")) {
          const val = Math.max(0, Number(target.value || 0));
          const cust = adaptersList.querySelector(`.js-adapter-limit-custom[data-name="${CSS.escape(name)}"]`);
          if (cust) cust.value = val > 0 ? String(val) : "";
          await apiPost("/api/adapter", { name, limit_mbps: val });
          target.blur();
          showToast(val > 0 ? `Limite ${name} impostato a ${val} Mbps.` : `Limite ${name} rimosso (Illimitata).`);
        } else if (target.classList.contains("js-adapter-limit-custom")) {
          const val = Math.max(0, Number(target.value || 0));
          await apiPost("/api/adapter", { name, limit_mbps: val });
          target.blur();
          showToast(val > 0 ? `Limite personalizzato ${name}: ${val} Mbps.` : `Limite ${name} rimosso (Illimitata).`);
        } else if (target.classList.contains("js-adapter-weight")) {
          const val = Math.max(1, Number(target.value || 1));
          await apiPost("/api/adapter", { name, weight: val });
          showToast(`Peso manuale di ${name} impostato a ${val}.`);
        } else if (target.classList.contains("js-adapter-alias")) {
          await apiPost("/api/adapter", { name, alias: target.value.trim() });
          showToast(`Alias aggiornato per ${name}.`);
        }
      } finally {
        state.pendingAdapterSave = false;
      }
      fetch("/api/snapshot").then((r) => r.json()).then(applySnapshot).catch(() => {});
    });

    adaptersList.addEventListener("click", async (e) => {
      const applyLimBtn = e.target.closest(".js-adapter-limit-apply");
      if (applyLimBtn) {
        const name = applyLimBtn.dataset.name;
        const cust = adaptersList.querySelector(`.js-adapter-limit-custom[data-name="${CSS.escape(name)}"]`);
        const val = Math.max(0, Number(cust ? cust.value : 0) || 0);
        state.pendingAdapterSave = true;
        try {
          const res = await apiPost("/api/adapter", { name, limit_mbps: val });
          if (res.adapter && res.adapter.limit_error) {
            showToast(`Errore limite ${name}: ${res.adapter.limit_error}`, "err");
          } else {
            showToast(val > 0 ? `Limite ${name} impostato a ${val} Mbps.` : `Limite ${name} rimosso (Illimitata).`);
          }
        } finally {
          state.pendingAdapterSave = false;
        }
        fetch("/api/snapshot").then((r) => r.json()).then(applySnapshot).catch(() => {});
        return;
      }

      const routerBtn = e.target.closest(".js-router-select");
      if (routerBtn) {
        const routerKey = routerBtn.dataset.routerKey;
        const adapter = routerBtn.dataset.adapter;
        const res = await apiPost("/api/router/select", { router_key: routerKey, adapter });
        showToast(res.message, res.ok ? "ok" : "err");
        fetch("/api/snapshot").then((r) => r.json()).then(applySnapshot).catch(() => {});
        return;
      }

      const btn = e.target.closest(".js-adapter-phone");
      if (!btn) return;
      const name = btn.dataset.name;
      const next = btn.dataset.phone !== "1";
      await apiPost("/api/adapter", { name, is_phone: next });
      showToast(
        next
          ? `${name} contrassegnata come Telefono / Hotspot.`
          : `${name} rimossa dai dispositivi Telefono.`
      );
      fetch("/api/snapshot").then((r) => r.json()).then(applySnapshot).catch(() => {});
    });

    // USB Tethering Drivers actions (100% opt-in)
    async function triggerDriverInstall(target) {
      const res = await apiPost("/api/drivers/install", { target });
      showToast(res.message, res.ok ? "ok" : "err");
      fetch("/api/snapshot").then((r) => r.json()).then(applySnapshot).catch(() => {});
    }

    $("recheckDriversBtn").addEventListener("click", async () => {
      const res = await apiPost("/api/drivers/check", {});
      showToast(res.message, "ok");
    });

    $("drvInstallItunesBtn").addEventListener("click", () => triggerDriverInstall("apple_itunes"));
    $("drvInstallDevicesBtn").addEventListener("click", () => triggerDriverInstall("apple_store_open"));
    $("drvScanUsbBtn").addEventListener("click", () => triggerDriverInstall("android_scan"));
    $("drvWinUpdateBtn").addEventListener("click", () => triggerDriverInstall("windows_optional_updates"));

    $("promptInstallItunesBtn").addEventListener("click", () => triggerDriverInstall("apple_itunes"));
    $("promptOpenStoreBtn").addEventListener("click", () => triggerDriverInstall("apple_store_open"));
    $("promptDismissDriversBtn").addEventListener("click", async () => {
      await apiPost("/api/config", { dismiss_driver_prompt: true });
      $("driverPromptBanner").classList.add("hidden");
      showToast("Avviso driver nascosto. Puoi sempre installarli dal pannello 'Driver Tethering USB'.", "ok");
    });

    // Save & Apply engine settings
    $("saveRestartBtn").addEventListener("click", async () => {
      const payload = {
        auto_weight: $("cfgAutoWeight").checked,
        dedup_same_router: $("cfgDedupRouter").checked,
        force_ipv4_anti_bypass: $("cfgForceIpv4").checked,
        auto_capture_downloaders: $("cfgAutoCapture").checked,
        auto_check_usb_drivers: $("cfgAutoCheckDrivers").checked,
        phone_cooling: $("cfgPhoneCooling").checked,
        phone_cool_mbps: Number($("cfgPhoneCoolMbps").value || 20),
        mtu: Number($("cfgMtu").value || 9000),
        ipv6: $("cfgIpv6").value,
        socks_listen: $("cfgSocksListen").value.trim() || "127.0.0.1:1080",
      };
      await apiPost("/api/config", payload);
      state.configSynced = false;
      if (state.snapshot?.engine?.running) {
        const res = await apiPost("/api/engine/start", { mode: state.snapshot.engine.mode });
        showToast("Impostazioni salvate e motore riavviato!", res.ok ? "ok" : "err");
      } else {
        showToast("Impostazioni salvate correttamente.");
      }
    });

    // Speedtest
    $("stStartBtn").addEventListener("click", async () => {
      const streams = Number($("stStreams").value || 12);
      const duration = Number($("stDuration").value || 8);
      const res = await apiPost("/api/speedtest/start", { streams, duration });
      showToast(res.message, res.ok ? "ok" : "err");
    });

    $("stCancelBtn").addEventListener("click", async () => {
      const res = await apiPost("/api/speedtest/cancel");
      showToast(res.message, "ok");
    });

    window.addEventListener("resize", () => {
      if (state.snapshot) renderChart(state.snapshot);
    });
  }

  // ------------------------------------------------------------------
  // Live SSE stream with fallback polling
  // ------------------------------------------------------------------
  function connectStream() {
    let es = null;
    try {
      es = new EventSource("/api/stream");
      es.onmessage = (ev) => {
        try {
          applySnapshot(JSON.parse(ev.data));
        } catch (_) {}
      };
      es.onerror = () => {
        es.close();
        setTimeout(connectStream, 2500);
      };
    } catch (_) {
      setInterval(async () => {
        try {
          const res = await fetch("/api/snapshot");
          applySnapshot(await res.json());
        } catch (_) {}
      }, 1200);
    }
  }

  bindEvents();
  fetch("/api/snapshot")
    .then((r) => r.json())
    .then(applySnapshot)
    .catch(() => {});
  connectStream();
})();
