"use strict";

const HfdlStations = (() => {
  const usePublic = document.getElementById("station-public");
  const publicStatus = document.getElementById("station-public-status");
  const stationFilter = document.getElementById("station-filter");
  const evidenceFilter = document.getElementById("station-evidence");
  const tbody = document.getElementById("station-frequency-body");
  let summary, snapshot, request, stationOptions = "";

  function channelRows() {
    const names = new Map(summary.stations.map(station => [station.id, station.name]));
    for (const station of snapshot?.reports || []) {
      if (!names.has(station.station_id) && station.name) names.set(station.station_id, station.name);
    }
    const rows = new Map();
    function entry(station, frequency) {
      const key = `${station}/${frequency}`;
      if (!rows.has(key)) rows.set(key, {
        key, station, frequency, name: names.get(station) || `Ground station ${station}`,
      });
      return rows.get(key);
    }
    for (const heard of summary.station_activity.heard) entry(heard.station_id, heard.freq_khz).heard = heard;
    for (const report of summary.station_activity.reports) {
      for (const frequency of report.frequencies) {
        entry(report.station_id, frequency).local = {
          ...report, reporter: names.get(report.reporter_id) || `station ${report.reporter_id}`,
        };
      }
    }
    const now = Date.now() / 1000;
    for (const report of snapshot?.reports || []) {
      for (const frequency of report.frequencies) {
        entry(report.station_id, frequency).public = {
          ...report, stale: now - report.ts > summary.station_activity.report_ttl,
        };
      }
    }
    return [...rows.values()];
  }

  function reportCells(row) {
    const notes = [];
    if (row.local) {
      const direct = row.local.reporter_id === row.station;
      const source = direct ? "Station beacon" : "Relayed by beacon";
      const description = direct ? source : `Relayed by ${row.local.reporter}`;
      notes.push(`<span class="station-evidence local" title="${esc(description)} · ${esc(utc(row.local.ts, true))} UTC">${source} <small>${ago(row.local.ts)}</small></span>`);
    }
    if (row.public) {
      notes.push(`<span class="station-evidence public ${row.public.stale ? "is-stale" : ""}" title="hfdl.observer · ${esc(utc(row.public.ts, true))} UTC">${row.public.stale ? "Public · stale" : "Public"} <small>${ago(row.public.ts)}</small></span>`);
    }
    return notes.length ? `<div class="station-evidence-list">${notes.join("")}</div>` : '<span class="station-muted">—</span>';
  }

  function render() {
    if (!summary) return;
    const rows = channelRows();
    const stationList = [...new Map(rows.map(row => [row.station, row.name]))]
      .sort((a, b) => a[1].localeCompare(b[1]));
    const options = JSON.stringify(stationList);
    if (options !== stationOptions) {
      const previous = stationFilter.value;
      stationFilter.replaceChildren(new Option("All stations", ""),
        ...stationList.map(([id, name]) => new Option(name, id)));
      if (stationList.some(([id]) => String(id) === previous)) stationFilter.value = previous;
      stationOptions = options;
    }

    const selected = stationFilter.value;
    const evidence = evidenceFilter.value;
    const fresh = row => Boolean(row.local || (row.public && !row.public.stale));
    const visible = rows.filter(row => (!selected || Number(selected) === row.station) &&
      (evidence !== "heard" || row.heard) && (evidence !== "reported" || fresh(row)));
    visible.sort((a, b) => (b.heard?.last_ts ?? 0) - (a.heard?.last_ts ?? 0) ||
      Number(fresh(b)) - Number(fresh(a)) || a.name.localeCompare(b.name) || a.frequency - b.frequency);

    const heardCount = visible.filter(row => row.heard).length;
    const reportedCount = visible.filter(fresh).length;
    document.getElementById("station-count").textContent =
      `${fmt.format(heardCount)} heard here · ${fmt.format(reportedCount)} reported active`;
    const audio = new Set(summary.listen_channels);
    const playing = HfdlListen.activeFrequency();
    const focused = tbody.contains(document.activeElement) ? document.activeElement.dataset.stationChannel : null;
    tbody.innerHTML = visible.length ? visible.map(row => {
      const {name, station, frequency, heard} = row;
      const khz = `${fmt.format(frequency)} kHz`;
      const snr = heard?.last_snr;
      const listening = String(frequency) === playing;
      const label = listening ? "Stop" : "Listen";
      const action = audio.has(frequency) ?
        `<button type="button" class="button station-listen ${listening ? "is-playing" : ""}"
          data-station-channel="${row.key}" data-frequency="${frequency}"
          aria-label="${label} on ${khz}, ${esc(name)}">${label}</button>` :
        '<span class="station-muted">—</span>';
      return `<tr>
        <th scope="row">${esc(name)}<small>GS ${station}</small></th>
        <td class="mono">${khz}</td>
        <td>${reportCells(row)}</td>
        <td>${heard ? `<span class="station-heard">${ago(heard.last_ts)}</span><small title="${esc(utc(heard.last_ts, true))} UTC">${fmt.format(heard.frames)} uplinks</small>` : '<span class="station-muted">—</span>'}</td>
        <td class="mono ${snrClass(snr)}" title="${heard?.peak_snr == null ? "" : `Window peak ${heard.peak_snr.toFixed(1)} dB`}">${snr == null ? "—" : `${snr.toFixed(1)} dB`}</td>
        <td>${action}</td>
      </tr>`;
    }).join("") : '<tr><td colspan="6" class="empty-state">No station frequencies match this view.</td></tr>';
    if (focused) tbody.querySelector(`[data-station-channel="${focused}"]`)?.focus({preventScroll: true});
  }

  async function refreshPublic() {
    if (!usePublic.checked || usePublic.disabled || request) return;
    const active = new AbortController();
    request = active;
    if (!snapshot) publicStatus.textContent = "Loading hfdl.observer…";
    try {
      const reply = await fetch("/api/station-feed", {signal: active.signal, cache: "no-store", mode: "same-origin"});
      if (!reply.ok) throw new Error("Public feed unavailable");
      const data = await reply.json();
      if (request !== active || !usePublic.checked) return;
      snapshot = data;
      const newest = Math.max(0, ...data.reports.map(row => row.ts));
      const isStale = newest && Date.now() / 1000 - newest > summary.station_activity.report_ttl;
      publicStatus.textContent = data.status !== "ok" ?
        `hfdl.observer unavailable${data.reports.length ? " · showing cached reports" : ""}` :
        `hfdl.observer · newest report ${ago(newest)}${isStale ? " (stale)" : ""}`;
      render();
    } catch (error) {
      if (request === active) publicStatus.textContent = "Public feed unavailable. Local activity is still shown.";
    } finally {
      if (request === active) request = null;
    }
  }

  function disablePublic(message) {
    request?.abort();
    request = null;
    snapshot = null;
    publicStatus.textContent = message;
  }

  usePublic.addEventListener("change", () => {
    if (usePublic.checked) void refreshPublic();
    else {
      disablePublic("Public feed off");
      render();
    }
  });
  setInterval(refreshPublic, 120000);
  stationFilter.addEventListener("change", render);
  evidenceFilter.addEventListener("change", render);
  document.addEventListener("hfdl-audio-change", render);
  tbody.addEventListener("click", event => {
    const button = event.target.closest("[data-station-channel]");
    if (button) HfdlListen.toggle(button.dataset.frequency);
  });

  function update(data) {
    summary = data;
    const allowed = Boolean(data.station_activity.public_allowed);
    usePublic.disabled = !allowed;
    if (!allowed) {
      usePublic.checked = false;
      disablePublic(data.meta.sample_data ? "Sample data" : "Public feed disabled on this receiver");
    } else if (!usePublic.checked) {
      publicStatus.textContent = "Public feed off";
    }
    render();
  }

  return {update};
})();
