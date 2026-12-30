"use strict";

const HfdlMap = (() => {
  const container = document.getElementById("world-map");
  const allPaths = document.getElementById("map-aircraft-paths");
  const heardOnly = document.getElementById("map-heard-only");
  const airframesToggle = document.getElementById("map-airframes-receivers");
  const airframesNote = document.getElementById("map-airframes-note");
  const airframesStatus = document.getElementById("map-airframes-status");
  const airframesLegend = document.getElementById("map-airframes-legend");
  const frameWindow = document.getElementById("map-frame-window");
  const frameHandle = document.getElementById("map-frame-handle");
  const frameTitle = document.getElementById("map-frame-title");
  const frameDetail = document.getElementById("map-frame-detail");
  const frameReception = document.getElementById("map-frame-reception");
  const frameLabel = document.getElementById("map-frame-label");
  const frameStatus = document.getElementById("map-frame-status");
  const frameList = document.getElementById("map-frame-list");
  const world = [[-78, -180], [83, 180]];
  const markers = new Map();
  let map, paths, selected, origin, latest, points = [];
  let airframesLayer, airframesCatalogue;
  let pathKey = "";
  let frameRequest, frameHours, drag;
  const frequencyFormat = new Intl.NumberFormat("en-US", {maximumFractionDigits: 3});

  function placeFrameWindow(left, top) {
    const {width, height} = frameWindow.getBoundingClientRect();
    frameWindow.style.left = `${Math.max(8, Math.min(left, innerWidth - width - 8))}px`;
    frameWindow.style.top = `${Math.max(8, Math.min(top, innerHeight - height - 8))}px`;
    frameWindow.style.right = "auto";
  }

  function keepFrameWindowInView() {
    if (frameWindow.open && frameWindow.style.left) {
      const {left, top} = frameWindow.getBoundingClientRect();
      placeFrameWindow(left, top);
    }
  }

  frameHandle.addEventListener("pointerdown", event => {
    if (event.button !== 0 || event.target.closest("button") || drag) return;
    const {left, top} = frameWindow.getBoundingClientRect();
    drag = {id: event.pointerId, x: event.clientX - left, y: event.clientY - top};
    frameHandle.setPointerCapture(drag.id);
  });
  frameHandle.addEventListener("pointermove", event => {
    if (event.pointerId === drag?.id) placeFrameWindow(event.clientX - drag.x, event.clientY - drag.y);
  });
  frameHandle.addEventListener("lostpointercapture", () => { drag = null; });
  window.addEventListener("resize", keepFrameWindowInView);
  frameWindow.addEventListener("keydown", event => {
    if (event.key === "Escape") frameWindow.close();
  });
  frameWindow.addEventListener("close", () => {
    if (frameWindow.open) return;
    frameRequest?.abort();
    frameRequest = null;
    selected = null;
    drag = null;
    frameList.replaceChildren();
    redrawPaths();
  });

  function init() {
    if (!window.L) {
      container.textContent = "The map library could not load.";
      return false;
    }
    map = L.map(container, {
      crs: L.CRS.EPSG4326, minZoom: -1, maxZoom: 5.5, zoomSnap: 0.25, zoomDelta: 0.75,
      scrollWheelZoom: false, maxBounds: [[-90, -185], [90, 185]], maxBoundsViscosity: 0.8,
      preferCanvas: true,
    });
    map.fitBounds(world, {animate: false});
    L.control.scale({imperial: false, maxWidth: 100}).addTo(map);
    map.attributionControl.setPrefix(false);
    map.attributionControl.addAttribution('<a href="https://www.naturalearthdata.com/">Natural Earth</a>');
    const base = map.createPane("basemap");
    base.style.zIndex = "300";
    base.style.pointerEvents = "none";
    const grid = L.layerGroup().addTo(map);
    for (let x = -150; x <= 150; x += 30)
      L.polyline([[-90, x], [90, x]], {color: "#365c70", opacity: 0.3, weight: 1, interactive: false}).addTo(grid);
    for (let y = -60; y <= 60; y += 30)
      L.polyline([[y, -180], [y, 180]], {color: "#365c70", opacity: 0.3, weight: 1, interactive: false}).addTo(grid);

    fetch("/world-countries.json").then(response => {
      if (!response.ok) throw new Error("Basemap unavailable");
      return response.json();
    }).then(data => {
      L.geoJSON(data, {pane: "basemap", interactive: false, smoothFactor: 0.5,
        style: {color: "#54788a", weight: 0.75, opacity: 0.75, fillColor: "#1b394b", fillOpacity: 1},
      }).addTo(map);
    }).catch(() => { document.getElementById("map-station-count").title = "Basemap could not load"; });

    const oceans = L.layerGroup();
    for (const [lat, lon, text] of [
      [25, -45, "NORTH ATLANTIC"], [18, -145, "NORTH PACIFIC"],
      [-29, -25, "SOUTH ATLANTIC"], [-25, 83, "INDIAN OCEAN"], [-26, -126, "SOUTH PACIFIC"],
    ]) {
      const icon = L.divIcon({className: "ocean-label", html: text, iconSize: [140, 16], iconAnchor: [70, 8]});
      L.marker([lat, lon], {icon, interactive: false, keyboard: false}).addTo(oceans);
    }
    function labelOceans() {
      if (map.getZoom() < 2.75) oceans.addTo(map);
      else oceans.remove();
    }
    map.on("zoomend", labelOceans);
    labelOceans();
    paths = L.layerGroup().addTo(map);
    airframesLayer = L.layerGroup();
    document.getElementById("map-fit").addEventListener("click", () => fit());
    document.getElementById("map-world").addEventListener("click", () => map.fitBounds(world));
    allPaths.addEventListener("change", redrawPaths);
    heardOnly.addEventListener("change", () => update(latest));
    airframesToggle.addEventListener("change", () => void toggleAirframes());
    if (airframesToggle.checked) void toggleAirframes();
    return true;
  }

  function addAirframesSites(sites) {
    const countries = new Intl.DisplayNames(["en"], {type: "region"});
    for (const site of sites) {
      const total = site.receivers.length;
      const location = `${site.place}, ${countries.of(site.country)}`;
      const title = total === 1 ? `${site.receivers[0].id} · ${location}` : `${total} Airframes receivers · ${location}`;
      const icon = L.divIcon({
        className: `map-pin airframes${total > 1 ? " multiple" : ""}${site.receivers.every(row => row.inactive) ? " inactive" : ""}`,
        html: `<span>${total > 1 ? total : ""}</span>`, iconSize: [20, 20],
      });
      const rows = site.receivers.map(row =>
        `<li><a href="https://app.airframes.io/stations/${encodeURIComponent(row.id)}" target="_blank" rel="noopener noreferrer">${esc(row.id)}</a>${row.inactive ? " · Listed inactive" : ""}</li>`);
      L.marker([site.lat, site.lon], {icon, title, zIndexOffset: 80}).bindPopup(
        `<strong>${esc(location)}</strong><br><span>Airframes HFDL · Near ${esc(site.airport)}</span><ul class="airframes-popup-list">${rows.join("")}</ul>`,
        {maxHeight: 220},
      ).addTo(airframesLayer);
    }
  }

  async function toggleAirframes() {
    airframesNote.hidden = !airframesToggle.checked;
    if (!airframesToggle.checked) {
      airframesLayer.remove();
      airframesLegend.hidden = true;
      return;
    }

    airframesStatus.textContent = "Loading Airframes receivers…";
    airframesCatalogue ??= fetch("/airframes-receivers.json").then(response => {
      if (!response.ok) throw new Error("Catalogue unavailable");
      return response.json();
    }).catch(error => {
      airframesCatalogue = null;
      throw error;
    });
    try {
      const catalogue = await airframesCatalogue;
      if (!airframesToggle.checked) return;
      if (!airframesLayer.getLayers().length) addAirframesSites(catalogue.sites);
      const count = catalogue.sites.reduce((total, site) => total + site.receivers.length, 0);
      airframesLayer.addTo(map);
      airframesLegend.hidden = false;
      const scope = catalogue.scope === "selected" ? " · Selected listings" : "";
      airframesStatus.textContent = `${count} HFDL receivers${scope} · Snapshot ${catalogue.as_of}`;
    } catch {
      airframesStatus.textContent = "Airframes receiver snapshot unavailable.";
    }
  }

  function fit(animate = true) {
    if (points.length < 2) {
      if (points.length) map.setView(points[0], 3, {animate});
      else map.fitBounds(world, {animate});
      return;
    }
    map.fitBounds(points, {padding: [52, 44], maxZoom: 4.5, animate});
  }

  // Interpolate on the unit sphere, then split map lines at the dateline.
  function greatCircle(from, to) {
    const rad = Math.PI / 180;
    const vector = ([lat, lon]) => [
      Math.cos(lat * rad) * Math.cos(lon * rad),
      Math.cos(lat * rad) * Math.sin(lon * rad),
      Math.sin(lat * rad),
    ];
    const a = vector(from), b = vector(to);
    const angle = Math.acos(Math.max(-1, Math.min(1, a.reduce((sum, v, i) => sum + v * b[i], 0))));
    if (angle < 1e-7 || Math.PI - angle < 1e-7) return [];
    const segments = [[from]];
    let segment = segments[0];
    for (let i = 1; i <= 48; i++) {
      const right = i / 48, left = 1 - right;
      const [x, y, z] = a.map((v, j) => v * Math.sin(left * angle) + b[j] * Math.sin(right * angle));
      const point = i === 48 ? to : [Math.atan2(z, Math.hypot(x, y)) / rad, Math.atan2(y, x) / rad];
      const previous = segment.at(-1);
      if (Math.abs(previous[1] - point[1]) > 180) {
        const edge = previous[1] > 0 ? 180 : -180;
        const endLon = point[1] + 2 * edge;
        const t = (edge - previous[1]) / (endLon - previous[1]);
        const edgeLat = previous[0] + t * (point[0] - previous[0]);
        segment.push([edgeLat, edge]);
        segment = [[edgeLat, -edge]];
        segments.push(segment);
      }
      segment.push(point);
    }
    return segments;
  }

  function redrawPaths() {
    const selectedKey = selected?.key;
    const visible = [...markers].filter(([id, item]) =>
      (item.kind === "ground" && item.heard) || (item.kind === "aircraft" && (allPaths.checked || id === selectedKey)));
    const key = JSON.stringify([origin, selectedKey, visible.map(([id, item]) => [id, item.position])]);
    if (key === pathKey) return;
    pathKey = key;
    paths.clearLayers();
    if (!origin) return;
    for (const [id, item] of visible) {
      const ground = item.kind === "ground";
      const focused = id === selectedKey;
      L.polyline(greatCircle(origin, item.position), {
        interactive: false, color: ground ? "#ffbd65" : "#53e1e1",
        weight: focused ? 2 : 1.15, opacity: focused ? 0.9 : ground ? 0.57 : 0.24,
        dashArray: ground ? "5 5" : null,
      }).addTo(paths);
    }
  }

  function updateFrameHeading() {
    frameTitle.textContent = selected.title;
    frameDetail.textContent = selected.detail;
    frameReception.textContent = selected.reception;
    frameLabel.textContent = latest.meta.source_state === "sample" ? "Latest sample frames" :
      selected.kind === "ground" ? "Latest decoded uplinks" : "Latest decoded frames";
  }

  function showFrames(entry) {
    map.closePopup();
    entry.marker.closeTooltip();
    selected = entry;
    updateFrameHeading();
    if (!frameWindow.open) frameWindow.show();
    redrawPaths();
    void loadFrames(entry, latest.meta.window_hours);
  }

  function receptionText(frequency, timestamp) {
    if (!Number.isFinite(timestamp) || !Number.isFinite(frequency)) return "No local reception in this window";
    return `Last heard · ${frequencyFormat.format(frequency)} kHz · ${utc(timestamp, true)} UTC`;
  }

  function showFrameStatus(message) {
    frameStatus.textContent = message;
    frameStatus.hidden = !message;
  }

  async function loadFrames(entry, hours) {
    frameRequest?.abort();
    const request = new AbortController();
    frameRequest = request;
    frameHours = hours;
    frameList.replaceChildren();
    showFrameStatus("Loading decoded frames…");
    const query = new URLSearchParams({
      kind: entry.kind === "ground" ? "station" : "aircraft",
      id: entry.frameId,
      hours,
    });
    const timeout = setTimeout(() => request.abort(), 6000);
    try {
      const response = await fetch(`/api/map/frames?${query}`, {mode: "same-origin", signal: request.signal});
      if (!response.ok) throw new Error("Frame history unavailable");
      const {frames} = await response.json();
      if (frameRequest !== request || !frameWindow.open) return;
      for (const [index, frame] of frames.entries()) {
        const text = document.createElement("pre");
        text.tabIndex = 0;
        text.setAttribute("aria-label", `Decoded frame ${index + 1}`);
        text.textContent = formatHfdlTranscript(frame, frame.freq_khz);
        frameList.append(text);
      }
      showFrameStatus(frames.length ? "" : "No matching frames in this window.");
    } catch {
      if (frameRequest === request && frameWindow.open) showFrameStatus("Decoded frames unavailable.");
    } finally {
      clearTimeout(timeout);
      if (frameRequest === request) {
        frameRequest = null;
        keepFrameWindowInView();
      }
    }
  }

  function update(data) {
    latest = data;
    if (!map && !init()) return;
    const known = point => Number.isFinite(point.lat) && Number.isFinite(point.lon);
    const aircraft = data.aircraft.filter(known);
    const activity = new Map(data.ground_stations.map(row => [row.station_id, row]));
    const catalogue = data.stations.filter(known);
    const heardCount = catalogue.filter(row => activity.get(row.id)?.uplinks > 0).length;
    const stations = heardOnly.checked ? catalogue.filter(row => activity.get(row.id)?.uplinks > 0) : catalogue;
    origin = known(data.receiver) ? [data.receiver.lat, data.receiver.lon] : null;
    const range = row => row.range_km == null ? "" : ` · ${fmt.format(row.range_km)} km`;
    const entries = [...aircraft.map(row => ({
      key: `a/${row.icao || row.flight_id || `${row.station_id}/${row.aircraft_id}`}`,
      kind: "aircraft", row, title: identity(row),
      detail: `Position reported ${utc(row.position_ts, true)} UTC${range(row)}`,
      reception: receptionText(row.freq_khz, row.ts),
      opacity: Date.now() / 1000 - row.position_ts < 3600 ? 1 : 0.61,
    })), ...stations.map(row => {
      const local = activity.get(row.id);
      const heard = local?.uplinks > 0;
      return {
        key: `g/${row.id}`, kind: "ground", row, heard, title: row.name,
        detail: heard ? `GS ${row.id} · ${fmt.format(local.uplinks)} uplinks heard here${range(local)}` :
          `GS ${row.id} · No uplinks heard here in this window`,
        reception: receptionText(local?.last_uplink_freq_khz, local?.last_uplink_ts),
      };
    })];
    if (origin) entries.push({key: "receiver", kind: "receiver", row: data.receiver,
      title: data.receiver.name, detail: "Receiving station"});

    points = [];
    const live = new Set();
    for (const item of entries) {
      const {key, kind, row} = item;
      if (live.has(key)) continue;
      live.add(key);
      const position = [row.lat, row.lon];
      if (kind !== "ground" || item.heard) points.push(position);
      if (!markers.has(key)) {
        const icon = L.divIcon({className: `map-pin ${kind}`, html: "<span></span>", iconSize: [20, 20]});
        const marker = L.marker(position, {icon, zIndexOffset: kind === "receiver" ? 600 : 0})
          .addTo(map);
        marker.getElement().setAttribute("aria-label", item.title);
        const entry = {marker, kind, key};
        if (kind === "receiver") {
          marker.bindPopup(`<strong>${esc(item.title)}</strong><br><span>${esc(item.detail)}</span>`);
        } else {
          marker.getElement().setAttribute("aria-haspopup", "dialog");
          const tooltip = document.createElement("div");
          entry.hoverTitle = document.createElement("strong");
          entry.hoverReception = document.createElement("div");
          tooltip.append(entry.hoverTitle, entry.hoverReception);
          marker.bindTooltip(tooltip, {direction: "auto", offset: [0, -3], className: "map-reception-tooltip", opacity: 1});
          marker.on("click", () => showFrames(entry));
          marker.on("keypress", event => {
            if (event.originalEvent.key === "Enter") showFrames(entry);
          });
        }
        markers.set(key, entry);
      }
      const entry = markers.get(key);
      entry.frameId = kind === "ground" ? row.id : row.frame_id;
      if (entry.hoverTitle && entry.title !== item.title) {
        entry.hoverTitle.textContent = item.title;
        entry.marker.getElement().setAttribute("aria-label", item.title);
      }
      if (entry.hoverReception && entry.reception !== item.reception) {
        entry.hoverReception.textContent = item.reception;
        if (entry.marker.isTooltipOpen()) entry.marker.getTooltip().update();
      }
      entry.title = item.title;
      entry.detail = item.detail;
      entry.reception = item.reception;
      if (kind === "ground" && entry.heard !== item.heard) {
        entry.heard = item.heard;
        entry.marker.getElement().classList.toggle("unheard", !item.heard);
        entry.marker.setZIndexOffset(item.heard ? 300 : 150);
      }
      if (!entry.position || entry.position.some((value, index) => value !== position[index])) {
        entry.position = position;
        entry.marker.setLatLng(position);
      }
      entry.marker.setOpacity(item.opacity ?? 1);
    }
    for (const [key, entry] of markers) {
      if (!live.has(key)) {
        entry.marker.remove();
        markers.delete(key);
      }
    }
    if (selected && frameWindow.open) {
      selected = markers.get(selected.key) ?? selected;
      updateFrameHeading();
      if (frameHours !== data.meta.window_hours) void loadFrames(selected, data.meta.window_hours);
    }
    redrawPaths();
    document.getElementById("map-aircraft-count").textContent = `${aircraft.length} aircraft with positions`;
    document.getElementById("map-station-count").textContent = `${stations.length} ground stations shown · ${heardCount} heard here`;
  }
  return {update};
})();
