#!/bin/bash
# Updating one part must put it where the station's services expect it,
# not leave the service pointing at a folder the operator may delete.
set -uo pipefail
M="$1"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
P=0; F=0
is(){ if [ "$2" = "$3" ]; then P=$((P+1)); else F=$((F+1)); echo "FAIL: $1"; echo "  wanted $3"; echo "  got    $2"; fi; }
# sync_part leans on these, and a test that stubbed them out would not be
# testing the thing that went wrong in the field.
sed -n '/^sync_part()/,/^}/p;/^part_version()/,/^}/p;/^sara_version()/,/^}/p;/^webmail_version()/,/^}/p' \
    "$M" > "$TMP/fn.sh"
. "$TMP/fn.sh"

mkdir -p "$TMP/bundle/sara-fm/pi" "$TMP/home"
printf 'VERSION = "sara-fm-0.9.135"\n' > "$TMP/bundle/sara-fm/ofdm_core.py"
printf 'new\n' > "$TMP/bundle/sara-fm/pi/install_pi.sh"
# an older station already installed, with a venv and settings of its own
mkdir -p "$TMP/home/sara-fm/venv"
printf 'VERSION = "sara-fm-0.9.133"\n' > "$TMP/home/sara-fm/ofdm_core.py"
printf 'keep me\n' > "$TMP/home/sara-fm/venv/marker"
printf 'my settings\n' > "$TMP/home/sara-fm/sara_fm_config.json"

out="$(sync_part "$TMP/bundle/sara-fm" "$TMP/home/sara-fm" "SARA FM")"
is "it installs from where the station lives" "$out" "$TMP/home/sara-fm"
is "...and the new version is actually there" \
   "$(sed -n 's/.*sara-fm-//p' "$TMP/home/sara-fm/ofdm_core.py" | tr -d '"')" "0.9.135"
is "...the station's own venv is left alone" "$(cat "$TMP/home/sara-fm/venv/marker")" "keep me"
is "...and so are the settings"     "$(cat "$TMP/home/sara-fm/sara_fm_config.json")" "my settings"

# Already in place: must not copy a directory into itself.
out="$(sync_part "$TMP/home/sara-fm" "$TMP/home/sara-fm" "SARA FM")"
is "installing in place is left alone" "$out" "$TMP/home/sara-fm"
is "...and nothing was nested inside it" "$(ls "$TMP/home/sara-fm" | grep -c '^sara-fm$')" "0"

# 0.9.136, field (DW1IRF-5): the installer died on
# "venv/bin/pip: cannot execute: required file not found". A venv is not
# relocatable -- bin/pip carries the absolute path of the python that built
# it -- so copying one across is a time bomb that goes off when the folder
# it came from is deleted.
mkdir -p "$TMP/bundle/sara-fm/venv/bin" "$TMP/bundle/sara-fm/__pycache__"
printf 'from the bundle\n' > "$TMP/bundle/sara-fm/venv/bin/pip"
printf 'stale\n' > "$TMP/bundle/sara-fm/__pycache__/old.pyc"
rm -rf "$TMP/home/sara-fm"; mkdir -p "$TMP/home/sara-fm/venv/bin"
printf 'the station own\n' > "$TMP/home/sara-fm/venv/bin/pip"
sync_part "$TMP/bundle/sara-fm" "$TMP/home/sara-fm" "SARA FM" >/dev/null
is "a venv is never carried across" \
   "$(cat "$TMP/home/sara-fm/venv/bin/pip")" "the station own"
is "...and stale bytecode is not either" \
   "$([ -e "$TMP/home/sara-fm/__pycache__/old.pyc" ] && echo copied || echo no)" "no"
is "...while the program files still arrive" \
   "$(sed -n 's/.*sara-fm-//p' "$TMP/home/sara-fm/ofdm_core.py" | tr -d '"')" "0.9.135"

# 0.9.150, field (DW1IRF-5): a webmail unzipped straight into place was
# overwritten by the older copy in the bundle, with nothing said.
ui_yesno() { [ "${ANSWER:-no}" = yes ]; }      # stand in for the dialog
rm -rf "$TMP/wm-src" "$TMP/wm-dest"
mkdir -p "$TMP/wm-src/app" "$TMP/wm-dest/app"
printf "const APP_VERSION = '1.18.0';\n" > "$TMP/wm-src/app/proxy.js"
printf "const APP_VERSION = '1.18.1';\n" > "$TMP/wm-dest/app/proxy.js"

out="$(ANSWER=no sync_part "$TMP/wm-src" "$TMP/wm-dest" "PAREDN Webmail")"; rc=$?
is "going backwards is refused when the operator says no" "$rc" "1"
is "...and the newer one is left alone" \
   "$(sed -n "s/.*APP_VERSION = '\([0-9.]*\)'.*/\1/p" "$TMP/wm-dest/app/proxy.js")" "1.18.1"

out="$(ANSWER=yes sync_part "$TMP/wm-src" "$TMP/wm-dest" "PAREDN Webmail")"
is "...but allowed when they mean it" \
   "$(sed -n "s/.*APP_VERSION = '\([0-9.]*\)'.*/\1/p" "$TMP/wm-dest/app/proxy.js")" "1.18.0"

# Going FORWARD must never ask.
rm -rf "$TMP/wm-dest"; mkdir -p "$TMP/wm-dest/app"
printf "const APP_VERSION = '1.17.0';\n" > "$TMP/wm-dest/app/proxy.js"
ui_yesno() { echo "ASKED" >> "$TMP/asked"; return 1; }
: > "$TMP/asked"
sync_part "$TMP/wm-src" "$TMP/wm-dest" "PAREDN Webmail" >/dev/null
is "a normal update is not questioned" "$(cat "$TMP/asked")" ""
is "...and installs" \
   "$(sed -n "s/.*APP_VERSION = '\([0-9.]*\)'.*/\1/p" "$TMP/wm-dest/app/proxy.js")" "1.18.0"

echo "$P passed, $F failed"; [ "$F" -eq 0 ]
