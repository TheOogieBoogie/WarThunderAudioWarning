/* War Thunder Bitching Betty Cockpit Dashboard Client */

const KMH_TO_MPH = 0.6213711922;
const MPH_TO_KMH = 1.609344;
const SPEED_THRESHOLD_KEYS = new Set([
  "wing_rip_ias_kmh",
  "stall_ias_kmh",
  "gear_max_ias_kmh",
  "airborne_min_ias_kmh",
]);

const THRESHOLD_LABELS = [
  ["wing_rip_ias_kmh", "Wing-Rip IAS"],
  ["wing_rip_mach", "Wing-Rip Mach"],
  ["high_aoa_deg", "High AoA (deg)"],
  ["stall_aoa_deg", "Stall AoA (deg)"],
  ["stall_ias_kmh", "Stall IAS"],
  ["gear_max_ias_kmh", "Gear Max IAS"],
  ["oil_overheat_c", "Oil Overheat (°C)"],
  ["water_overheat_c", "Coolant Overheat (°C)"],
  ["low_fuel_pct", "Low Fuel (%)"],
  ["max_g", "Over-G Limit (G)"],
  ["airborne_min_ias_kmh", "Airborne Min IAS"],
];

let latestState = null;
let profileFormDirty = false;
let simSliderTimer = null;

function isMph() {
  return latestState?.settings?.speed_unit === "mph";
}

function speedUnitLabel() {
  return isMph() ? "mph" : "km/h";
}

function toDisplaySpeed(kmh) {
  const n = Number(kmh || 0);
  return isMph() ? n * KMH_TO_MPH : n;
}

function fromDisplaySpeed(val) {
  const n = Number(val || 0);
  return isMph() ? n * MPH_TO_KMH : n;
}

async function apiJson(url, options = {}) {
  const resp = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await resp.json();
  if (!resp.ok) {
    throw new Error(data.error || `HTTP ${resp.status}`);
  }
  return data;
}

function fmtTime(ts) {
  const d = new Date(ts * 1000);
  return d.toTimeString().slice(0, 8);
}

function initTabs() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-content").forEach((c) => c.classList.remove("active"));
      btn.classList.add("active");
      document.getElementById(btn.dataset.tab).classList.add("active");
    });
  });
}

function renderAnnunciators(state) {
  const grid = document.getElementById("annunciatorGrid");
  const order = state.alert_order || [];
  let maxSeverity = "ok";

  if (grid.children.length !== order.length) {
    grid.innerHTML = "";
    order.forEach((alertId) => {
      const a = state.alerts[alertId];
      const tile = document.createElement("div");
      tile.className = "ann-tile";
      tile.id = `ann-${alertId}`;
      tile.innerHTML = `
        <div class="ann-top">
          <span class="ann-title">${a.short_label}</span>
          <span class="ann-src" id="ann-src-${alertId}">GEN</span>
        </div>
        <div class="ann-val" id="ann-val-${alertId}">--</div>
        <div class="ann-footer">
          <span class="ann-sev">${a.severity}</span>
          <button class="btn-test" data-alert="${alertId}">TEST</button>
        </div>
      `;
      tile.querySelector(".btn-test").addEventListener("click", async () => {
        try {
          await apiJson("/api/test-alert", {
            method: "POST",
            body: JSON.stringify({ alert_id: alertId }),
          });
        } catch (err) {
          console.error("Test alert failed:", err);
        }
      });
      grid.appendChild(tile);
    });
  }

  order.forEach((alertId) => {
    const a = state.alerts[alertId];
    const tile = document.getElementById(`ann-${alertId}`);
    const valEl = document.getElementById(`ann-val-${alertId}`);
    const srcEl = document.getElementById(`ann-src-${alertId}`);
    if (!tile) return;

    tile.classList.remove("active-critical", "active-warning", "active-caution");
    if (a.active) {
      tile.classList.add(`active-${a.severity}`);
      if (a.severity === "critical") maxSeverity = "critical";
      else if (maxSeverity !== "critical") maxSeverity = "warning";
    }
    valEl.textContent = a.active && a.value_text ? a.value_text : "NOMINAL";
    const isCustom = a.audio_source === "custom";
    srcEl.textContent = isCustom ? "CUSTOM" : a.audio_source === "generated" ? "GEN" : "TONE";
    srcEl.classList.toggle("custom", isCustom);
  });

  const master = document.getElementById("masterLight");
  master.className = "brand-dot";
  if (maxSeverity === "critical") master.classList.add("critical");
  else if (maxSeverity === "warning") master.classList.add("warning");
}

function renderHud(state) {
  const t = state.telemetry;
  const p = state.profile;
  const th = p.thresholds || {};

  // Badges
  const connBadge = document.getElementById("connBadge");
  if (state.simulator && state.simulator.enabled) {
    connBadge.textContent = "SIMULATOR ACTIVE";
    connBadge.className = "badge badge-cyan";
  } else if (t.connected && t.valid) {
    connBadge.textContent = t.army && t.army !== "air" ? `WT LIVE (${t.army.toUpperCase()} - STANDBY)` : "WAR THUNDER LIVE";
    connBadge.className = t.army && t.army !== "air" ? "badge badge-warn" : "badge badge-ok";
  } else if (t.connected) {
    connBadge.textContent = "WT CONNECTED (HANGAR / MENU)";
    connBadge.className = "badge badge-warn";
  } else {
    connBadge.textContent = "WAITING FOR WAR THUNDER :8111";
    connBadge.className = "badge badge-warn";
  }

  let acText = "AIRCRAFT: --";
  if (t.aircraft_type) {
    acText = `AIRCRAFT: ${t.aircraft_type}`;
  } else if (t.connected && t.valid && !t.indicators_valid) {
    acText = "AIRCRAFT: UNREPORTED (/indicators off)";
  }
  document.getElementById("aircraftBadge").textContent = acText;

  const modeTag = p.manual ? " (LOCKED)" : p.has_override ? " (CUSTOM)" : " (AUTO)";
  document.getElementById("profileBadge").textContent =
    `PROFILE: ${p.base_preset.toUpperCase()}${modeTag}`;
  document.getElementById("telemetrySourceTag").textContent =
    t.source === "simulator" ? "SOURCE: FLIGHT SIMULATOR" : `SOURCE: ${state.settings.wt_url}/state`;

  document.getElementById("hudIas").textContent = Math.round(toDisplaySpeed(t.ias_kmh || 0));
  document.getElementById("hudIasUnit").textContent = speedUnitLabel();
  document.getElementById("hudTas").textContent = Math.round(toDisplaySpeed(t.tas_kmh || 0));
  document.getElementById("hudMach").textContent = (t.mach || 0).toFixed(2);
  document.getElementById("hudAoa").textContent = (t.aoa_deg || 0).toFixed(1);
  document.getElementById("hudG").textContent = (t.g_load ?? 1.0).toFixed(1);
  document.getElementById("hudGLimit").textContent = (th.max_g ?? 8.5).toFixed(1);
  document.getElementById("hudAlt").textContent = Math.round(t.altitude_m || 0);
  document.getElementById("hudVy").textContent = (t.vertical_speed_ms || 0).toFixed(1);

  // AoA Indexer
  const highAoa = th.high_aoa_deg ?? 14;
  const stallAoa = th.stall_aoa_deg ?? 18;
  document.getElementById("aoaHighMark").textContent = `HI ${highAoa}°`;
  document.getElementById("aoaStallMark").textContent = `STALL ${stallAoa}°`;
  const aoaPct = Math.min(100, Math.max(0, (Math.abs(t.aoa_deg || 0) / (stallAoa * 1.25)) * 100));
  const aoaFill = document.getElementById("aoaBarFill");
  aoaFill.style.width = `${aoaPct}%`;
  aoaFill.style.background =
    Math.abs(t.aoa_deg || 0) >= stallAoa
      ? "var(--red)"
      : Math.abs(t.aoa_deg || 0) >= highAoa
      ? "var(--amber)"
      : "var(--hud-green)";

  // Gear
  const gearEl = document.getElementById("hudGear");
  if (t.gear_pct === null || t.gear_pct === undefined) {
    gearEl.textContent = "N/A";
    gearEl.style.color = "var(--muted)";
  } else {
    gearEl.textContent = t.gear_pct <= 5 ? "UP" : `${Math.round(t.gear_pct)}%`;
    gearEl.style.color = t.gear_pct > 10 && t.ias_kmh >= (th.gear_max_ias_kmh ?? 260) ? "var(--amber)" : "var(--hud-green)";
  }
  document.getElementById("hudGearLimit").textContent = Math.round(toDisplaySpeed(th.gear_max_ias_kmh ?? 260));
  document.getElementById("hudGearUnit").textContent = speedUnitLabel();

  // Temps
  const oilEl = document.getElementById("hudOil");
  oilEl.textContent = t.max_oil_temp_c != null ? `${Math.round(t.max_oil_temp_c)}°C` : "--";
  oilEl.style.color =
    t.max_oil_temp_c != null && t.max_oil_temp_c >= (th.oil_overheat_c ?? 105) ? "var(--amber)" : "var(--hud-green)";
  document.getElementById("hudOilLimit").textContent = Math.round(th.oil_overheat_c ?? 105);

  const waterEl = document.getElementById("hudWater");
  waterEl.textContent = t.max_water_temp_c != null ? `${Math.round(t.max_water_temp_c)}°C` : "N/A";
  waterEl.style.color =
    t.max_water_temp_c == null
      ? "var(--muted)"
      : t.max_water_temp_c >= (th.water_overheat_c ?? 112)
      ? "var(--amber)"
      : "var(--hud-green)";
  document.getElementById("hudWaterLimit").textContent = Math.round(th.water_overheat_c ?? 112);

  // Fuel
  const fuelPctEl = document.getElementById("hudFuelPct");
  const fuelFill = document.getElementById("fuelBarFill");
  if (t.fuel_pct != null) {
    fuelPctEl.textContent = `${t.fuel_pct.toFixed(1)}%`;
    fuelFill.style.width = `${t.fuel_pct}%`;
    fuelFill.style.background = t.fuel_pct <= (th.low_fuel_pct ?? 15) ? "var(--red)" : "var(--hud-green)";
    document.getElementById("hudFuelKg").textContent = `${Math.round(t.fuel_kg || 0)} / ${Math.round(t.fuel_max_kg || 0)}`;
  } else {
    fuelPctEl.textContent = "--";
    fuelFill.style.width = "0%";
    document.getElementById("hudFuelKg").textContent = "--";
  }
}

function renderEventLog(events) {
  const container = document.getElementById("eventLog");
  container.innerHTML = "";
  (events || []).forEach((ev) => {
    const div = document.createElement("div");
    div.className = `log-item ${ev.kind || "info"}`;
    const src = ev.audio_source ? ` [${ev.audio_source.toUpperCase()}]` : "";
    div.innerHTML = `<span class="log-time">${fmtTime(ev.timestamp)}</span>${ev.message}${src}`;
    container.appendChild(div);
  });
}

function renderTopControls(state) {
  const s = state.settings;
  const volSlider = document.getElementById("volumeSlider");
  if (document.activeElement !== volSlider) {
    const pct = Math.round((s.volume ?? 0.85) * 100);
    volSlider.value = pct;
    document.getElementById("volumeValue").textContent = `${pct}%`;
  }
  const muteBtn = document.getElementById("muteBtn");
  muteBtn.textContent = s.muted ? "MUTED" : "AUDIO ON";
  muteBtn.classList.toggle("muted", Boolean(s.muted));

  const unitBtn = document.getElementById("unitToggleBtn");
  const mph = s.speed_unit === "mph";
  unitBtn.textContent = mph ? "UNITS: MPH" : "UNITS: KM/H";
  unitBtn.classList.toggle("mph", mph);

  const packSel = document.getElementById("voicePackSelect");
  const packs = state.voice_packs || ["default"];
  const packLabels = state.voice_pack_labels || {};
  const packSig = packs.map((p) => `${p}:${packLabels[p] || p}`).join("|");
  if (packSel.dataset.sig !== packSig) {
    packSel.innerHTML = "";
    packs.forEach((p) => {
      const opt = document.createElement("option");
      opt.value = p;
      opt.textContent = packLabels[p] ? `${packLabels[p]} (${p})` : p;
      packSel.appendChild(opt);
    });
    packSel.dataset.sig = packSig;
  }
  packSel.value = s.active_voice_pack || "default";

  const profSel = document.getElementById("manualProfileSelect");
  const avail = state.available_profiles || [{ value: "", label: "Auto-Detect" }];
  if (profSel && document.activeElement !== profSel) {
    const sig = avail.map((x) => `${x.value}|${x.label}`).join(";;");
    if (profSel.dataset.sig !== sig) {
      profSel.innerHTML = "";
      avail.forEach((item) => {
        const opt = document.createElement("option");
        opt.value = item.value;
        opt.textContent = item.label;
        profSel.appendChild(opt);
      });
      profSel.dataset.sig = sig;
    }
    profSel.value = s.manual_profile || "";
  }
}

function renderSimulatorPanel(state) {
  const sim = state.simulator;
  if (!sim) return;
  const toggle = document.getElementById("simEnableToggle");
  toggle.checked = Boolean(sim.enabled);
  document.getElementById("simToggleText").textContent = sim.enabled ? "SIMULATOR ON" : "SIMULATOR OFF";

  const scenarioBox = document.getElementById("scenarioButtons");
  if (scenarioBox.children.length === 0 && sim.scenarios) {
    Object.entries(sim.scenarios).forEach(([key, label]) => {
      const btn = document.createElement("button");
      btn.className = "scenario-btn";
      btn.dataset.scenario = key;
      btn.textContent = label;
      btn.addEventListener("click", async () => {
        await apiJson("/api/simulator", {
          method: "POST",
          body: JSON.stringify({ enabled: true, scenario: key }),
        });
      });
      scenarioBox.appendChild(btn);
    });
  }
  scenarioBox.querySelectorAll(".scenario-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.scenario === sim.active_scenario);
  });

  // Sync sliders only when user isn't actively dragging them
  const f = sim.fields || {};
  const simIasEl = document.getElementById("simIas");
  simIasEl.max = isMph() ? "1025" : "1650";
  document.getElementById("simIasUnit").textContent = speedUnitLabel();

  const map = [
    ["simIas", "simIasVal", Math.round(toDisplaySpeed(f.ias_kmh ?? 0))],
    ["simMach", "simMachVal", (f.mach ?? 0).toFixed(2)],
    ["simAoa", "simAoaVal", (f.aoa_deg ?? 0).toFixed(1)],
    ["simG", "simGVal", (f.g_load ?? 1).toFixed(1)],
    ["simGear", "simGearVal", Math.round(f.gear_pct ?? 0)],
    ["simOil", "simOilVal", Math.round(f.oil_temp_c ?? 75)],
    ["simWater", "simWaterVal", f.water_temp_c != null ? Math.round(f.water_temp_c) : 80],
    ["simFuel", "simFuelVal", Math.round(f.fuel_pct ?? 65)],
  ];
  map.forEach(([id, valId, val]) => {
    const el = document.getElementById(id);
    if (document.activeElement !== el) {
      el.value = val;
      document.getElementById(valId).textContent = val;
    }
  });
  const acSel = document.getElementById("simAircraft");
  if (document.activeElement !== acSel && f.aircraft_type) {
    acSel.value = f.aircraft_type;
  }
}

function populateProfileForm(profile) {
  if (!profile) return;
  document.getElementById("profileAircraftInput").value =
    profile.aircraft_type === "default" ? "" : profile.aircraft_type;
  document.getElementById("profileBasePreset").value = profile.base_preset || "prop";

  const thGrid = document.getElementById("thresholdFields");
  thGrid.innerHTML = "";
  THRESHOLD_LABELS.forEach(([key, label]) => {
    const wrap = document.createElement("div");
    wrap.className = "control-group";
    const rawVal = profile.thresholds?.[key] ?? 0;
    const isSpeed = SPEED_THRESHOLD_KEYS.has(key);
    const displayLabel = isSpeed ? `${label} (${speedUnitLabel()})` : label;
    const displayVal = isSpeed ? Math.round(toDisplaySpeed(rawVal) * 10) / 10 : rawVal;
    wrap.innerHTML = `
      <label for="th-${key}">${displayLabel}</label>
      <input type="number" step="any" id="th-${key}" data-th="${key}" value="${displayVal}" />
    `;
    wrap.querySelector("input").addEventListener("input", () => {
      profileFormDirty = true;
    });
    thGrid.appendChild(wrap);
  });

  const rows = document.getElementById("alertConfigRows");
  rows.innerHTML = "";
  Object.entries(profile.alerts || {}).forEach(([alertId, cfg]) => {
    const row = document.createElement("div");
    row.className = "alert-cfg-row";
    row.innerHTML = `
      <strong>${alertId.toUpperCase()}</strong>
      <label><input type="checkbox" data-al-en="${alertId}" ${cfg.enabled ? "checked" : ""}/> ON</label>
      <input type="number" step="0.05" min="0" title="Sustain (sec)" data-al-sus="${alertId}" value="${cfg.sustain_sec}" />
      <input type="number" step="0.5" min="0.5" title="Cooldown (sec)" data-al-cd="${alertId}" value="${cfg.cooldown_sec}" />
      <input type="text" title="Callout Phrase" data-al-ph="${alertId}" value="${cfg.phrase || ""}" />
    `;
    row.querySelectorAll("input").forEach((inp) =>
      inp.addEventListener("input", () => {
        profileFormDirty = true;
      })
    );
    rows.appendChild(row);
  });
  profileFormDirty = false;
}

function collectProfileForm() {
  const thresholds = {};
  document.querySelectorAll("[data-th]").forEach((inp) => {
    const key = inp.dataset.th;
    const num = parseFloat(inp.value);
    thresholds[key] = SPEED_THRESHOLD_KEYS.has(key)
      ? Math.round(fromDisplaySpeed(num) * 10) / 10
      : num;
  });
  const alerts = {};
  document.querySelectorAll("[data-al-en]").forEach((chk) => {
    const id = chk.dataset.alEn;
    alerts[id] = {
      enabled: chk.checked,
      sustain_sec: parseFloat(document.querySelector(`[data-al-sus="${id}"]`).value),
      cooldown_sec: parseFloat(document.querySelector(`[data-al-cd="${id}"]`).value),
      phrase: document.querySelector(`[data-al-ph="${id}"]`).value,
    };
  });
  return {
    aircraft_type: document.getElementById("profileAircraftInput").value.trim(),
    base_preset: document.getElementById("profileBasePreset").value,
    thresholds,
    alerts,
  };
}

function populateVoiceSettings(state) {
  const s = state.settings;
  const engSel = document.getElementById("ttsEngineSelect");
  if (engSel) engSel.value = s.tts_engine || "neural";

  const neuralSel = document.getElementById("neuralVoiceSelect");
  const neuralVoices = state.neural_voices || [];
  if (neuralSel && neuralVoices.length > 0 && neuralSel.options.length === 0) {
    neuralVoices.forEach((v) => {
      const opt = document.createElement("option");
      opt.value = v.id;
      opt.textContent = v.label;
      neuralSel.appendChild(opt);
    });
  }
  if (neuralSel && s.neural_voice) {
    neuralSel.value = s.neural_voice;
  }

  const sel = document.getElementById("sapiVoiceSelect");
  const voices = state.sapi_voices || [];
  if (voices.length > 0 && sel.options.length === 0) {
    voices.forEach((v) => {
      const opt = document.createElement("option");
      opt.value = v.name;
      opt.textContent = `${v.name} (${v.gender}, ${v.culture})`;
      sel.appendChild(opt);
    });
  } else if (sel.options.length === 0) {
    const opt = document.createElement("option");
    opt.value = s.sapi_voice || "Microsoft Zira Desktop";
    opt.textContent = s.sapi_voice || "Microsoft Zira Desktop";
    sel.appendChild(opt);
  }
  sel.value = s.sapi_voice || sel.options[0]?.value || "";
  document.getElementById("speechRateSlider").value = s.speech_rate ?? 1;
  document.getElementById("speechRateVal").textContent = (s.speech_rate >= 0 ? "+" : "") + (s.speech_rate ?? 1);
  document.getElementById("radioFilterToggle").checked = Boolean(s.radio_filter);
  document.getElementById("includeChimesToggle").checked = Boolean(s.include_chimes);
  document.getElementById("wtUrlInput").value = s.wt_url || "http://127.0.0.1:8111";
  document.getElementById("pollHzInput").value = s.poll_hz || 10;
  const autoUpd = document.getElementById("autoUpdateToggle");
  if (autoUpd) autoUpd.checked = s.auto_check_updates !== false;
}

function renderUpdateUi(state) {
  const u = state.update;
  if (!u) return;

  const verBadge = document.getElementById("versionBadge");
  if (verBadge) verBadge.textContent = `v${u.current_version || "1.0.0"}`;

  const curEl = document.getElementById("updateCurrentVer");
  const latEl = document.getElementById("updateLatestVer");
  const stEl = document.getElementById("updateStatusText");
  if (curEl) curEl.textContent = `v${u.current_version || "1.0.0"}`;
  if (latEl) latEl.textContent = u.latest_version ? `v${u.latest_version}` : "--";
  if (stEl) stEl.textContent = u.status_message || "";

  const banner = document.getElementById("updateBanner");
  const installBtn = document.getElementById("installUpdateBtn");
  const hasUpdate = Boolean(u.update_available);
  if (banner) {
    banner.classList.toggle("hidden", !hasUpdate);
    if (hasUpdate) {
      document.getElementById("updateBannerTitle").textContent =
        `UPDATE AVAILABLE: v${u.latest_version} (current v${u.current_version})`;
      const firstLine = (u.release_notes || "").split("\n")[0].slice(0, 120);
      document.getElementById("updateBannerNotes").textContent = firstLine;
      document.getElementById("updateReleaseLink").href = u.release_url || "#";
    }
  }
  if (installBtn) {
    installBtn.classList.toggle("hidden", !hasUpdate);
    installBtn.disabled = Boolean(u.updating);
  }
  const bannerBtn = document.getElementById("bannerInstallUpdateBtn");
  if (bannerBtn) {
    bannerBtn.disabled = Boolean(u.updating);
    bannerBtn.textContent = u.updating ? "INSTALLING UPDATE..." : "INSTALL UPDATE & RESTART";
  }
}

function applyState(state) {
  const prevAircraft = latestState?.profile?.aircraft_type;
  const prevUnit = latestState?.settings?.speed_unit;
  latestState = state;
  renderAnnunciators(state);
  renderHud(state);
  renderTopControls(state);
  renderSimulatorPanel(state);
  renderEventLog(state.recent_events);
  renderUpdateUi(state);
  if (
    !profileFormDirty &&
    (!prevAircraft || prevAircraft !== state.profile?.aircraft_type || prevUnit !== state.settings?.speed_unit)
  ) {
    populateProfileForm(state.profile);
  }
}

function wireEvents() {
  // Volume & Mute & Pack
  const volSlider = document.getElementById("volumeSlider");
  volSlider.addEventListener("input", () => {
    document.getElementById("volumeValue").textContent = `${volSlider.value}%`;
  });
  volSlider.addEventListener("change", async () => {
    await apiJson("/api/settings", {
      method: "POST",
      body: JSON.stringify({ volume: parseInt(volSlider.value, 10) / 100 }),
    });
  });

  document.getElementById("muteBtn").addEventListener("click", async () => {
    const muted = !(latestState?.settings?.muted);
    await apiJson("/api/settings", { method: "POST", body: JSON.stringify({ muted }) });
  });

  document.getElementById("unitToggleBtn").addEventListener("click", async () => {
    const nextUnit = isMph() ? "kmh" : "mph";
    profileFormDirty = false;
    await apiJson("/api/settings", { method: "POST", body: JSON.stringify({ speed_unit: nextUnit }) });
  });

  document.getElementById("voicePackSelect").addEventListener("change", async (e) => {
    await apiJson("/api/settings", {
      method: "POST",
      body: JSON.stringify({ active_voice_pack: e.target.value }),
    });
  });

  document.getElementById("manualProfileSelect").addEventListener("change", async (e) => {
    profileFormDirty = false;
    await apiJson("/api/settings", {
      method: "POST",
      body: JSON.stringify({ manual_profile: e.target.value }),
    });
  });

  // Simulator controls
  document.getElementById("simEnableToggle").addEventListener("change", async (e) => {
    await apiJson("/api/simulator", {
      method: "POST",
      body: JSON.stringify({ enabled: e.target.checked }),
    });
  });

  function pushSimFields() {
    clearTimeout(simSliderTimer);
    simSliderTimer = setTimeout(async () => {
      const fields = {
        aircraft_type: document.getElementById("simAircraft").value,
        ias_kmh: fromDisplaySpeed(parseFloat(document.getElementById("simIas").value)),
        mach: parseFloat(document.getElementById("simMach").value),
        aoa_deg: parseFloat(document.getElementById("simAoa").value),
        g_load: parseFloat(document.getElementById("simG").value),
        gear_pct: parseFloat(document.getElementById("simGear").value),
        oil_temp_c: parseFloat(document.getElementById("simOil").value),
        water_temp_c: parseFloat(document.getElementById("simWater").value),
        fuel_pct: parseFloat(document.getElementById("simFuel").value),
      };
      await apiJson("/api/simulator", {
        method: "POST",
        body: JSON.stringify({ enabled: true, fields }),
      });
    }, 60);
  }

  [
    ["simIas", "simIasVal"],
    ["simMach", "simMachVal"],
    ["simAoa", "simAoaVal"],
    ["simG", "simGVal"],
    ["simGear", "simGearVal"],
    ["simOil", "simOilVal"],
    ["simWater", "simWaterVal"],
    ["simFuel", "simFuelVal"],
  ].forEach(([id, valId]) => {
    document.getElementById(id).addEventListener("input", (e) => {
      document.getElementById(valId).textContent = e.target.value;
      pushSimFields();
    });
  });
  document.getElementById("simAircraft").addEventListener("change", pushSimFields);

  // Profile editor actions
  document.getElementById("loadActiveProfileBtn").addEventListener("click", () => {
    if (latestState?.profile) populateProfileForm(latestState.profile);
  });

  document.getElementById("saveOverrideBtn").addEventListener("click", async () => {
    const msg = document.getElementById("profileSaveMsg");
    try {
      const payload = collectProfileForm();
      if (!payload.aircraft_type) {
        msg.textContent = "Enter an Aircraft ID (e.g. bf-109f-4) to save a per-aircraft override.";
        return;
      }
      await apiJson("/api/profiles/override", { method: "POST", body: JSON.stringify(payload) });
      profileFormDirty = false;
      msg.textContent = `Saved custom override for ${payload.aircraft_type}.`;
    } catch (err) {
      msg.textContent = `Error: ${err.message}`;
    }
  });

  document.getElementById("savePresetBtn").addEventListener("click", async () => {
    const msg = document.getElementById("profileSaveMsg");
    try {
      const payload = collectProfileForm();
      await apiJson("/api/profiles/preset", {
        method: "POST",
        body: JSON.stringify({
          preset_name: payload.base_preset,
          thresholds: payload.thresholds,
          alerts: payload.alerts,
        }),
      });
      profileFormDirty = false;
      msg.textContent = `Updated base preset '${payload.base_preset}'.`;
    } catch (err) {
      msg.textContent = `Error: ${err.message}`;
    }
  });

  document.getElementById("deleteOverrideBtn").addEventListener("click", async () => {
    const msg = document.getElementById("profileSaveMsg");
    const ac = document.getElementById("profileAircraftInput").value.trim();
    if (!ac) return;
    await apiJson(`/api/profiles/override?aircraft=${encodeURIComponent(ac)}`, { method: "DELETE" });
    profileFormDirty = false;
    msg.textContent = `Reverted ${ac} to auto-detected preset.`;
  });

  // Voice & Settings actions
  const rateSlider = document.getElementById("speechRateSlider");
  rateSlider.addEventListener("input", () => {
    const v = parseInt(rateSlider.value, 10);
    document.getElementById("speechRateVal").textContent = (v >= 0 ? "+" : "") + v;
  });

  async function saveVoiceSettings() {
    await apiJson("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        tts_engine: document.getElementById("ttsEngineSelect").value,
        neural_voice: document.getElementById("neuralVoiceSelect").value,
        sapi_voice: document.getElementById("sapiVoiceSelect").value,
        speech_rate: parseInt(document.getElementById("speechRateSlider").value, 10),
        radio_filter: document.getElementById("radioFilterToggle").checked,
        include_chimes: document.getElementById("includeChimesToggle").checked,
        wt_url: document.getElementById("wtUrlInput").value.trim(),
        poll_hz: parseFloat(document.getElementById("pollHzInput").value),
      }),
    });
  }

  document.getElementById("saveSettingsBtn").addEventListener("click", async () => {
    const msg = document.getElementById("voiceActionMsg");
    try {
      await saveVoiceSettings();
      msg.textContent = "Settings saved.";
    } catch (err) {
      msg.textContent = `Error: ${err.message}`;
    }
  });

  document.getElementById("regenVoicesBtn").addEventListener("click", async () => {
    const msg = document.getElementById("voiceActionMsg");
    msg.textContent = "Generating radio-filtered voice pack...";
    try {
      await saveVoiceSettings();
      const phrases = {};
      document.querySelectorAll("[data-al-ph]").forEach((inp) => {
        if (inp.value.trim()) phrases[inp.dataset.alPh] = inp.value.trim();
      });
      const res = await apiJson("/api/voices/regenerate", {
        method: "POST",
        body: JSON.stringify({ phrases }),
      });
      msg.textContent = `Generated ${res.generated_alerts.length} WAVs using ${res.voice_name} (engine: ${res.tts_engine_used || "neural"}).`;
    } catch (err) {
      msg.textContent = `Error: ${err.message}`;
    }
  });

  // Update Checker & Self-Updater controls
  document.getElementById("autoUpdateToggle")?.addEventListener("change", async (e) => {
    await apiJson("/api/settings", {
      method: "POST",
      body: JSON.stringify({ auto_check_updates: e.target.checked }),
    });
  });

  document.getElementById("checkUpdateBtn")?.addEventListener("click", async () => {
    const stEl = document.getElementById("updateStatusText");
    if (stEl) stEl.textContent = "Checking GitHub Releases...";
    try {
      const res = await apiJson("/api/update/check", { method: "POST", body: JSON.stringify({}) });
      if (latestState) {
        latestState.update = res.update;
        renderUpdateUi(latestState);
      }
    } catch (err) {
      if (stEl) stEl.textContent = `Check failed: ${err.message}`;
    }
  });

  async function triggerInstallUpdate() {
    const stEl = document.getElementById("updateStatusText");
    if (stEl) stEl.textContent = "Downloading and installing update...";
    try {
      const res = await apiJson("/api/update/apply", { method: "POST", body: JSON.stringify({}) });
      if (res.ok && stEl) {
        stEl.textContent = `Update v${res.version} installed! Restarting WT Betty...`;
      }
    } catch (err) {
      if (stEl) stEl.textContent = `Update failed: ${err.message}`;
    }
  }

  document.getElementById("installUpdateBtn")?.addEventListener("click", triggerInstallUpdate);
  document.getElementById("bannerInstallUpdateBtn")?.addEventListener("click", triggerInstallUpdate);
}

async function bootstrap() {
  initTabs();
  wireEvents();

  try {
    const initial = await apiJson("/api/status");
    populateVoiceSettings(initial);
    populateProfileForm(initial.profile);
    applyState(initial);
  } catch (err) {
    console.error("Initial status fetch failed:", err);
  }

  const sse = new EventSource("/api/events");
  sse.onmessage = (ev) => {
    try {
      const data = JSON.parse(ev.data);
      applyState(data);
    } catch (err) {
      console.error("SSE parse error:", err);
    }
  };
}

window.addEventListener("DOMContentLoaded", bootstrap);
