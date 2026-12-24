"use strict";

const HfdlListen = (() => {
  const select = document.getElementById("listen-frequency");
  const button = document.getElementById("listen-button");
  const label = document.getElementById("listen-button-label");
  const status = document.getElementById("listen-status");
  const volume = document.getElementById("listen-volume");
  let session = null;
  let channels = [];
  let availability = "";

  function paint(message = availability) {
    button.disabled = !select.value;
    button.classList.toggle("is-playing", Boolean(session));
    label.textContent = session ? "Stop" : "Listen";
    status.textContent = message;
  }

  function stop(message) {
    const old = session;
    session = null;
    if (old) {
      old.abort.abort();
      old.gain.disconnect();
      void old.context.close().catch(() => {});
      document.dispatchEvent(new Event("hfdl-audio-change"));
    }
    paint(message);
  }

  async function listen() {
    const frequency = select.value;
    const Audio = window.AudioContext || window.webkitAudioContext;
    if (!Audio || !window.ReadableStream) {
      paint("This browser does not support live channel audio.");
      return;
    }
    const context = new Audio({latencyHint: "interactive"});
    const gain = context.createGain();
    gain.gain.value = Number(volume.value) / 100;
    gain.connect(context.destination);
    const active = {context, gain, frequency, abort: new AbortController()};
    session = active;
    document.dispatchEvent(new Event("hfdl-audio-change"));
    paint(`Connecting to ${frequency} kHz…`);

    try {
      await context.resume();
      const response = await fetch(`/api/listen?freq=${encodeURIComponent(frequency)}`, {
        signal: active.abort.signal, cache: "no-store", mode: "same-origin",
      });
      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.error || "The receiver did not open this channel.");
      }
      const sampleRate = Number(response.headers.get("X-PCM-Sample-Rate"));
      if (sampleRate !== 12000 || !response.body) throw new Error("Unexpected receiver audio format.");
      const reader = response.body.getReader();
      const block = new Uint8Array(sampleRate / 5); // 100 ms of signed 16-bit mono PCM
      const pcm = new DataView(block.buffer);
      let used = 0, next = null;

      while (session === active) {
        const {value, done} = await reader.read();
        if (done || session !== active) break;
        for (let offset = 0; offset < value.length;) {
          const count = Math.min(block.length - used, value.length - offset);
          block.set(value.subarray(offset, offset + count), used);
          used += count;
          offset += count;
          if (used < block.length) continue;
          used = 0;
          const now = context.currentTime;
          if (next === null) paint(`Live audio · ${frequency} kHz USB`);
          // Keep a short jitter buffer and discard backlog if the tab falls behind.
          if (next === null || next < now) next = now + 0.18;
          if (next > now + 0.65) continue;
          const buffer = context.createBuffer(1, block.length / 2, sampleRate);
          const samples = buffer.getChannelData(0);
          for (let i = 0; i < samples.length; i++) samples[i] = pcm.getInt16(i * 2, true) / 32768;
          const node = context.createBufferSource();
          node.buffer = buffer;
          node.connect(gain);
          node.start(next);
          next += buffer.duration;
        }
      }
      if (session === active) stop("Audio stream ended. Press Listen to reconnect.");
    } catch (error) {
      if (session === active) stop(error.message || "Could not play receiver audio.");
    }
  }

  function toggle(frequency) {
    const value = String(frequency);
    if (!channels.includes(value)) return;
    if (session?.frequency === value) {
      stop();
      return;
    }
    if (session) stop();
    select.value = value;
    void listen().catch(error => stop(error.message));
  }
  button.addEventListener("click", () => toggle(select.value));
  select.addEventListener("change", () => stop());
  volume.addEventListener("input", () => {
    if (session) session.gain.gain.setTargetAtTime(Number(volume.value) / 100, session.context.currentTime, 0.03);
  });
  document.getElementById("spectrum").addEventListener("click", event => {
    const channel = event.target.closest("[data-frequency]");
    if (!channel || !channels.includes(channel.dataset.frequency)) return;
    if (select.value !== channel.dataset.frequency) {
      select.value = channel.dataset.frequency;
      stop();
    }
    button.focus();
  });
  window.addEventListener("pagehide", () => { if (session) stop(); });

  function update(data) {
    const available = (data.listen_channels || []).map(String);
    const message = available.length ? "Digital bursts and channel noise" :
      data.meta.sample_data ? "Audio is disabled in the sample preview." : "Channel audio is unavailable.";
    if (channels.join(",") === available.join(",") && availability === message) return;
    const previous = select.value;
    channels = available;
    availability = message;
    const strongest = data.frequencies.filter(row => available.includes(String(row.freq_khz)))
      .reduce((best, row) => !best || row.frames > best.frames ? row : best, null);
    select.replaceChildren(...(available.length ?
      available.map(freq => new Option(`${fmt.format(Number(freq))} kHz`, freq)) :
      [new Option("No channels available", "")]));
    select.value = available.includes(previous) ? previous : String(strongest?.freq_khz ?? available[0] ?? "");
    select.disabled = !available.length;
    if (session && previous !== select.value) stop();
    if (!session) paint();
  }
  return {update, toggle, activeFrequency: () => session?.frequency ?? null};
})();
