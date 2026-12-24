"use strict";

const HfdlMap = (() => {
  const container = document.getElementById("world-map");
  const allPaths = document.getElementById("map-aircraft-paths");
  const world = [[-67, -180], [83, 180]];
  const markers = new Map();
  let map, paths, selected, origin, points = [], firstFit = false;
  let pathKey = "";

  function init() {
    if (!window.L) {
      container.textContent = "The map library could not load.";
      return false;
    }
    map = L.map(container, {
      crs: L.CRS.EPSG4326, minZoom: 0, maxZoom: 5.5, zoomSnap: 0.25, zoomDelta: 0.75,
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
    document.getElementById("map-fit").addEventListener("click", () => { firstFit = true; fit(); });
    document.getElementById("map-world").addEventListener("click", () => { firstFit = true; map.fitBounds(world); });
    allPaths.addEventListener("change", redrawPaths);
    return true;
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
    const visible = [...markers].filter(([id, item]) =>
      item.kind === "ground" || (item.kind === "aircraft" && (allPaths.checked || id === selected)));
    const key = JSON.stringify([origin, selected, visible.map(([id, item]) => [id, item.position])]);
    if (key === pathKey) return;
    pathKey = key;
    paths.clearLayers();
    if (!origin) return;
    for (const [id, item] of visible) {
      const ground = item.kind === "ground";
      const focused = id === selected;
      L.polyline(greatCircle(origin, item.position), {
        interactive: false, color: ground ? "#ffbd65" : "#53e1e1",
        weight: focused ? 2 : 1.15, opacity: focused ? 0.9 : ground ? 0.57 : 0.24,
        dashArray: ground ? "5 5" : null,
      }).addTo(paths);
    }
  }

  function update(data) {
    if (!map && !init()) return;
    const known = point => Number.isFinite(point.lat) && Number.isFinite(point.lon);
    const aircraft = data.aircraft.filter(known);
    const stations = data.ground_stations.filter(row => row.uplinks > 0 && known(row));
    origin = known(data.receiver) ? [data.receiver.lat, data.receiver.lon] : null;
    const range = row => row.range_km == null ? "" : ` · ${fmt.format(row.range_km)} km`;
    const entries = [...aircraft.map(row => ({
      key: `a/${row.icao || row.flight_id || `${row.station_id}/${row.aircraft_id}`}`,
      kind: "aircraft", row, title: identity(row),
      detail: `Position reported ${utc(row.position_ts, true)} UTC${range(row)}`,
      opacity: Date.now() / 1000 - row.position_ts < 3600 ? 1 : 0.61,
    })), ...stations.map(row => ({
      key: `g/${row.station_id}`, kind: "ground", row, title: row.station_name,
      detail: `${fmt.format(row.uplinks)} uplinks${range(row)}`,
    }))];
    if (origin) entries.push({key: "receiver", kind: "receiver", row: data.receiver,
      title: data.receiver.name, detail: "Receiving station"});

    points = [];
    const live = new Set();
    for (const item of entries) {
      const {key, kind, row} = item;
      if (live.has(key)) continue;
      live.add(key);
      const position = [row.lat, row.lon];
      points.push(position);
      if (!markers.has(key)) {
        const icon = L.divIcon({className: `map-pin ${kind}`, html: "<span></span>", iconSize: [20, 20]});
        const marker = L.marker(position, {icon, title: item.title, zIndexOffset: kind === "aircraft" ? 0 : 300})
          .addTo(map).bindPopup("");
        marker.on("popupopen", () => { selected = key; redrawPaths(); });
        marker.on("popupclose", () => { if (selected === key) { selected = null; redrawPaths(); } });
        markers.set(key, {marker, kind});
      }
      const entry = markers.get(key);
      const popup = `<strong>${esc(item.title)}</strong><br><span>${esc(item.detail)}</span>`;
      if (!entry.position || entry.position.some((value, index) => value !== position[index])) {
        entry.position = position;
        entry.marker.setLatLng(position);
      }
      if (entry.popup !== popup) {
        entry.popup = popup;
        entry.marker.setPopupContent(popup);
      }
      entry.marker.setOpacity(item.opacity ?? 1);
    }
    for (const [key, entry] of markers) {
      if (!live.has(key)) {
        entry.marker.remove();
        markers.delete(key);
      }
    }
    if (!firstFit && points.length > 1) {
      firstFit = true;
      fit(false);
    }
    redrawPaths();
    document.getElementById("map-aircraft-count").textContent = `${aircraft.length} aircraft with positions`;
    document.getElementById("map-station-count").textContent = `${stations.length} ground stations heard`;
  }
  return {update};
})();
