/* Interactive, explicitly applied Lovelace heating-curve card for Brötje IWR zones. */
const CARD_VERSION = "1.2.2";
const INTEGRATION_DOMAIN = "broetje_heating";
const CURVE_KEYS = {
  footpoint: { suffix: "heating_curve_footpoint", domains: ["number", "sensor"] },
  gradient: { suffix: "heating_curve_gradient", domains: ["number", "sensor"] },
  maximum: { suffix: "max_flow_setpoint", domains: ["number", "sensor"] },
  outdoor: { suffix: "outside_temp", domains: ["sensor", "number"] },
  live: { suffix: "flow_setpoint", domains: ["sensor", "number"] },
};

function readOverrides(config = {}) {
  const overrides = { ...(config.overrides || {}) };
  const legacyKeys = {
    footpoint: "footpoint_entity",
    gradient: "gradient_entity",
    maximum: "max_flow_entity",
    outdoor: "outdoor_temperature_entity",
    live: "live_flow_target_entity",
  };
  for (const key of Object.keys(CURVE_KEYS)) {
    const entityId = config[`${key}_entity`] || config[legacyKeys[key]];
    if (entityId) overrides[key] = entityId;
  }
  return overrides;
}

function zoneFromUniqueId(uniqueId) {
  const match = String(uniqueId || "").match(/(?:^|_)zone(\d+)_(?:heating_curve_footpoint|heating_curve_gradient|max_flow_setpoint|outside_temp|flow_setpoint)$/);
  return match ? Number(match[1]) : null;
}

async function discoverCurveEntities(hass) {
  if (!hass?.connection?.sendMessagePromise) throw new Error("HA-Entity-Registry ist nicht verfügbar.");
  const [entities, devices] = await Promise.all([
    hass.connection.sendMessagePromise({ type: "config/entity_registry/list" }),
    hass.connection.sendMessagePromise({ type: "config/device_registry/list" }),
  ]);
  const targets = new Map();
  for (const device of devices || []) {
    for (const [domain, identifier] of device.identifiers || []) {
      if (domain !== INTEGRATION_DOMAIN) continue;
      const match = String(identifier).match(/_zone_(\d+)$/);
      if (!match) continue;
      const zone = Number(match[1]);
      targets.set(`${zone}:${device.id}`, { zone, device_id: device.id, name: device.name || `Brötje HK ${zone}` });
    }
  }
  for (const entity of entities || []) {
    if (entity.platform !== INTEGRATION_DOMAIN) continue;
    const zone = zoneFromUniqueId(entity.unique_id);
    if (!zone) continue;
    const key = `${zone}:${entity.device_id || ""}`;
    if (!targets.has(key)) targets.set(key, { zone, device_id: entity.device_id || null, name: `Brötje HK ${zone}` });
  }

  const byTarget = {};
  for (const target of targets.values()) {
    const targetKey = `${target.zone}:${target.device_id || ""}`;
    const matching = (entities || []).filter(entity => {
      if (entity.platform !== INTEGRATION_DOMAIN || zoneFromUniqueId(entity.unique_id) !== target.zone) return false;
      return !target.device_id || entity.device_id === target.device_id;
    });
    byTarget[targetKey] = {};
    for (const [key, spec] of Object.entries(CURVE_KEYS)) {
      const wantedSuffix = `zone${target.zone}_${spec.suffix}`;
      const candidates = matching.filter(entity => String(entity.unique_id || "").endsWith(wantedSuffix));
      candidates.sort((a, b) => spec.domains.indexOf(a.entity_id?.split(".")[0]) - spec.domains.indexOf(b.entity_id?.split(".")[0]));
      byTarget[targetKey][key] = candidates[0]?.entity_id || null;
    }
  }
  const availableTargets = [...targets.values()].filter(target => {
    const found = byTarget[`${target.zone}:${target.device_id || ""}`];
    return found?.footpoint && found?.gradient && found?.maximum;
  }).sort((a, b) => a.zone - b.zone || a.name.localeCompare(b.name));
  return { byTarget, targets: availableTargets, entities: (entities || []).filter(entity => entity.platform === INTEGRATION_DOMAIN) };
}

class HaBroetjeHeatingCurveCard extends HTMLElement {
  static getConfigElement() { return document.createElement("ha-broetje-heating-curve-card-editor"); }
  static getStubConfig() {
    return {
      type: "custom:ha-broetje-heating-curve-card",
      zone: 3,
    };
  }

  setConfig(config) {
    this._config = { title: "", zone: 3, ...config };
    this._config.zone = Math.max(1, Math.min(12, Number(this._config.zone) || 3));
    this._overrides = readOverrides(this._config);
    this._resolved = {};
    this._discoveryKey = null;
    this._discoveryConnection = null;
    this._previewOutdoor = null;
    this._previewSource = null;
    this._previewUserSet = false;
    this._drafts = {};
    this._editStatus = {};
    this._applyInFlight = false;
    this._render();
    this._loadEntities();
  }

  set hass(hass) { this._hass = hass; this._checkDraftConflicts(); this._loadEntities(); this._render(); }
  getCardSize() { return 5; }

  _loadEntities() {
    if (!this._config || !this._hass?.connection?.sendMessagePromise) return;
    const key = `${this._config.zone}:${this._config.zone_device_id || ""}`;
    if (key === this._discoveryKey && this._discoveryConnection === this._hass.connection) return;
    this._discoveryKey = key;
    this._discoveryConnection = this._hass.connection;
    discoverCurveEntities(this._hass).then(result => {
      if (`${this._config?.zone}:${this._config?.zone_device_id || ""}` !== key || this._hass?.connection !== this._discoveryConnection) return;
      const candidates = result.targets.filter(target => target.zone === this._config.zone);
      const selected = this._config.zone_device_id
        ? candidates.find(target => target.device_id === this._config.zone_device_id)
        : candidates.length === 1 ? candidates[0] : null;
      this._resolved = selected ? result.byTarget[`${selected.zone}:${selected.device_id || ""}`] || {} : {};
      this._discoveryError = selected ? null : this._config.zone_device_id
        ? `Das ausgewählte Brötje-Gerät für HK ${this._config.zone} wurde nicht gefunden. Bitte im Editor erneut auswählen.`
        : candidates.length > 1
          ? `Mehrere Brötje-Geräte mit HK ${this._config.zone} gefunden. Bitte in der Kartenkonfiguration das passende Gerät auswählen.`
          : null;
      this._render();
    }).catch(error => {
      if (`${this._config?.zone}:${this._config?.zone_device_id || ""}` !== key || this._hass?.connection !== this._discoveryConnection) return;
      this._resolved = {};
      this._discoveryError = error.message || "Entitäten konnten nicht automatisch erkannt werden.";
      this._render();
    });
  }

  _entity(key) { return this._overrides?.[key] || this._resolved?.[key] || null; }

  _number(entityId) {
    if (!entityId) return null;
    const state = entityId && this._hass?.states?.[entityId]?.state;
    if (state === undefined || state === null || ["unknown", "unavailable", "none", ""].includes(state)) return null;
    const value = Number(state);
    return Number.isFinite(value) ? value : null;
  }

  _render() {
    if (!this._config || !this._hass) return;
    const cfg = this._config;
    const base = this._displayValue("footpoint");
    const slope = this._displayValue("gradient");
    const maximum = this._displayValue("maximum");
    const live = this._number(this._entity("live"));
    const measuredOutdoor = this._number(this._entity("outdoor"));
    if (this._previewSource !== measuredOutdoor) {
      if (!this._previewUserSet) this._previewOutdoor = measuredOutdoor;
      this._previewSource = measuredOutdoor;
    }
    const outdoor = this._previewOutdoor ?? 0;
    const flow = base === null || slope === null || maximum === null
      ? null : Math.min(maximum, base + slope * (20 - outdoor));
    this._draw({ base, slope, maximum, live, measuredOutdoor, outdoor, flow });
  }

  _draw(values) {
    const { base, slope, maximum, live, measuredOutdoor, outdoor, flow } = values;
    const unavailable = [base, slope, maximum].some(v => v === null);
    const missing = ["footpoint", "gradient", "maximum"].filter(key => !this._entity(key));
    const fmt = (n, digits = 1) => n === null ? "–" : `${n.toFixed(digits)} °C`;
    const label = (n, digits = 1) => n === null ? "nicht verfügbar" : `${n.toFixed(digits)} Grad Celsius`;
    const width = 800, height = 430, left = 78, right = 28, top = 38, bottom = 68;
    const plotW = width - left - right, plotH = height - top - bottom;
    const xMin = -20, xMax = 20;
    const yMin = this._dragDomain?.yMin ?? Math.floor(Math.min(0, (base ?? 15) - 5) / 5) * 5;
    const yMax = this._dragDomain?.yMax ?? Math.ceil(((maximum ?? 50) + 5) / 5) * 5;
    const x = t => left + ((xMax - t) / (xMax - xMin)) * plotW;
    const y = t => top + ((yMax - t) / (yMax - yMin)) * plotH;
    const at = t => Math.min(maximum ?? 0, (base ?? 0) + (slope ?? 0) * (20 - t));
    const capTemp = slope > 0 && maximum !== null && base !== null
      ? Math.max(xMin, Math.min(xMax, 20 - ((maximum - base) / slope))) : xMin;
    const pointX = x(outdoor), pointY = y(flow ?? yMin);
    const lineStartX = x(xMax), lineEndX = x(xMin);
    const curvePath = `M ${lineStartX} ${y(at(xMax))} L ${x(capTemp)} ${y(at(capTemp))} L ${lineEndX} ${y(at(xMin))}`;
    const maxY = maximum === null ? yMax : y(maximum);
    const ticks = [];
    const tempStep = yMax - yMin > 45 ? 10 : 5;
    for (let t = Math.ceil(yMin / tempStep) * tempStep; t <= yMax; t += tempStep) {
      ticks.push(`<line x1="${left}" x2="${width-right}" y1="${y(t)}" y2="${y(t)}" class="grid"/><text x="${left-12}" y="${y(t)+5}" text-anchor="end" class="tick">${t}°</text>`);
    }
    const outdoorTicks = [];
    for (let t = xMax; t >= xMin; t -= 5) {
      const text = t > 0 ? `+${t}` : `${t}`;
      const anchor = t === xMax ? "start" : t === xMin ? "end" : "middle";
      outdoorTicks.push(`<text x="${x(t)}" y="${height-bottom+24}" text-anchor="${anchor}" class="outdoor-tick">${text}°C</text>`);
    }
    const liveLine = live === null ? "" : `<line x1="${left}" x2="${width-right}" y1="${y(live)}" y2="${y(live)}" class="live-line"/><text x="${width-right-4}" y="${y(live)-7}" text-anchor="end" class="live-label">Ist-Reglersoll ${fmt(live)}</text>`;
    const currentText = measuredOutdoor === null ? "Außentemperatur nicht konfiguriert" : `Außentemperatur: ${fmt(measuredOutdoor)}`;
    const handles = unavailable ? "" : this._parameterHandles({ base, slope, maximum, x, y, at, fmt });
    const controls = [["footpoint", "Fußpunkt", base], ["gradient", "Steilheit", slope], ["maximum", "Vorlauf max.", maximum]].map(([key, text, value]) => this._controlRow(key, text, value)).join("");
    const hasDrafts = Object.keys(this._drafts).length > 0;
    const hasApplicableDrafts = Object.entries(this._drafts).some(([key, draft]) => !draft.conflict && !draft.serviceSubmitted && !draft.serviceFailed && this._numberMeta(key) && draft.value !== Number(draft.baseState));
    const notices = Object.entries(this._editStatus).map(([key, message]) => `<li><b>${key === "footpoint" ? "Fußpunkt" : key === "gradient" ? "Steilheit" : "Vorlauf max."}:</b> ${this._escape(message)}</li>`).join("");
    this.innerHTML = `
      <ha-card header="${this._escape(this._config.title || `Heizkreis ${this._config.zone} · Heizkennlinie`)}">
        <div class="body">
          ${unavailable ? `<div class="error">Kurve für HK ${this._config.zone} nicht verfügbar. ${missing.length ? `Keine passenden Brötje-Entitäten gefunden: ${this._escape(missing.join(", "))}.` : "Mindestens ein Parameter ist unknown oder unavailable."} ${this._discoveryError ? this._escape(this._discoveryError) : "Im Expertenbereich können Entitäten manuell gewählt werden."}</div>` : ""}
          <div class="stats">
            <span>Fußpunkt <b>${fmt(base)}</b></span><span>Steilheit <b>${slope === null ? "–" : slope.toFixed(1)}</b></span><span>Vorlauf max. <b>${fmt(maximum)}</b></span>
          </div>
          <svg viewBox="0 0 ${width} ${height}" role="group" aria-label="Heizkennlinie. Vorschaupunkt und drei getrennte Parametergriffe.">
            ${ticks.join("")}
            <line x1="${left}" x2="${left}" y1="${top}" y2="${height-bottom}" class="axis"/>
            <line x1="${left}" x2="${width-right}" y1="${height-bottom}" y2="${height-bottom}" class="axis"/>
            ${outdoorTicks.join("")}
            <text x="${(left+width-right)/2}" y="${height-7}" text-anchor="middle" class="axis-label">Außentemperatur</text>
            <text transform="translate(18 ${(top+height-bottom)/2}) rotate(-90)" text-anchor="middle" class="axis-label">Heizkreis-Vorlauftemperatur</text>
            <line x1="${left}" x2="${width-right}" y1="${maxY}" y2="${maxY}" class="max-line"/>
            <text x="${left+8}" y="${maxY-8}" class="max-label">Max. ${fmt(maximum)}</text>
            <path d="${curvePath}" class="curve"/>
            ${liveLine}
            ${base !== null ? `<circle cx="${x(20)}" cy="${y(base)}" r="4" class="base-dot"/><text x="${x(20)+8}" y="${y(base)-9}" class="tick">Fußpunkt ${fmt(base)}</text>` : ""}
            ${handles}
            ${flow === null ? "" : `<line id="point-guide-y" x1="${pointX}" x2="${pointX}" y1="${pointY}" y2="${height-bottom}" class="guide"/><line id="point-guide-x" x1="${left}" x2="${pointX}" y1="${pointY}" y2="${pointY}" class="guide"/><circle id="curve-handle" cx="${pointX}" cy="${pointY}" r="24" class="hit" tabindex="0" role="slider" aria-label="Vorschau Außentemperatur" aria-valuemin="-20" aria-valuemax="20" aria-valuenow="${outdoor.toFixed(1)}" aria-valuetext="Außentemperatur ${label(outdoor)}; theoretischer Vorlaufsollwert ${label(flow)}"/> <circle id="curve-point" cx="${pointX}" cy="${pointY}" r="8" class="point" pointer-events="none"/>`}
          </svg>
          <section class="edit-panel" aria-label="Heizkurvenparameter bearbeiten"><h3>Parameter bearbeiten</h3>
            <p class="note">Griffe: Fußpunkt bei +20°C, Steilheit am Referenzpunkt −10°C, Maximum als Begrenzung. Änderungen bleiben Entwürfe, bis „Änderungen anwenden“ gewählt wird.</p>
            ${controls}
            <div class="actions"><button id="curve-reset" type="button" ${hasDrafts && !this._applyInFlight ? "" : "disabled"}>Entwurf verwerfen</button><button id="curve-apply" type="button" ${hasApplicableDrafts && !this._applyInFlight ? "" : "disabled"}>${this._applyInFlight ? "Wird angewendet…" : "Änderungen anwenden"}</button></div>
            ${notices ? `<ul class="edit-status" aria-live="polite">${notices}</ul>` : ""}</section>
          <div class="readout"><strong id="curve-readout">${fmt(outdoor)} außen → ${fmt(flow)} theoretischer Vorlauf</strong><span>${currentText}${this._entity("live") ? ` · Live-Reglersoll: ${fmt(live)}` : ""}</span>${measuredOutdoor === null ? "" : `<button type="button" id="preview-reset" class="preview-reset">Auf aktuelle Außentemperatur setzen</button>`}</div>
          <p class="note">Die Linie zeigt min. Vorlaufmaximum und Fußpunkt + Steilheit × (20°C − Außentemperatur). Der Live-Reglersollwert wird separat gestrichelt dargestellt. Der Vorschaupunkt schreibt niemals Werte.</p>
        </div>
      </ha-card>
      <style>
        .edit-panel{border-top:1px solid var(--divider-color,#ddd);margin-top:12px;padding:10px 4px 0}.edit-panel h3{font-size:16px;margin:4px 0}.parameter-row{display:grid;grid-template-columns:minmax(90px,1fr) minmax(100px,2fr) 70px;gap:10px;align-items:center;min-height:44px;font-size:14px}.parameter-row input{width:100%;accent-color:var(--primary-color,#03a9f4)}.parameter-row output{font-variant-numeric:tabular-nums;text-align:right}.param-handle{cursor:ns-resize;stroke:var(--card-background-color,#fff);stroke-width:3}.param-handle:focus{outline:none;stroke:var(--primary-color,#03a9f4);stroke-width:5}.readonly .param-handle{cursor:not-allowed;opacity:.65}.foot-handle{fill:var(--info-color,#2196f3)}.slope-handle{fill:var(--warning-color,#ff9800)}.max-handle{fill:var(--error-color,#e53935)}.handle-label{font-size:11px;fill:var(--primary-text-color,#212121);paint-order:stroke;stroke:var(--card-background-color,#fff);stroke-width:3px;stroke-linejoin:round}.actions{display:flex;justify-content:flex-end;gap:8px;padding:8px 0}.actions button{min-height:40px;padding:6px 12px;border:1px solid var(--divider-color,#aaa);border-radius:4px;background:var(--card-background-color,#fff);color:var(--primary-text-color,#212121);font:inherit;cursor:pointer}.actions button:disabled{opacity:.5;cursor:default}.edit-status{margin:4px 0;padding-left:22px;color:var(--error-color,#b00020);font-size:13px;line-height:1.5}
        .edit-panel{border-top:1px solid var(--divider-color,#ddd);margin-top:12px;padding:10px 4px 0}.edit-panel h3{font-size:16px;margin:4px 0}.parameter-row{display:grid;grid-template-columns:minmax(90px,1fr) minmax(100px,2fr) 70px;gap:10px;align-items:center;min-height:44px;font-size:14px}.parameter-row input{width:100%;accent-color:var(--primary-color,#03a9f4)}.parameter-row output{font-variant-numeric:tabular-nums;text-align:right}.param-handle{cursor:ns-resize;stroke:var(--card-background-color,#fff);stroke-width:3}.param-handle:focus{outline:none;stroke:var(--primary-color,#03a9f4);stroke-width:5}.readonly .param-handle{cursor:not-allowed;opacity:.65}.foot-handle{fill:var(--info-color,#2196f3)}.slope-handle{fill:var(--warning-color,#ff9800)}.max-handle{fill:var(--error-color,#e53935)}.handle-leader{stroke:var(--secondary-text-color,#777);stroke-dasharray:3 3;stroke-width:1.5;pointer-events:none}.handle-label{font-size:11px;fill:var(--primary-text-color,#212121);paint-order:stroke;stroke:var(--card-background-color,#fff);stroke-width:3px;stroke-linejoin:round}.preview-reset{width:max-content;margin-top:3px;padding:3px 8px;min-height:32px;border:1px solid var(--divider-color,#aaa);border-radius:4px;background:var(--card-background-color,#fff);color:var(--primary-text-color,#212121);font:inherit;font-size:12px;cursor:pointer}.outdoor-tick{fill:var(--secondary-text-color,#777);font-size:13px}.actions{display:flex;justify-content:flex-end;gap:8px;padding:8px 0}.actions button{min-height:40px;padding:6px 12px;border:1px solid var(--divider-color,#aaa);border-radius:4px;background:var(--card-background-color,#fff);color:var(--primary-text-color,#212121);font:inherit;cursor:pointer}.actions button:disabled{opacity:.5;cursor:default}.edit-status{margin:4px 0;padding-left:22px;color:var(--error-color,#b00020);font-size:13px;line-height:1.5}
        :host{display:block}.body{padding:0 16px 14px;color:var(--primary-text-color,#212121)}
        .stats{display:flex;flex-wrap:wrap;gap:8px 22px;padding:12px 4px 0;font-size:14px}.stats b{font-weight:600}
        svg{display:block;width:100%;height:auto;touch-action:none;overflow:visible}.grid{stroke:var(--divider-color,#d6d6d6);stroke-width:1;opacity:.65}.axis{stroke:var(--secondary-text-color,#777);stroke-width:1.5}.tick{fill:var(--secondary-text-color,#777);font-size:13px}.axis-label{fill:var(--primary-text-color,#212121);font-size:14px}.curve{fill:none;stroke:var(--primary-color,var(--accent-color,#03a9f4));stroke-width:4;stroke-linecap:round;stroke-linejoin:round}.max-line{stroke:var(--warning-color,#ff9800);stroke-dasharray:3 4;stroke-width:1.5}.max-label{fill:var(--warning-color,#ff9800);font-size:13px}.base-dot{fill:var(--primary-color,var(--accent-color,#03a9f4))}.guide{stroke:var(--primary-color,var(--accent-color,#03a9f4));stroke-dasharray:3 4;stroke-width:1.4}.point{fill:var(--primary-color,var(--accent-color,#03a9f4));stroke:var(--card-background-color,#fff);stroke-width:2}.hit{fill:transparent;cursor:grab;outline:none}.hit:focus{stroke:none}.hit:focus + .point{stroke:var(--primary-color,#039be5);stroke-width:4}.live-line{stroke:var(--success-color,#4caf50);stroke-width:2;stroke-dasharray:8 5}.live-label{fill:var(--success-color,#4caf50);font-size:12px}.readout{display:flex;flex-direction:column;gap:4px;padding:0 4px;font-size:14px}.readout span,.note{color:var(--secondary-text-color,#777)}.note{font-size:12px;line-height:1.45;margin:10px 4px 0}.error{padding:12px;color:var(--error-color,#db4437)}
      </style>`;
    this._bindPoint();
    this._bindParameterControls();
  }

  _bindPoint() {
    const handle = this.querySelector("#curve-handle");
    if (!handle) return;
    const coords = event => {
      const svg = this.querySelector("svg");
      if (!svg) return 0;
      const p = new DOMPoint(event.clientX, event.clientY).matrixTransform(svg.getScreenCTM().inverse());
      return Math.max(-20, Math.min(20, 20 - ((p.x - 78) / (800 - 78 - 28)) * 40));
    };
    const set = t => {
      this._previewUserSet = true;
      this._previewOutdoor = Math.round(t * 10) / 10;
      this._updatePoint();
    };
    handle.addEventListener("pointerdown", e => {
      e.preventDefault();
      this._draggingPointer = e.pointerId;
      this._onCurvePointerMove = move => { if (move.pointerId === this._draggingPointer) set(coords(move)); };
      this._onCurvePointerUp = up => {
        if (up.pointerId !== this._draggingPointer) return;
        window.removeEventListener("pointermove", this._onCurvePointerMove);
        window.removeEventListener("pointerup", this._onCurvePointerUp);
        this._draggingPointer = null;
      };
      window.addEventListener("pointermove", this._onCurvePointerMove);
      window.addEventListener("pointerup", this._onCurvePointerUp);
      set(coords(e));
    });
    handle.addEventListener("keydown", e => {
      const current = this._previewOutdoor ?? 0;
      if (["ArrowRight", "ArrowUp"].includes(e.key)) { e.preventDefault(); set(current + (e.shiftKey ? 5 : 1)); }
      else if (["ArrowLeft", "ArrowDown"].includes(e.key)) { e.preventDefault(); set(current - (e.shiftKey ? 5 : 1)); }
      else if (e.key === "Home") { e.preventDefault(); set(-20); }
      else if (e.key === "End") { e.preventDefault(); set(20); }
    });
    this.querySelector("#preview-reset")?.addEventListener("click", () => {
      this._previewUserSet = false;
      this._previewSource = this._number(this._entity("outdoor"));
      this._previewOutdoor = this._previewSource;
      this._render();
    });
  }

  _displayValue(key) { return this._drafts[key]?.value ?? this._number(this._entity(key)); }

  _numberMeta(key) {
    const entityId = this._entity(key), state = entityId && this._hass?.states?.[entityId];
    if (!entityId || entityId.split(".")[0] !== "number" || !state || ["unknown", "unavailable"].includes(state.state)) return null;
    const min = Number(state.attributes?.min), max = Number(state.attributes?.max), step = Number(state.attributes?.step), current = Number(state.state);
    return [min, max, step, current].every(Number.isFinite) && step > 0 && max >= min ? { entityId, min, max, step, current } : null;
  }

  _snap(key, raw) {
    const meta = this._numberMeta(key);
    if (!meta || !Number.isFinite(raw)) return null;
    const bounded = Math.min(meta.max, Math.max(meta.min, raw));
    const value = meta.min + Math.round((bounded - meta.min) / meta.step) * meta.step;
    const precision = Math.max(0, Math.min(6, (String(meta.step).split(".")[1] || "").length));
    return Number(Math.min(meta.max, Math.max(meta.min, value)).toFixed(precision));
  }

  _beginDraft(key, raw) {
    const meta = this._numberMeta(key), value = this._snap(key, raw);
    if (!meta || value === null) { this._editStatus[key] = "Kein verfügbarer, beschreibbarer Number-Parameter mit gültigen Grenzen gefunden."; this._render(); return; }
    if (!this._drafts[key] || this._drafts[key].serviceSubmitted) this._drafts[key] = { entityId: meta.entityId, baseState: String(this._hass.states[meta.entityId].state), value };
    else this._drafts[key].value = value;
    this._drafts[key].serviceFailed = false;
    if (value === Number(this._drafts[key].baseState)) delete this._drafts[key];
    delete this._editStatus[key];
    this._render();
  }

  _checkDraftConflicts() {
    for (const [key, draft] of Object.entries(this._drafts || {})) {
      const state = this._hass?.states?.[draft.entityId];
      if (draft.serviceSubmitted) {
        if (state && Number(state.state) === draft.value) {
          this._editStatus[key] = `HA-Entitätszustand meldet ${state.state}. Das ist keine separate Modbus-Register-Rücklesung.`;
          delete this._drafts[key];
        } else {
          this._editStatus[key] = `HA-Dienstaufruf bestätigt; HA meldet derzeit ${state?.state ?? "keinen Wert"}, Ziel war ${draft.value}. Kein automatischer zweiter Schreibversuch.`;
        }
        continue;
      }
      if (!state || ["unknown", "unavailable"].includes(state.state)) draft.conflict = "Parameter ist inzwischen nicht verfügbar; Entwurf nicht angewendet.";
      else if (String(state.state) !== draft.baseState) draft.conflict = `HA-Wert hat sich extern von ${draft.baseState} auf ${state.state} geändert; dieser Entwurf wird nicht darübergeschrieben.`;
      else draft.conflict = null;
      if (draft.conflict) this._editStatus[key] = draft.conflict;
    }
  }

  _parameterHandles({ base, slope, maximum, x, y, at, fmt }) {
    return [
      ["footpoint", x(20), y(base), x(20) + 52, y(base), "Fußpunkt", "foot-handle"],
      ["gradient", x(-10), y(at(-10)), x(-10) - 52, y(at(-10)), "Steilheit", "slope-handle"],
      ["maximum", x(-20), y(maximum), x(-20) - 52, y(maximum), "Vorlaufmaximum", "max-handle"],
    ].map(([key, leaderX, leaderY, cx, cy, labelText, cls]) => {
      const meta = this._numberMeta(key), value = this._displayValue(key);
      return `<g class="parameter-grip ${meta ? "editable" : "readonly"}" data-param="${key}"><line x1="${leaderX}" y1="${leaderY}" x2="${cx}" y2="${cy}" class="handle-leader"/><circle id="handle-${key}" tabindex="${meta ? "0" : "-1"}" role="${meta ? "slider" : "img"}" aria-label="${labelText}" aria-orientation="vertical" aria-valuemin="${meta?.min ?? value}" aria-valuemax="${meta?.max ?? value}" aria-valuenow="${value}" aria-valuetext="${labelText}: ${value}" cx="${cx}" cy="${cy}" r="24" class="param-handle ${cls}"/><text x="${cx+25}" y="${cy-8}" class="handle-label">${labelText} ${fmt(value, key === "gradient" ? 2 : 1)}</text></g>`;
    }).join("");
  }

  _controlRow(key, labelText, value) {
    const meta = this._numberMeta(key), draft = this._drafts[key], shown = draft?.value ?? value;
    if (!meta) return `<div class="parameter-row"><label>${labelText}</label><span>Nur lesbar oder nicht verfügbar</span><output>${shown === null ? "–" : shown}</output></div>`;
    const pending = draft && draft.value !== Number(draft.baseState);
    return `<div class="parameter-row"><label for="param-${key}">${labelText}${pending ? " · Entwurf" : ""}</label><input id="param-${key}" data-edit="${key}" type="range" min="${meta.min}" max="${meta.max}" step="${meta.step}" value="${shown ?? meta.current}" aria-label="${labelText}"/><output>${shown ?? meta.current}</output></div>`;
  }

  _bindParameterControls() {
    this.querySelectorAll("[data-edit]").forEach(input => input.addEventListener("change", event => this._beginDraft(event.currentTarget.dataset.edit, Number(event.currentTarget.value))));
    this.querySelectorAll(".parameter-grip.editable").forEach(grip => {
      const key = grip.dataset.param, circle = grip.querySelector("circle");
      const changeFromPointer = event => {
        const svg = this.querySelector("svg"), p = new DOMPoint(event.clientX, event.clientY).matrixTransform(svg.getScreenCTM().inverse());
        const base = this._displayValue("footpoint"), max = this._displayValue("maximum");
        const yMin = this._dragDomain?.yMin ?? Math.floor(Math.min(0, (base ?? 15) - 5) / 5) * 5, yMax = this._dragDomain?.yMax ?? Math.ceil(((max ?? 50) + 5) / 5) * 5;
        const target = yMax - ((p.y - 38) / (430 - 38 - 68)) * (yMax - yMin);
        this._beginDraft(key, key === "footpoint" || key === "maximum" ? target : (target - base) / 30);
      };
      circle.addEventListener("pointerdown", event => {
        event.preventDefault();
        const base = this._displayValue("footpoint"), max = this._displayValue("maximum");
        this._dragDomain = { yMin: Math.floor(Math.min(0, (base ?? 15) - 5) / 5) * 5, yMax: Math.ceil(((max ?? 50) + 5) / 5) * 5 };
        const pointerId = event.pointerId;
        const move = next => { if (next.pointerId === pointerId) changeFromPointer(next); };
        const up = next => { if (next.pointerId === pointerId) { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); this._dragDomain = null; this._render(); } };
        window.addEventListener("pointermove", move); window.addEventListener("pointerup", up); changeFromPointer(event);
      });
      circle.addEventListener("keydown", event => {
        const meta = this._numberMeta(key); if (!meta) return;
        const current = this._drafts[key]?.value ?? meta.current, multiplier = event.shiftKey ? 10 : 1;
        if (["ArrowUp", "ArrowRight"].includes(event.key)) { event.preventDefault(); this._beginDraft(key, current + meta.step * multiplier); this.querySelector(`#handle-${key}`)?.focus(); }
        else if (["ArrowDown", "ArrowLeft"].includes(event.key)) { event.preventDefault(); this._beginDraft(key, current - meta.step * multiplier); this.querySelector(`#handle-${key}`)?.focus(); }
        else if (event.key === "Home") { event.preventDefault(); this._beginDraft(key, meta.min); this.querySelector(`#handle-${key}`)?.focus(); }
        else if (event.key === "End") { event.preventDefault(); this._beginDraft(key, meta.max); this.querySelector(`#handle-${key}`)?.focus(); }
      });
    });
    this.querySelector("#curve-reset")?.addEventListener("click", () => { this._drafts = {}; this._editStatus = {}; this._render(); });
    this.querySelector("#curve-apply")?.addEventListener("click", () => this._applyDrafts());
  }

  async _applyDrafts() {
    if (this._applyInFlight || !this._hass?.callService) return;
    this._checkDraftConflicts();
    const candidates = Object.entries(this._drafts).filter(([key, draft]) => {
      const meta = this._numberMeta(key);
      if (!meta || draft.conflict || draft.serviceSubmitted || draft.serviceFailed || meta.entityId !== draft.entityId) return false;
      if (String(this._hass.states[draft.entityId].state) !== draft.baseState) {
        draft.conflict = "Wert änderte sich vor dem Anwenden; Entwurf übersprungen."; this._editStatus[key] = draft.conflict; return false;
      }
      return this._snap(key, draft.value) !== null && this._snap(key, draft.value) !== Number(draft.baseState);
    });
    if (!candidates.length) { this._render(); return; }
    this._applyInFlight = true; this._render();
    for (const [key, draft] of candidates) {
      const meta = this._numberMeta(key);
      if (!meta || meta.entityId !== draft.entityId || String(this._hass.states[draft.entityId]?.state) !== draft.baseState) {
        this._editStatus[key] = "Wert änderte sich während der Anwendung; übersprungen."; continue;
      }
      try {
        await this._hass.callService("number", "set_value", { entity_id: draft.entityId, value: this._snap(key, draft.value) });
        draft.serviceSubmitted = true;
        const deadline = Date.now() + 10000;
        while (Date.now() < deadline && Number(this._hass.states[draft.entityId]?.state) !== draft.value) {
          await new Promise(resolve => setTimeout(resolve, 250));
        }
        this._checkDraftConflicts();
        if (this._drafts[key]) this._editStatus[key] = `HA-Dienstaufruf bestätigt; HA meldet ${this._hass.states[draft.entityId]?.state ?? "keinen Wert"} statt ${draft.value} (Prüfung nach 10 s). Kein automatischer zweiter Schreibversuch; Register nicht rückgelesen.`;
      } catch (error) {
        draft.serviceFailed = true;
        this._editStatus[key] = `Fehler beim Anwenden: ${error?.message || String(error)}. Entwurf bleibt bestehen; erfolgreiche Felder wurden nicht zurückgeschrieben.`;
      }
    }
    this._applyInFlight = false; this._render();
  }

  _updatePoint() {
    const handle = this.querySelector("#curve-handle");
    if (!handle) return;
    const base = this._displayValue("footpoint");
    const slope = this._displayValue("gradient");
    const maximum = this._displayValue("maximum");
    if ([base, slope, maximum].some(v => v === null)) return;
    const outdoor = this._previewOutdoor ?? 0;
    const flow = Math.min(maximum, base + slope * (20 - outdoor));
    const left = 78, top = 38, width = 800, right = 28, height = 430, bottom = 68;
    const yMin = this._dragDomain?.yMin ?? Math.floor(Math.min(0, base - 5) / 5) * 5;
    const yMax = this._dragDomain?.yMax ?? Math.ceil((maximum + 5) / 5) * 5;
    const px = left + ((20 - outdoor) / 40) * (width - left - right);
    const py = top + ((yMax - flow) / (yMax - yMin)) * (height - top - bottom);
    handle.setAttribute("cx", px);
    handle.setAttribute("cy", py);
    handle.setAttribute("aria-valuenow", outdoor.toFixed(1));
    handle.setAttribute("aria-valuetext", `Außentemperatur ${outdoor.toFixed(1)} Grad Celsius; theoretischer Vorlaufsollwert ${flow.toFixed(1)} Grad Celsius`);
    for (const id of ["curve-point"]) {
      const point = this.querySelector(`#${id}`);
      point?.setAttribute("cx", px);
      point?.setAttribute("cy", py);
    }
    const xGuide = this.querySelector("#point-guide-x");
    xGuide?.setAttribute("x2", px);
    xGuide?.setAttribute("y1", py);
    xGuide?.setAttribute("y2", py);
    const yGuide = this.querySelector("#point-guide-y");
    yGuide?.setAttribute("x1", px);
    yGuide?.setAttribute("x2", px);
    yGuide?.setAttribute("y1", py);
    this.querySelector("#curve-readout").textContent = `${outdoor.toFixed(1)} °C außen → ${flow.toFixed(1)} °C theoretischer Vorlauf`;
  }

  _escape(value) {
    return String(value ?? "").replace(/[&<>"']/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
  }
}

class HaBroetjeHeatingCurveCardEditor extends HTMLElement {
  setConfig(config) {
    this._config = { zone: 3, ...config };
    this._config.zone = Math.max(1, Math.min(12, Number(this._config.zone) || 3));
    this._overrides = readOverrides(this._config);
    this._discoveryKey = null;
    this._registry = null;
    this._discoveryError = null;
    this._render();
    this._loadRegistry();
  }

  set hass(hass) { this._hass = hass; this._loadRegistry(); this._render(); }

  _loadRegistry() {
    const connection = this._hass?.connection;
    if (!connection?.sendMessagePromise || this._discoveryKey === connection) return;
    this._discoveryKey = connection;
    discoverCurveEntities(this._hass).then(result => {
      if (this._hass?.connection !== connection) return;
      this._registry = result;
      this._discoveryError = null;
      this._render();
    }).catch(error => {
      if (this._hass?.connection !== connection) return;
      this._registry = null;
      this._discoveryError = error.message || "Entity-Registry konnte nicht gelesen werden.";
      this._render();
    });
  }

  _emitConfig() {
    const config = {
      type: "custom:ha-broetje-heating-curve-card",
      zone: this._config.zone,
      ...(this._config.zone_device_id ? { zone_device_id: this._config.zone_device_id } : {}),
      ...(this._config.title ? { title: this._config.title } : {}),
      overrides: Object.fromEntries(Object.entries(this._overrides).filter(([, value]) => value)),
    };
    this.dispatchEvent(new CustomEvent("config-changed", { detail: { config }, bubbles: true, composed: true }));
  }

  _render() {
    if (!this._config) return;
    const targets = this._registry?.targets || [];
    const currentTarget = targets.find(target => target.zone === this._config.zone && target.device_id === this._config.zone_device_id)
      || (targets.filter(target => target.zone === this._config.zone).length === 1 ? targets.find(target => target.zone === this._config.zone) : null);
    const options = targets.length
      ? (() => {
          const counts = Object.fromEntries([...new Set(targets.map(target => target.zone))].map(zone => [zone, targets.filter(target => target.zone === zone).length]));
          const order = {};
          const needsChoice = !currentTarget && (counts[this._config.zone] || 0) > 1;
          const choices = targets.map(target => {
            order[target.zone] = (order[target.zone] || 0) + 1;
            const label = counts[target.zone] > 1 ? `Heizkreis ${target.zone} · Brötje-Gerät ${order[target.zone]}` : `Heizkreis ${target.zone}`;
            const value = `${target.zone}::${target.device_id || ""}`;
            return `<option value="${this._escape(value)}" ${currentTarget === target ? "selected" : ""}>${this._escape(label)}</option>`;
          }).join("");
          return `${needsChoice ? `<option value="" disabled selected>HK ${this._config.zone}: Brötje-Gerät auswählen</option>` : ""}${choices}`;
        })()
      : `<option value="${this._config.zone}::${this._escape(this._config.zone_device_id || "")}" selected>Heizkreis ${this._config.zone}</option>`;
    const overrideFields = [
      ["footpoint", "Fußpunkt Entität"], ["gradient", "Steilheit Entität"],
      ["maximum", "Vorlauf max. Entität"], ["outdoor", "Außentemperatur Entität"],
      ["live", "Live-Reglersollwert Entität"],
    ];
    const fields = overrideFields.map(([key, label]) => `
      <label class="override-row"><span>${label}</span><input data-override="${key}" type="text" placeholder="Automatisch aus HK ${this._config.zone}" value="${this._escape(this._overrides[key] || "")}"/></label>
    `).join("");
    const chosen = currentTarget ? `Automatisch erkannt: ${targets.filter(target => target.zone === currentTarget.zone).length > 1 ? `Brötje-Gerät ${targets.filter(target => target.zone === currentTarget.zone).indexOf(currentTarget) + 1}` : `Heizkreis ${currentTarget.zone}`}` : `HK ${this._config.zone} ist nicht eindeutig ausgewählt.`;
    this.innerHTML = `
      <ha-card header="Brötje Heizkurve konfigurieren">
        <div class="editor-body">
          <label class="zone-row"><span>Heizkreis</span><select id="curve-zone">${options}</select></label>
          <div class="hint">${this._escape(chosen)}. Die Karte liest Fußpunkt, Steilheit, Vorlaufmaximum und Außentemperatur aus der Brötje-Integration.</div>
          ${this._discoveryError ? `<div class="error">Entity-Registry nicht lesbar: ${this._escape(this._discoveryError)} Manuelle Entitätsüberschreibungen sind unten verfügbar.</div>` : ""}
          <details ${Object.keys(this._overrides).length ? "open" : ""}>
            <summary>Erweitert: Entitäten überschreiben</summary>
            <div class="overrides">${fields}</div>
          </details>
        </div>
      </ha-card>
      <style>
        :host{display:block}.editor-body{padding:16px;color:var(--primary-text-color,#212121)}
        .zone-row,.override-row{display:flex;align-items:center;gap:16px;min-height:44px}.zone-row>span,.override-row>span{flex:0 0 42%;font-size:14px}
        select,input{box-sizing:border-box;min-width:0;width:58%;min-height:38px;padding:6px 10px;border:1px solid var(--divider-color,#aaa);border-radius:4px;background:var(--card-background-color,#fff);color:var(--primary-text-color,#212121);font:inherit}
        .hint{color:var(--secondary-text-color,#777);font-size:12px;line-height:1.45;margin:8px 0 14px}details{border-top:1px solid var(--divider-color,#ddd);padding-top:12px}summary{cursor:pointer;font-size:14px}.overrides{padding-top:8px}.error{color:var(--error-color,#b00020);font-size:12px;line-height:1.45;padding:8px 0}
      </style>`;
    this.querySelector("#curve-zone")?.addEventListener("change", event => {
      const [zone, deviceId] = event.target.value.split("::");
      this._config.zone = Number(zone);
      this._config.zone_device_id = deviceId || undefined;
      this._emitConfig();
    });
    this.querySelectorAll("[data-override]").forEach(input => input.addEventListener("change", event => {
      const key = event.currentTarget.dataset.override;
      const value = event.currentTarget.value.trim();
      if (value) this._overrides[key] = value;
      else delete this._overrides[key];
      this._emitConfig();
    }));
  }

  _escape(value) {
    return String(value ?? "").replace(/[&<>"']/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
  }
}

if (!customElements.get("ha-broetje-heating-curve-card")) {
  customElements.define("ha-broetje-heating-curve-card", HaBroetjeHeatingCurveCard);
  customElements.define("ha-broetje-heating-curve-card-editor", HaBroetjeHeatingCurveCardEditor);
  window.customCards = window.customCards || [];
  window.customCards.push({ type: "ha-broetje-heating-curve-card", name: "Brötje Heizkurve", description: "Heating curve preview with explicit parameter Apply", preview: true });
  console.info(`%c HA Brötje heating curve card ${CARD_VERSION} loaded`, "color: #03a9f4; font-weight: bold;");
}
