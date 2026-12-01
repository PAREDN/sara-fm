#!/bin/bash
# Saying Yes to "a newer station is unzipped" must actually update the
# station. It used to hand over to the newer menu and stop there, so an
# operator who said Yes got an identical-looking menu and a station still
# on the old version -- three releases running in the field.
set -uo pipefail
S="$1"; TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
P=0; F=0
is(){ if [ "$2" = "$3" ]; then P=$((P+1)); else F=$((F+1)); echo "FAIL: $1"; echo "  wanted $3"; echo "  got    $2"; fi; }
# a fake "new bundle" and a fake installed station
mkdir -p "$TMP/home/paredn-station/sara-fm/pi" "$TMP/home/sara-fm/pi"
printf 'VERSION = "sara-fm-0.9.140"\n' > "$TMP/home/paredn-station/sara-fm/ofdm_core.py"
printf 'VERSION = "sara-fm-0.9.137"\n' > "$TMP/home/sara-fm/ofdm_core.py"
cp "$S" "$TMP/home/paredn-station/sara-fm/pi/paredn-menu.sh"
cp "$S" "$TMP/home/sara-fm/pi/paredn-menu.sh"
mkdir -p "$TMP/home/paredn-station/sara-fm/pi/lib"
cp -a "$(dirname "$S")/lib/." "$TMP/home/paredn-station/sara-fm/pi/lib/" 2>/dev/null
cp -a "$(dirname "$S")/lib/." "$TMP/home/sara-fm/pi/lib/" 2>/dev/null
# the installer: just records that it ran, and from where
for d in "$TMP/home/paredn-station/sara-fm" "$TMP/home/sara-fm"; do
  printf '#!/bin/bash\nprintf "INSTALLED FROM %%s\\n" "$(cd "$(dirname "$0")/.." && pwd)" >> '"$TMP"'/ran\n' \
      > "$d/pi/install_pi.sh"; chmod +x "$d/pi/install_pi.sh"
done
# 0.9.149: the bundle carries the webmail too, and "update this station"
# has to mean both parts. An operator who said Yes and got only the modem
# had no way to tell: the menu showed the new version either way.
mkdir -p "$TMP/home/paredn-station/paredn-webmail/app" "$TMP/home/paredn-station/paredn-webmail/linux"
mkdir -p "$TMP/home/paredn-webmail/app" "$TMP/home/paredn-webmail/linux"
printf "const APP_VERSION = '1.18.0';\n" > "$TMP/home/paredn-station/paredn-webmail/app/proxy.js"
printf "const APP_VERSION = '1.17.0';\n" > "$TMP/home/paredn-webmail/app/proxy.js"
for d in "$TMP/home/paredn-station/paredn-webmail" "$TMP/home/paredn-webmail"; do
  printf '#!/bin/bash\nprintf "WEBMAIL INSTALLED FROM %%s\\n" "$(cd "$(dirname "$0")/.." && pwd)" >> '"$TMP"'/ran\n' \
      > "$d/linux/install.sh"
done

out="$(cd "$TMP" && HOME="$TMP/home" PAREDN_PLAIN=1 \
       bash "$TMP/home/sara-fm/pi/paredn-menu.sh" <<<"y
quit
" 2>&1)"
is "saying Yes actually installs" \
   "$(grep -c '^INSTALLED FROM' "$TMP/ran" 2>/dev/null || echo 0)" "1"
is "...from the station's own folder, not the unzip folder" \
   "$(grep '^INSTALLED FROM' "$TMP/ran" 2>/dev/null)" "INSTALLED FROM $TMP/home/sara-fm"
is "...and the new version got there" \
   "$(sed -n 's/.*sara-fm-//p' "$TMP/home/sara-fm/ofdm_core.py" | tr -d '"')" "0.9.140"
is "...and the webmail is installed too, not just the modem" \
   "$(grep -c 'WEBMAIL INSTALLED FROM' "$TMP/ran" 2>/dev/null || echo 0)" "1"
is "...into the station's own folder" \
   "$(grep 'WEBMAIL INSTALLED FROM' "$TMP/ran" 2>/dev/null)" \
   "WEBMAIL INSTALLED FROM $TMP/home/paredn-webmail"
is "...and the newer page really arrived" \
   "$(sed -n "s/.*APP_VERSION = '\([0-9.]*\)'.*/\1/p" "$TMP/home/paredn-webmail/app/proxy.js")" "1.18.0"

echo "$P passed, $F failed"; [ "$F" -eq 0 ]
