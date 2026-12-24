#!/bin/sh
set -eu
cd -- "$(dirname -- "$0")"

usage() {
    echo "Usage: sh ./install-user.sh log /path/to/decoded.jsonl" >&2
    echo "   or: sh ./install-user.sh usb [/path/to/radiod.conf [section]]" >&2
    exit 2
}
mode=${1:-}
case "$mode" in
    log) [ "$#" -eq 2 ] || usage ;;
    usb) [ "$#" -le 3 ] || usage ;;
    *) usage ;;
esac
if [ "$(id -u)" -eq 0 ]; then
    echo "Run this installer as your normal Linux login." >&2
    exit 1
fi

target="$HOME/.local/share/hfdl-dashboard"
units="$HOME/.config/systemd/user"
umask 077
install -d -m 0700 "$target/state" "$target/web"
install -d "$units"

python3 - "$target" "$mode" "${2:-}" "${3:-HFDL}" <<'PY'
import configparser
import json
import re
import sys
from pathlib import Path

target, mode, source, section = sys.argv[1:]
target = Path(target)
destination = target / "config.json"
if destination.exists():
    print(f"Kept existing settings in {destination}")
    raise SystemExit

config = json.loads(Path("config.example.json").read_text())
config["database"] = str(target / "state/hfdl.sqlite3")
if mode == "log":
    log = Path(source).expanduser().resolve()
    if not log.is_file():
        sys.exit(f"{log} does not exist. Supply the existing decoder's JSONL file.")
    with log.open():
        pass
    config["decoder_log"] = str(log)
else:
    config["decoder_log"] = str(target / "state/decoded.jsonl")
    config["listen"]["enabled"] = True
    if source:
        radiod = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=("#",),
                                           strict=False)
        radiod.read_string(Path(source).read_text().replace("\\\n", " "))
        if not radiod.has_section(section):
            sys.exit(f"No [{section}] section in {source}. Supply its name as the third argument.")
        frequency_list = radiod.get(section, "freq", fallback="").strip().strip('"')
        parsed = set()
        for token in frequency_list.lower().split():
            match = re.fullmatch(r"(\d+(?:\.\d+)?)([mk]?)(\d*)", token)
            if not match:
                parsed.clear()
                break
            whole, unit, fraction = match.groups()
            value = float(whole)
            if fraction:
                value += float(f"0.{fraction}")
            parsed.add(round(value * {"": 0.001, "k": 1, "m": 1000}[unit], 4))
        config["channel_frequencies_khz"] = sorted(parsed)
        multicast = radiod.get(section, "data", fallback="").strip().strip('"')
        if multicast:
            config["usb"]["multicast"] = multicast
            config["listen"]["multicast"] = multicast
with destination.open("x") as output:
    json.dump(config, output, indent=2)
    output.write("\n")
print(f"Created {destination}")
PY

install -m 0644 hfdl_dashboard.py "$target/"
cp -a web/. "$target/web/"
install -m 0644 systemd/hfdl-dashboard.user.service "$units/hfdl-dashboard.service"
if [ "$mode" = usb ]; then
    install -m 0755 decode-usb-channel.sh "$target/"
    install -m 0644 run_usb_decoder.py "$target/"
    "${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror usb_to_iq.c -o "$target/usb-to-iq" -lm
    if [ -x runtime/bin/dumphfdl ] || [ -x runtime/dumphfdl ]; then
        install -d "$target/runtime"
        cp -a runtime/. "$target/runtime/"
    fi
    install -m 0644 systemd/hfdl-usb-decoder.user.service "$units/hfdl-usb-decoder.service"
fi
systemctl --user daemon-reload
systemctl --user enable hfdl-dashboard.service
systemctl --user restart hfdl-dashboard.service
printf '\nSettings: %s/config.json\n' "$target"
if [ "$mode" = usb ]; then
    printf '%s\n' "Set the receiver and USB options, check the decoder, then enable hfdl-usb-decoder.service."
fi
