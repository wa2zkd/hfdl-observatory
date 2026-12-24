"use strict";

const $ = (id) => document.getElementById(id);
const fmt = new Intl.NumberFormat("en-US");
let currentHours = 24;
let lastData = null;

function esc(value) {
  return String(value ?? "—").replace(/[&<>'"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","'":"&#39;",'"':"&quot;"}[c]));
}
function ago(ts) {
  if (!ts) return "never";
  const seconds = Math.max(0, Date.now()/1000 - ts);
  if (seconds < 5) return "now";
  if (seconds < 60) return `${Math.floor(seconds)}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds/60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds/3600)}h ago`;
  return `${Math.floor(seconds/86400)}d ago`;
}
function utc(ts, withDate=false) {
  if (!ts) return "—";
  const d = new Date(ts*1000);
  const time = d.toISOString().slice(11,19);
  return withDate ? `${d.toISOString().slice(5,10)} ${time}` : time;
}
function snrClass(value) { return value >= 12 ? "snr-good" : value >= 4 ? "snr-fair" : "snr-weak"; }
function identity(row) { return row.flight_id || row.registration || row.icao || (row.aircraft_id != null ? `AC ${row.aircraft_id}` : "Unidentified"); }
function bandOf(freq) { return freq < 4000 ? "3 MHz" : freq < 5000 ? "4 MHz" : freq < 6000 ? "5 MHz" : freq < 7000 ? "6 MHz" : freq < 9000 ? "8 MHz" : freq < 11000 ? "10 MHz" : freq < 12000 ? "11 MHz" : freq < 14000 ? "13 MHz" : freq < 16000 ? "15 MHz" : freq < 20000 ? "17 MHz" : "21 MHz"; }

function updateClock() { $("utc-clock").textContent = new Date().toISOString().slice(11,19); }

function renderStatus(data) {
  const meta = data.meta, banner = $("source-banner");
  banner.className = `source-banner ${meta.source_state}`;
  const labels = {live:"LIVE DECODER",sample:"SAMPLE DATA — NOT LIVE RECEPTION",stale:"DECODER STALE",waiting:"WAITING FOR DECODER"};
  $("source-label").textContent = labels[meta.source_state] || meta.source_state.toUpperCase();
  const detail = meta.collector_error || (meta.source_age_seconds == null ? `Following ${meta.decoder_log}` : `Last frame ${ago(data.overview.last_ts)} · ${meta.decoder_log}`);
  $("source-detail").textContent = detail;
  $("footer-version").textContent = `v${meta.app_version} · generated ${utc(meta.generated_at)} UTC`;
}

function renderMetrics(data) {
  const o = data.overview;
  $("metric-frames").textContent = fmt.format(o.frames || 0);
  $("metric-rate").textContent = `${currentHours}h selected window`;
  $("metric-frequencies").textContent = o.active_freqs || 0;
  $("metric-channel-total").textContent = `of ${data.frequencies.length} monitored`;
  $("metric-aircraft").textContent = o.active_aircraft || 0;
  $("metric-aircraft-total").textContent = `${o.aircraft || 0} unique in window`;
  $("metric-stations").textContent = o.ground_stations || 0;
  $("metric-last").textContent = ago(o.last_ts);
  $("receiver-name").textContent = data.receiver.name;
  $("site-label").textContent = `${data.receiver.name} · HF DATA LINK`;
}

function renderSpectrum(frequencies) {
  const groups = new Map();
  frequencies.forEach(f => { const band=bandOf(f.freq_khz); if(!groups.has(band)) groups.set(band,[]); groups.get(band).push(f); });
  const max = Math.max(1, ...frequencies.map(f => f.frames || 0));
  $("spectrum").innerHTML = [...groups].map(([band, items]) => {
    const bars = items.map(f => {
      const activity = Math.sqrt((f.frames || 0) / max);
      const height = f.frames ? 14 + activity * 142 : 5;
      const strength = !f.frames ? "" : f.avg_snr >= 12 ? "strong" : f.avg_snr >= 4 ? "fair" : "weak";
      const tip = `${f.freq_khz} kHz|${fmt.format(f.frames || 0)} frames|SNR ${f.avg_snr == null ? "—" : f.avg_snr+" dB"}|Offset ${f.avg_offset == null ? "—" : f.avg_offset+" Hz"}|Last ${ago(f.last_ts)}`;
      return `<button class="channel ${f.frames?"active":""} ${strength}" style="height:${height}px" data-tip="${esc(tip)}" aria-label="${esc(tip.replaceAll("|",", "))}"></button>`;
    }).join("");
    return `<div class="band">${bars}<div class="band-label">${esc(band)}</div></div>`;
  }).join("");
  bindTooltips();
}

function renderHistory(rows) {
  if (!rows.length) { $("history-chart").innerHTML = `<div class="empty-state">No history in this window</div>`; return; }
  const W=1200,H=200,p={l:45,r:14,t:12,b:28}, max=Math.max(1,...rows.map(r=>r.frames));
  const x=i=>p.l+i*(W-p.l-p.r)/Math.max(1,rows.length-1), y=v=>H-p.b-v/max*(H-p.t-p.b);
  const points=rows.map((r,i)=>`${x(i)},${y(r.frames)}`).join(" ");
  const area=`${p.l},${H-p.b} ${points} ${x(rows.length-1)},${H-p.b}`;
  const grid=[0,.25,.5,.75,1].map(v=>`<line class="axis-line" x1="${p.l}" y1="${y(max*v)}" x2="${W-p.r}" y2="${y(max*v)}"/><text class="axis-text" x="4" y="${y(max*v)+4}">${Math.round(max*v)}</text>`).join("");
  const labels=[0,Math.floor((rows.length-1)/2),rows.length-1].map(i=>`<text class="axis-text" text-anchor="${i===0?"start":i===rows.length-1?"end":"middle"}" x="${x(i)}" y="${H-5}">${utc(rows[i].bucket).slice(0,5)}</text>`).join("");
  $("history-chart").innerHTML=`<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="Frame history"><defs><linearGradient id="areaFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#43e8d8" stop-opacity=".28"/><stop offset="1" stop-color="#43e8d8" stop-opacity=".01"/></linearGradient></defs>${grid}<polygon class="history-area" points="${area}"/><polyline class="history-line" points="${points}"/>${labels}</svg>`;
}

function renderGround(rows) {
  if(!rows.length){$("ground-stations").className="ground-list empty-state";$("ground-stations").textContent="No station activity yet";return}
  $("ground-stations").className="ground-list";
  $("ground-stations").innerHTML=rows.map(s=>`<div class="ground-row"><div class="ground-top"><div><div class="ground-name">${esc(s.station_name)}</div><div class="ground-meta">GS ${s.station_id} · ${s.frequencies} freq · ${s.range_km?fmt.format(s.range_km)+" km":"range —"} · ${ago(s.last_ts)}</div></div><div class="ground-count">${fmt.format(s.frames)}</div></div><div class="snr-track"><div class="snr-fill" style="width:${Math.max(3,Math.min(100,(s.avg_snr||0)*4))}%"></div></div></div>`).join("");
}

function renderAircraft(rows) {
  $("aircraft-body").innerHTML=rows.length?rows.map(a=>`<tr><td class="mono">${ago(a.ts)}</td><td class="identity"><strong>${esc(identity(a))}</strong><small>${esc(a.icao || (a.aircraft_id!=null?`AC ${a.aircraft_id}`:"no ICAO"))}</small></td><td class="mono">${a.freq_khz} kHz</td><td>${esc(a.station_name || (a.station_id?`GS ${a.station_id}`:"—"))}</td><td class="mono ${snrClass(a.snr)}">${a.snr==null?"—":a.snr.toFixed(1)+" dB"}</td><td class="mono">${a.range_km?fmt.format(a.range_km)+" km":"—"}</td></tr>`).join(""):`<tr><td colspan="6" class="empty-state">No aircraft IDs yet</td></tr>`;
}

function renderHealth(rows) {
  const active=rows.filter(r=>r.frames).sort((a,b)=>b.frames-a.frames).slice(0,18);
  $("health-body").innerHTML=active.length?active.map(r=>`<tr><td class="mono">${r.freq_khz}</td><td class="mono">${fmt.format(r.frames)}</td><td class="mono">${r.avg_signal==null?"—":r.avg_signal.toFixed(1)}</td><td class="mono">${r.avg_noise==null?"—":r.avg_noise.toFixed(1)}</td><td class="mono ${snrClass(r.avg_snr)}">${r.avg_snr==null?"—":r.avg_snr.toFixed(1)}</td><td class="mono">${r.avg_offset==null?"—":`${r.avg_offset>0?"+":""}${r.avg_offset.toFixed(1)} Hz`}</td></tr>`).join(""):`<tr><td colspan="6" class="empty-state">Waiting for frames</td></tr>`;
}

function renderFeed(rows) {
  $("feed-body").innerHTML=rows.length?rows.map(r=>`<tr><td class="mono">${utc(r.ts)}</td><td><span class="direction">${esc(r.direction)}</span></td><td>${esc(r.msg_type)}</td><td class="identity"><strong>${esc(identity(r))}</strong><small>${esc(r.station_name || (r.station_id?`GS ${r.station_id}`:"—"))}</small></td><td class="mono">${r.freq_khz}</td><td class="mono ${snrClass(r.snr)}">${r.snr==null?"—":r.snr.toFixed(1)}</td><td class="mono">${r.freq_skew==null?"—":`${r.freq_skew>0?"+":""}${r.freq_skew.toFixed(1)} Hz`}</td></tr>`).join(""):`<tr><td colspan="7" class="empty-state">Waiting for decoder data</td></tr>`;
}

function bindTooltips() {
  const tip=$("tooltip");
  document.querySelectorAll("[data-tip]").forEach(el=>{
    el.addEventListener("pointerenter",()=>{const p=el.dataset.tip.split("|");tip.innerHTML=`<strong>${esc(p[0])}</strong><br>${p.slice(1).map(esc).join("<br>")}`;tip.style.display="block"});
    el.addEventListener("pointermove",e=>{tip.style.left=`${Math.min(innerWidth-280,e.clientX+14)}px`;tip.style.top=`${Math.min(innerHeight-150,e.clientY+14)}px`});
    el.addEventListener("pointerleave",()=>tip.style.display="none");
  });
}

function render(data){lastData=data;renderStatus(data);renderMetrics(data);renderSpectrum(data.frequencies);renderHistory(data.history);HfdlMap.update(data);HfdlListen.update(data);HfdlStations.update(data);renderGround(data.ground_stations);renderAircraft(data.aircraft);renderHealth(data.frequencies);renderFeed(data.events)}
async function refresh(){try{const response=await fetch(`/api/summary?hours=${currentHours}`,{cache:"no-store"});if(!response.ok)throw new Error(`HTTP ${response.status}`);render(await response.json());$("refresh-note").textContent=`updated ${new Date().toISOString().slice(11,19)} UTC`}catch(error){const b=$("source-banner");b.className="source-banner stale";$("source-label").textContent="DASHBOARD OFFLINE";$("source-detail").textContent=error.message}}

$("window-hours").addEventListener("change",e=>{currentHours=Number(e.target.value);$("export-link").href=`/api/export.csv?hours=${currentHours}`;refresh()});
updateClock();setInterval(updateClock,1000);refresh();setInterval(refresh,5000);
