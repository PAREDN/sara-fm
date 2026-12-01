#!/bin/bash
# The menu must notice a newer unzipped bundle rather than silently
# reinstalling itself.
set -uo pipefail
M="$1"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
P=0; F=0
is(){ if [ "$2" = "$3" ]; then P=$((P+1)); else F=$((F+1)); echo "FAIL: $1"; echo "  wanted $3"; echo "  got    $2"; fi; }
mk(){ mkdir -p "$1"; printf 'VERSION = "sara-fm-%s"\n' "$2" > "$1/ofdm_core.py"; }

# pull the two functions out of the menu and run them standalone
sed -n '/^sara_version()/,/^}/p;/^newer_bundle()/,/^}/p' "$M" > "$TMP/fns.sh"

probe() {   # probe <this-version> <other-dir:version ...>
    local mine="$1"; shift
    rm -rf "$TMP/home"; mkdir -p "$TMP/home"
    mk "$TMP/home/sara-fm-running" "$mine"
    local spec d v
    for spec in "$@"; do d="${spec%%:*}"; v="${spec##*:}"; mk "$TMP/home/$d" "$v"; done
    HOME="$TMP/home" SARA="$TMP/home/sara-fm-running" bash -c \
        "source '$TMP/fns.sh'; newer_bundle" 2>/dev/null
}

is "a newer unzipped bundle is found" \
   "$(probe 0.9.134 paredn-station/sara-fm:0.9.135 | cut -f2)" "0.9.135"
is "the same version is not offered" \
   "$(probe 0.9.135 paredn-station/sara-fm:0.9.135)" ""
is "an older unzipped copy is ignored" \
   "$(probe 0.9.135 paredn-station/sara-fm:0.9.134)" ""
# The one a plain string compare gets wrong.
is "0.9.135 beats 0.9.9 (numeric, not alphabetic)" \
   "$(probe 0.9.9 paredn-station/sara-fm:0.9.135 | cut -f2)" "0.9.135"
is "...and 0.9.9 is not offered as newer than 0.9.135" \
   "$(probe 0.9.135 paredn-station/sara-fm:0.9.9)" ""
is "the newest of several unzipped bundles wins" \
   "$(probe 0.9.120 paredn-station/sara-fm:0.9.130 paredn-station-b/sara-fm:0.9.135 | cut -f2)" "0.9.135"
echo "$P passed, $F failed"; [ "$F" -eq 0 ]
