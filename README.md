# HFDL Observatory

HFDL Observatory is a self-hosted dashboard for High Frequency Data Link reception. It shows live frequency activity, aircraft IDs and counts, ground stations, signal-to-noise ratio, frequency offsets, last heard, and reception history. The interactive map uses your configured receiver location and works on the local network. The **Station frequencies** panel shows locally heard and reported active channels, with optional public reports and browser listening.

## Upgrade an existing installation

Open the repository folder as the same Linux user who installed the earlier version and rerun the same installer mode.

- USB decoder installation: `sh ./install-user.sh usb`
- Existing log installation: `sh ./install-user.sh log /var/log/hfdl.log` (use your actual log path)

The installer updates the dashboard and restarts its user service. Your existing `config.json`, SQLite history, address, and port carry over. If your earlier configuration does not have browser audio enabled, follow **Enable browser listening** below.

## 1. Get the source on the receiver

Use your normal Linux login. The host needs Python 3 and systemd. Clone the repository or download and extract the source from GitHub.

```sh
git clone https://github.com/wa2zkd/hfdl-observatory.git
cd hfdl-observatory
```

Choose **A** if dumphfdl already writes JSON lines. Choose **B** if radiod has a dedicated multicast group of 12 ksps mono USB PCM channels and you need a decoder. An existing wide-band I/Q setup can use **A** with its existing dumphfdl pipeline.

## 2A. Follow an existing dumphfdl log

Run the following with your actual log path. The service account needs read access to the log and its parent directories.

```sh
sh ./install-user.sh log /var/log/hfdl.log
```

The source should contain one dumphfdl JSON object per line. If you administer the decoder and need to add a JSON destination, the relevant dumphfdl option is:

```text
--output decoded:json:file:path=/var/log/hfdl.log
```

Continue to **3**. This option installs the dashboard service only. If the receiver also puts out compatible USB audio, you can enable Listen separately.

## 2B. Decode radiod USB multicast

This option uses the receiver's existing dedicated multicast group. With radiod TTL 0, run the dashboard and decoder on the same host as radiod. The adapter expects mono signed 16-bit PCM, USB, and 12,000 samples per second. It requires a recent ka9q `pcmrecord` supporting `--raw --flush --exec` and the `$k`, `$r`, `$c`, and `$f` substitutions.

Check whether the tools are present:

```sh
command -v pcmrecord
dumphfdl --version
```

If dumphfdl 1.7.0 already runs, you can use it. If it is missing or reports a shared-library error, build a private copy on this host. On Debian, Ubuntu, Mint, or Raspberry Pi OS, install the build dependencies and run:

```sh
sudo apt update
sudo apt install build-essential cmake git pkg-config libglib2.0-dev libconfig++-dev libliquid-dev libfftw3-dev zlib1g-dev libxml2-dev libjansson-dev
sh ./build-decoder.sh
```

The script builds [dumphfdl v1.7.0](https://github.com/szpajder/dumphfdl/releases/tag/v1.7.0) and [libacars v2.2.3](https://github.com/szpajder/libacars/releases/tag/v2.2.3) in a private directory. It uses the host's libraries and fetches the sources from GitHub. For other Linux distributions, use their equivalent development packages. If you already have a decoder and only need to compile the USB adapter, the C compiler and its development headers are sufficient.

Install the dashboard and USB adapter:

```sh
sh ./install-user.sh usb
```

For automatic import of the multicast name and channel list, you can instead supply the path to your existing radiod config and the section containing your channel list. The last argument is the section name without brackets:

```sh
sh ./install-user.sh usb /etc/radio/radiod@rx888-web.conf HFDL
```

The installer reads that file for initial settings. A fresh USB install enables browser audio and uses the imported multicast group and usable channel list. It installs only under your Linux login. The existing radiod process supplies the PCM.

## 3. Set your receiver name and location

Open the settings file on the receiver:

```sh
nano ~/.local/share/hfdl-dashboard/config.json
```

- Set `receiver.name` to your call sign or the label you want on the map.
- Set `receiver.lat` and `receiver.lon` to your decimal coordinates. Use a negative longitude for locations west of Greenwich. Leave both as `null` to plot received stations and reported aircraft positions without a receiver marker or range.
- For USB mode, set `usb.station_id` to your station ID or leave it blank to use `receiver.name`. Set `usb.multicast` to your dedicated HFDL PCM group or multicast address. If you're using Listen, set `listen.multicast` to the same group. Fill in `usb.pcmrecord` or `usb.decoder` with the full executable path if either is installed somewhere unusual. The listening reader has its own `listen.pcmrecord` setting.
- Set `channel_frequencies_khz` to the frequencies you want to display, for example `[8912, 10084, 11387]`. An empty list displays heard frequencies. In USB mode, an empty list decodes all supported streams in the group. A populated list limits decoding to the listed channels, which can help on a low-power host.
- If you already have a dumphfdl system table elsewhere, set `system_table` to its path. The private build includes a table. The dashboard also has fallback station coordinates.
- Port `8088` is the default. Set `listen_port` if it is in use. By default the dashboard listens on the LAN and has no login. Use `127.0.0.1` for `listen_host` if you want access confined to the receiver or an SSH tunnel.

Save, validate the JSON, and restart the dashboard:

```sh
python3 -m json.tool ~/.local/share/hfdl-dashboard/config.json >/dev/null
systemctl --user restart hfdl-dashboard.service
```

**USB mode only:** Check the decoder and start it after configuring it:

```sh
cd ~/.local/share/hfdl-dashboard
python3 run_usb_decoder.py --config config.json --check
systemctl --user enable --now hfdl-usb-decoder.service
```

For either mode, enable lingering to start the services at boot and keep them running after logout. Run this as your normal SSH login; use `sudo loginctl enable-linger "$(id -un)"` if the host requires administrator authentication.

```sh
loginctl enable-linger "$(id -un)"
```

## 4. Open and verify

Open `http://RECEIVER-IP:8088` on your LAN, replacing `RECEIVER-IP` with your radio server's address. On the receiver:

```sh
curl -fsS http://127.0.0.1:8088/api/health
systemctl --user status hfdl-dashboard.service --no-pager
```

`waiting` means no usable decoded frames have arrived. `live` means the dashboard recently received one. `stale` means the dashboard has history and is waiting for a newer decode. Expect reception to vary by frequency and time of day. Aircraft positions only appear when decoded traffic includes them. Map links show the observed geographic connection.

For USB mode, check the decoder's journal if no frames arrive:

```sh
journalctl --user -u hfdl-usb-decoder.service -n 50 --no-pager
wc -l ~/.local/share/hfdl-dashboard/state/decoded.jsonl
```

If `--check` succeeds but the log stays empty, confirm that the `usb.multicast` value is the group carrying your PCM, the channels are USB at 12 ksps, and radiod is sending to that group on this host. If the journal reports skipped channels, check the sample format and the `pcmrecord` version. When changing USB settings, restart both user services. If the dashboard fails to bind, check the port in `config.json` and the dashboard journal.

## Preview without a decoder

From the repository folder, this serves clearly labelled sample data on the local machine. Use a fresh temporary directory to keep it separate from live history. Open `http://localhost:8090` to see the sample dashboard.

```sh
sample_dir=$(mktemp -d)
python3 hfdl_dashboard.py --sample --database "$sample_dir/sample.sqlite3" --host 127.0.0.1 --port 8090
```

## Service and data locations

The application, `config.json`, and `state/` are under `~/.local/share/hfdl-dashboard`. Rerunning the installer preserves `config.json` and the database. To change input modes on an existing installation, explicitly set `decoder_log` and stop or enable the USB decoder as appropriate. Keep the original decoder running if you use its log.

The SQLite history defaults to 30 days. The USB decoder's separate JSON source log is append-only. Monitor its size on small storage devices. To archive it, stop the USB decoder, rename the log, then start the decoder so it creates a fresh file. Keep the SQLite database for dashboard history.

## Enable browser listening

Listen reads a dedicated 12 ksps mono USB, signed 16-bit PCM multicast group through ka9q `pcmrecord`. With TTL 0 it reads on the radiod host and sends audio to your browser over the dashboard connection. If your receiver only exposes a JSON log or a wide-band I/Q stream, you can still use the dashboard and map. Browser audio requires the separate USB PCM stream.

In `~/.local/share/hfdl-dashboard/config.json`, add or update these top-level fields. Use your actual channel list and multicast group, and keep your other settings:

```json
{
  "channel_frequencies_khz": [8912, 10084, 11387],
  "listen": {
    "enabled": true,
    "multicast": "hfdl-pcm.local",
    "pcmrecord": "/usr/local/bin/pcmrecord",
    "stream_ids": {}
  }
}
```

The explicit channel list is the audio allowlist. Whole-kHz channels default to their frequency in kHz as the ka9q stream ID (SSRC). If a channel has a different SSRC or a fractional-kHz frequency, put its actual ID under `listen.stream_ids`, keyed by the frequency in kHz.

```sh
python3 -m json.tool ~/.local/share/hfdl-dashboard/config.json >/dev/null
systemctl --user restart hfdl-dashboard.service
```

Reload the dashboard. Select a channel and press **Listen**, or click a frequency bar to select it first. The audio contains digital bursts and channel noise. Use **Stop** to release the stream and the volume slider to adjust playback on your computer.

While listening, **HFDL Decoder** shows a scrolling text transcript of recent and incoming frames from the local decoder on that frequency. Each frame opens with a UTC timestamp and radio measurements. ACARS text appears when the decoder provides it. Use **Enlarge** to open a larger transcript window, **Save Text** to download the displayed text, and **Clear** to empty the window while leaving the stream running. **Decoder JSON** switches to the full decoded frame data.

If the selector shows no channels, check `listen.enabled`, the `pcmrecord` path, and the explicit channel list. If a channel fails to connect, check its SSRC, multicast group, and radio sample format. You can verify the corresponding multicast stream on the receiver by checking for incoming PCM (substitute your SSRC and multicast group):

```sh
timeout 5 /usr/local/bin/pcmrecord --stdout --raw --flush --ssrc 8912 hfdl-pcm.local | wc -c
```

A nonzero byte count confirms the stream is reaching the receiver host. Review the dashboard journal with `journalctl --user -u hfdl-dashboard.service -n 50 --no-pager` if the browser still cannot connect.

## Use the reception map

The map works on the LAN with locally served [Leaflet 1.9.4](https://leafletjs.com/) and [Natural Earth 1:110m country boundaries and coastlines](https://www.naturalearthdata.com/downloads/110m-cultural-vectors/). It starts in world view and shows every ground station with coordinates in the station table. Filled amber markers indicate stations whose uplinks were heard locally in the selected time window. Select **Heard here only** to hide the other ground stations. **Fit reception** frames local reception, and **World** zooms out again. Click any marker for details. Lines are great-circle connections to directly heard ground stations and reported aircraft positions.

Hover over an aircraft or ground station to see its last locally heard frequency and time in UTC. Click the marker to see those details in a floating window with up to two recent decodes from the selected time window, newest first. Ground station decodes are uplinks. Drag the window by its title bar to move it. You can keep using the map while it is open, or select another marker to update the frames. Scroll within a long frame to read the full decoded text.

Turn on **Airframes receivers** to see purple markers. The release includes seven selected public listings dated December 25, 2026, including the inactive [Hanoi, Vietnam, receiver](https://app.airframes.io/stations/VN-VVTS1-HFDL). The layer starts off and works offline. Markers are grouped by nearest airport. Their popups link to the individual station listings. Receiver listings come from [Airframes.io](https://airframes.io) and its community of feeders. Approximate airport locations come from [OurAirports](https://ourairports.com/data/).

For a local receiver catalogue, place `airframes-receivers.json` in the installed dashboard's `web` directory. For a user install, this is `~/.local/share/hfdl-dashboard/web/`. Use the same format as [the included catalogue](web/airframes-receivers-example.json). The installers preserve an existing local catalogue.

Leaflet includes its [BSD 2-Clause license](web/vendor/LICENSE). The map boundaries are made with [public-domain Natural Earth data](https://www.naturalearthdata.com/about/terms-of-use/).

## Station frequencies

The **Station frequencies** panel matches ground stations to frequencies. **Heard here** counts locally decoded ground-station uplinks in the selected dashboard window. It shows the last reception and its SNR. **Reported active** shows frequency lists from recent ground-station squitters, including lists relayed by another station. Local report freshness is 30 minutes. The station and evidence filters narrow the view, and **Listen** uses the same local USB audio as Frequency activity.

**Include public reports** starts off. Checking it retrieves the station lists from [hfdl.observer](https://hfdl.observer/active.json) and adds a separate, timestamped public label. Old public observations are marked stale. The dashboard server shares a two-minute cache across browsers. Local reception works independently of that feed. To disable the public control for everyone, set `station_activity.allow_public_feed` to false in your dashboard config.
