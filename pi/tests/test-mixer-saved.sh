#!/bin/bash
# The capture level that is RUNNING versus the one that was SAVED.
# Field (DW1IRF-5): a hard power-off brought the station back deaf,
# because ALSA restored the last SAVED level, not the one in use. The old
# check only asked whether the state file existed -- it did, so it passed.
set -uo pipefail
LIB="$1"; P=0; F=0
is(){ if [ "$2" = "$3" ]; then P=$((P+1)); else F=$((F+1)); echo "FAIL: $1"; echo "  wanted '$3'"; echo "  got    '$2'"; fi; }
# shellcheck disable=SC1090
. "$LIB" 2>/dev/null || { eval "$(sed -n '/^st_mic_raw()/,/^}/p' "$LIB")"; }

live_amixer="Simple mixer control 'Mic',0
  Capabilities: cvolume cswitch
  Capture channels: Front Left - Front Right
  Limits: Capture 0 - 32
  Front Left: Capture 10 [31%] [1.00dB] [on]
  Front Right: Capture 10 [31%] [1.00dB] [on]
Simple mixer control 'Auto Gain Control',0
  Capabilities: pswitch pswitch-joined
  Playback channels: Mono
  Mono: Playback [off]"

saved_state="state.Device {
	control.1 {
		iface MIXER
		name 'Mic Capture Switch'
		value.0 true
		value.1 true
	}
	control.2 {
		comment.access 'read write'
		comment.type INTEGER
		comment.range '0 - 32'
		iface MIXER
		name 'Mic Capture Volume'
		value.0 32
		value.1 32
	}
}"

is "the running level is read from amixer"        "$(st_mic_raw "$live_amixer" live)"  "10"
is "the saved level is read from the state file"  "$(st_mic_raw "$saved_state" saved)" "32"
is "...they differ, which is the whole point"     \
   "$([ "$(st_mic_raw "$live_amixer" live)" != "$(st_mic_raw "$saved_state" saved)" ] && echo differ)" "differ"

# The capture SWITCH comes first in the file and must not be mistaken for the volume.
is "the capture switch is not mistaken for the volume" \
   "$(st_mic_raw "$saved_state" saved)" "32"

# When they match there must be no complaint.
same="${saved_state/value.0 32/value.0 10}"; same="${same/value.1 32/value.1 10}"
is "a saved level that matches reads the same" "$(st_mic_raw "$same" saved)" "10"

# Nothing parseable: say nothing rather than invent a difference.
is "no mixer text gives no answer"  "$(st_mic_raw "" live)"  ""
is "no state file gives no answer"  "$(st_mic_raw "" saved)" ""
is "a card with no Mic control gives no answer" \
   "$(st_mic_raw "Simple mixer control 'PCM',0
  Mono: Playback 255 [100%] [0.00dB] [on]" live)" ""

echo "$P passed, $F failed"; [ "$F" -eq 0 ]
