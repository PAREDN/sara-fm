#!/bin/bash
# A dialog must be tall enough for everything in it: the sentence that got
# cut off in the field was the one explaining what No does.
set -uo pipefail
M="$1"; TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
P=0; F=0
is(){ if [ "$2" = "$3" ]; then P=$((P+1)); else F=$((F+1)); echo "FAIL: $1"; echo "  wanted $3"; echo "  got    $2"; fi; }
ge(){ if [ "$2" -ge "$3" ]; then P=$((P+1)); else F=$((F+1)); echo "FAIL: $1 ($2 < $3)"; fi; }
sed -n '/^_box_rows()/,/^}/p' "$M" > "$TMP/fn.sh"; . "$TMP/fn.sh"
tput(){ echo 50; }           # a roomy terminal

# the real message from the field, rebuilt
msg="A newer PAREDN station is unzipped and waiting.

    this menu   0.9.137   (/home/dw1irf/sara-fm)
    unzipped    0.9.138   (/home/dw1irf/paredn-station/sara-fm)

Everything this menu installs, it installs from its own folder -- so
updating from here would put 0.9.137 back on the station, not 0.9.138.

Switch to the newer menu?"
lines=$(printf '%s\n' "$msg" | wc -l)
rows="$(_box_rows "$msg" 72 7)"
ge "the hand-over question fits all $lines of its lines" "$rows" "$((lines+5))"
is "a short question stays compact" "$(_box_rows "Carry on?" 72 7)" "9"
# a very long message must not exceed the terminal
long="$(yes 'a line of text that is reasonably long' | head -200)"
tall="$(_box_rows "$long" 72 7)"
is "a huge message is clamped to the terminal" "$tall" "48"
ge "...and is still usable" "$tall" "9"
echo "$P passed, $F failed"; [ "$F" -eq 0 ]
