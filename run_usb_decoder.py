#!/usr/bin/env python3
"""Feed the receiver's existing 12 ksps USB PCM multicast to dumphfdl."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

from hfdl_dashboard import load_config, system_table_path


def executable(name, configured=None):
    command = configured or shutil.which(name) or f"/usr/local/bin/{name}"
    path = shutil.which(command)
    if path is None:
        raise ValueError(f"Cannot run {command}. Set its full path in the usb settings.")
    return str(Path(path).resolve())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--check", action="store_true", help="check the decoder without joining multicast")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    config = load_config(args.config)
    usb = config.get("usb", {})
    runtime = root / "runtime"
    private_decoder = runtime / "bin/dumphfdl"
    if not private_decoder.is_file():
        private_decoder = runtime / "dumphfdl"

    try:
        if sys.byteorder != "little":
            raise ValueError("The USB adapter requires a little-endian machine.")
        if not os.access(root / "usb-to-iq", os.X_OK):
            raise ValueError("usb-to-iq is missing. Run install-user.sh usb first.")
        pcmrecord = executable("pcmrecord", usb.get("pcmrecord"))
        use_private = not usb.get("decoder") and private_decoder.is_file()
        decoder = executable("dumphfdl", str(private_decoder) if use_private else usb.get("decoder"))
        env = os.environ.copy()
        if use_private:
            env["LD_LIBRARY_PATH"] = f"{runtime / 'lib'}:{runtime}"
        log = Path(config["decoder_log"]).resolve()
        if "," in str(log):
            raise ValueError("The decoder log path must omit commas.")
        table = system_table_path(config)
        env.update(
            HFDL_DECODER=decoder,
            HFDL_LOG=str(log),
            HFDL_SYSTEM_TABLE=str(Path(table).resolve()) if table and os.access(table, os.R_OK) else "",
            HFDL_STATION_ID=usb.get("station_id") or config["receiver"]["name"],
            HFDL_FREQUENCIES=" ".join(f"{float(f):.4f}" for f in config["channel_frequencies_khz"]),
        )
        multicast = usb.get("multicast") or "hfdl-pcm.local"
        subprocess.run([decoder, "--version"], env=env, check=True)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.touch(exist_ok=True)
        print(f"Reading {multicast} with {pcmrecord}; decoded JSON goes to {log}", flush=True)
        if not args.check:
            os.chdir(root)
            os.execve(pcmrecord, [
                pcmrecord, "--raw", "--flush", "--exec",
                './decode-usb-channel.sh "$k" "$r" "$c" "$f"', multicast,
            ], env)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
