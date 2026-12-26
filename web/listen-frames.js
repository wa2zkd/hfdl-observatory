"use strict";

const hfdlReading = new Intl.NumberFormat("en-US", {useGrouping: false, minimumFractionDigits: 1, maximumFractionDigits: 3});
const hfdlFieldLabels = {
  ac_info: "Aircraft information", acars: "ACARS", ack: "ACK", blk_id: "Block ID", crc_ok: "CRC valid",
  dst: "Destination", flight_id: "Flight ID", freqs: "Frequencies in use", gs: "Ground station",
  gs_status: "Ground station status", icao: "ICAO", iso: "ISO 8208", msg_num: "Message number",
  msg_num_seq: "Message sequence", msg_text: "Message text", pos: "Position", reg: "Registration",
  regnr: "Registration", rls: "RLS", spdu_version: "Squitter version", systable_version: "System table version",
  utc_sync: "UTC sync", utc_time: "UTC time",
};

function hfdlLabel(key) {
  return hfdlFieldLabels[key] || key.replace(/[_-]/g, " ").replace(/^./, letter => letter.toUpperCase());
}

function hfdlActor(actor, lines, indent, label) {
  const info = actor.ac_info;
  const identity = actor.name ?? actor.id ?? "Unknown";
  lines.push(`${indent}${label}: ${identity}${info?.icao ? ` (${info.icao})` : ""}`);
  if (info) hfdlFields(info, lines, indent + "  ", ["icao"]);
}

function hfdlFields(fields, lines, indent, skip = []) {
  for (const [key, value] of Object.entries(fields)) {
    if (value == null || value === "" || skip.includes(key)) continue;
    const label = hfdlLabel(key);
    if (key === "err") {
      if (value) lines.push(`${indent}Decode error`);
    } else if ((key === "src" || key === "dst") && (value.type === "Ground station" || value.type === "Aircraft")) {
      const endpoint = key === "src" ? "Src" : "Dst";
      hfdlActor(value, lines, indent, `${endpoint} ${value.type === "Aircraft" ? "AC" : "GS"}`);
    } else if (key === "gs" && value.type === "Ground station") {
      hfdlActor(value, lines, indent, "ID");
    } else if (key === "type" && value.name) {
      lines.push(`${indent}Type: ${value.name}`);
    } else if (key === "msg_text" && typeof value === "string") {
      lines.push(`${indent}${label}:`);
      for (const line of value.split(/\r\n|\r|\n/)) lines.push(`${indent}  ${line}`);
    } else if (Array.isArray(value)) {
      if (!value.length) continue;
      if (value.every(entry => entry !== null && typeof entry !== "object")) {
        lines.push(`${indent}${label}: ${value.join(", ")}`);
      } else if (value.every(entry => entry && Number.isFinite(entry.freq ?? entry.id) && Object.keys(entry).every(field => field === "id" || field === "freq"))) {
        const readings = value.map(entry => Number.isFinite(entry.freq) ? `${hfdlReading.format(entry.freq)} kHz` : `slot ${entry.id}`);
        lines.push(`${indent}${label}: ${readings.join(", ")}`);
      } else {
        lines.push(`${indent}${label}:`);
        for (const entry of value) {
          if (entry && typeof entry === "object") hfdlFields(entry, lines, indent + "  ");
          else if (entry != null) lines.push(`${indent}  ${entry}`);
        }
      }
    } else if (typeof value === "object") {
      lines.push(`${indent}${label}:`);
      hfdlFields(value, lines, indent + "  ");
    } else {
      lines.push(`${indent}${label}: ${value}`);
    }
  }
}

function formatHfdlSquitter(spdu, lines) {
  if (spdu.err) {
    lines.push("-- Unparseable PDU (CRC check failed)");
    return;
  }
  lines.push("Uplink SPDU:");
  if (spdu.src) hfdlActor(spdu.src, lines, "  ", "Src GS");
  const flags = [
    Number.isFinite(spdu.spdu_version) ? `ver: ${spdu.spdu_version}` : null,
    typeof spdu.rls === "boolean" ? `rls: ${Number(spdu.rls)}` : null,
    typeof spdu.iso === "boolean" ? `iso: ${Number(spdu.iso)}` : null,
  ].filter(Boolean);
  if (flags.length) lines.push(`  Squitter: ${flags.join(" ")}`);
  if (spdu.change_note) lines.push(`    Change note: ${spdu.change_note}`);
  if (Number.isFinite(spdu.frame_index) && Number.isFinite(spdu.frame_offset)) {
    lines.push(`    TDMA Frame: index: ${spdu.frame_index} offset: ${spdu.frame_offset}`);
  }
  hfdlFields(spdu, lines, "    ", ["err", "src", "spdu_version", "rls", "iso", "change_note", "frame_index", "frame_offset"]);
}

function formatHfdlTranscript(row, frequency) {
  let decoded;
  try { decoded = JSON.parse(row.raw_json); } catch { /* Saved metadata can still provide a header. */ }
  const hfdl = decoded?.hfdl ?? decoded;
  const time = new Date(row.ts * 1000);
  const timestamp = Number.isNaN(time.valueOf()) ? "Time unknown" : `${time.toISOString().slice(0, 19).replace("T", " ")} UTC`;
  const reading = (value, unit) => Number.isFinite(value) ? `${value.toFixed(1)} ${unit}` : null;
  const signal = hfdl?.sig_level;
  const noise = hfdl?.noise_level;
  const header = [
    timestamp,
    `${hfdlReading.format(Number(frequency))} kHz`,
    reading(row.freq_skew, "Hz"),
    Number.isFinite(signal) && Number.isFinite(noise) ? `${signal.toFixed(1)}/${noise.toFixed(1)} dBFS` : null,
    reading(row.snr, "dB"),
    Number.isFinite(hfdl?.bit_rate) ? `${hfdl.bit_rate} bps` : null,
    hfdl?.slot,
  ];
  const lines = [header.filter(Boolean).map(value => `[${value}]`).join(" ")];
  const spdu = hfdl?.spdu ?? decoded?.spdu;
  const lpdu = hfdl?.lpdu ?? decoded?.lpdu;
  const direction = row.direction === "uplink" ? "Uplink" : row.direction === "downlink" ? "Downlink" : "";

  if (spdu) {
    formatHfdlSquitter(spdu, lines);
  } else if (lpdu?.err) {
    lines.push(`-- Unparseable LPDU${lpdu.crc_ok === false ? " (CRC check failed)" : ""}`);
  } else if (lpdu) {
    lines.push(`${direction ? direction + " " : ""}LPDU:`);
    hfdlFields(lpdu, lines, "  ", ["hfnpdu", "acars"]);
  } else {
    lines.push(`${direction ? direction + " " : ""}${row.msg_type || "HFDL frame"}:`);
  }

  const hfnpdu = lpdu?.hfnpdu ?? hfdl?.hfnpdu ?? decoded?.hfnpdu;
  const acars = hfnpdu?.acars ?? lpdu?.acars ?? hfdl?.acars ?? decoded?.acars;
  if (hfnpdu) {
    lines.push(`  ${hfnpdu.type?.name || "HFNPDU"}:`);
    hfdlFields(hfnpdu, lines, "    ", ["type", "acars"]);
  }
  if (acars) {
    lines.push("    ACARS:");
    hfdlFields(acars, lines, "      ");
  }
  if (!lpdu && !spdu && !hfnpdu && !acars && hfdl) {
    hfdlFields(hfdl, lines, "  ", ["t", "freq", "freq_skew", "sig_level", "noise_level", "bit_rate", "slot"]);
  }
  return lines.join("\n");
}

(() => {
  const find = id => document.getElementById(id);
  const panel = find("listen-frames");
  const frequency = find("listen-frames-frequency");
  const status = find("listen-frames-status");
  const transcript = find("listen-transcript");
  const save = find("listen-transcript-save");
  const clear = find("listen-transcript-clear");
  const json = find("listen-transcript-json");
  const dialog = find("listen-transcript-window");
  const frames = [];
  let session = null;
  let rawMode = false;

  function textOf(records) {
    return records.map(record => rawMode ? record.json : record.text).join("");
  }

  function showTranscript(discarded = [], jumpToEnd = false) {
    const {selectionStart, selectionEnd, selectionDirection, scrollTop} = transcript;
    const atEnd = transcript.scrollHeight - scrollTop - transcript.clientHeight < 6;
    const selecting = document.activeElement === transcript && selectionStart !== selectionEnd;
    const next = textOf(frames);
    if (transcript.value !== next) transcript.value = next;
    if (selecting && !jumpToEnd) {
      const removed = textOf(discarded).length;
      transcript.setSelectionRange(Math.max(0, selectionStart - removed), Math.max(0, selectionEnd - removed), selectionDirection);
    }
    transcript.scrollTop = jumpToEnd || (atEnd && !selecting) ? transcript.scrollHeight : scrollTop;
    save.disabled = clear.disabled = !transcript.value;
  }

  function append(batch, channel) {
    if (!batch.length) return;
    for (const row of [...batch].reverse()) {
      frames.push({text: formatHfdlTranscript(row, channel) + "\n\n", json: row.raw_json ? row.raw_json + "\n" : ""});
    }
    const discarded = frames.splice(0, Math.max(0, frames.length - 80));
    showTranscript(discarded);
  }

  async function poll(active) {
    const query = new URLSearchParams({freq: active.frequency});
    if (active.cursor !== null) query.set("after", active.cursor);
    const request = new AbortController();
    active.request = request;
    const timeout = setTimeout(() => request.abort(), 6000);
    let delay = 2000;
    try {
      const response = await fetch(`/api/listen/frames?${query}`, {signal: request.signal, mode: "same-origin"});
      const data = await response.json();
      if (!response.ok) throw new Error(data.error);
      if (session !== active) return;
      append(data.frames, active.frequency);
      active.cursor = data.cursor;
      status.textContent = frames.length ? "Receiving decoded frames" : "Waiting for decoded frames…";
      if (data.more) delay = 250;
    } catch {
      if (session === active) status.textContent = "Decoded data unavailable. Retrying…";
    } finally {
      clearTimeout(timeout);
      if (session === active) active.timer = setTimeout(() => void poll(active), delay);
    }
  }

  function enlarge() {
    if (dialog.open || !session) return;
    const {scrollTop} = transcript;
    const atEnd = transcript.scrollHeight - scrollTop - transcript.clientHeight < 6;
    find("listen-transcript-title").textContent = `HFDL Decoder · ${frequency.textContent}`;
    find("listen-transcript-expanded").append(transcript);
    dialog.show();
    transcript.scrollTop = atEnd ? transcript.scrollHeight : scrollTop;
  }

  find("listen-transcript-expand").addEventListener("click", enlarge);
  transcript.addEventListener("keydown", event => {
    if (event.key === "Enter" && !dialog.open) {
      event.preventDefault();
      enlarge();
    }
  });
  dialog.addEventListener("keydown", event => {
    if (event.key === "Escape") dialog.close();
  });
  dialog.addEventListener("close", () => {
    const atEnd = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 6;
    find("listen-transcript-home").append(transcript);
    if (atEnd) transcript.scrollTop = transcript.scrollHeight;
  });

  json.addEventListener("click", () => {
    rawMode = !rawMode;
    json.setAttribute("aria-pressed", String(rawMode));
    transcript.setAttribute("aria-label", rawMode ? "Decoded HFDL JSON" : "Decoded HFDL text");
    save.textContent = rawMode ? "Save JSON" : "Save Text";
    showTranscript([], true);
  });
  clear.addEventListener("click", () => {
    frames.length = 0;
    showTranscript();
  });
  save.addEventListener("click", () => {
    if (!transcript.value || !session) return;
    const blob = new Blob([transcript.value], {type: "text/plain;charset=utf-8"});
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `hfdl-${session.frequency}kHz-${new Date().toISOString().slice(0, 19).replace(/:/g, "-")}Z.${rawMode ? "jsonl" : "txt"}`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });

  document.addEventListener("hfdl-audio-change", () => {
    const channel = HfdlListen.activeFrequency();
    if (channel === session?.frequency) return;
    if (session) {
      session.request?.abort();
      clearTimeout(session.timer);
    }
    session = null;
    frames.length = 0;
    showTranscript([], true);
    panel.hidden = !channel;
    if (!channel) {
      if (dialog.open) dialog.close();
      return;
    }
    frequency.textContent = `${Number(channel).toFixed(3)} kHz`;
    status.textContent = "Loading recent frames…";
    session = {frequency: channel, cursor: null};
    void poll(session);
  });
})();
