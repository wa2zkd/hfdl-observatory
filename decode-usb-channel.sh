#!/bin/sh
set -eu

frequency=$1
rate=$2
channels=$3
encoding=$4
case "$frequency" in *[!0-9.]* | "") exit 2 ;; esac
case "$rate:$channels:$encoding" in
    12000:1:s16be | 12000:1:s16le) ;;
    *) echo "Skipping unsupported HFDL stream: $frequency kHz, $rate Hz, $channels channels, $encoding" >&2
       exec dd of=/dev/null status=none ;;
esac

if [ -n "$HFDL_FREQUENCIES" ]; then
    case " $HFDL_FREQUENCIES " in
        *" $frequency "*) ;;
        *) exec dd of=/dev/null status=none ;;
    esac
fi

set -- --iq-file - --sample-format CS16 --sample-rate "$rate" \
    --fft-threads 1 --station-id "$HFDL_STATION_ID" --centerfreq "$frequency" \
    --output "decoded:json:file:path=$HFDL_LOG"
if [ -n "$HFDL_SYSTEM_TABLE" ]; then
    set -- "$@" --system-table "$HFDL_SYSTEM_TABLE"
fi
./usb-to-iq | "$HFDL_DECODER" "$@" "$frequency"
