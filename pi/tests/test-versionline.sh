#!/bin/bash
# The menu shows what the station is RUNNING, not what is on its disk.
# Tonight's whole mess (DW1IRF-5) was a disk that said 0.9.135 and a
# process still running 0.9.134, and the only way to tell was to quit the
# menu and type two commands.
set -uo pipefail
M="$1"; TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
P=0; F=0
is(){ if [ "$2" = "$3" ]; then P=$((P+1)); else F=$((F+1)); echo "FAIL: $1"; echo "  wanted $3"; echo "  got    $2"; fi; }
mkdir -p "$TMP/home/sara-fm/pi/lib" "$TMP/home/paredn-webmail/app" "$TMP/bin"
cp "$M" "$TMP/home/sara-fm/pi/"
cp -a "$(dirname "$M")/lib/." "$TMP/home/sara-fm/pi/lib/"
printf 'VERSION = "sara-fm-0.9.141"\n' > "$TMP/home/sara-fm/ofdm_core.py"
printf "const APP_VERSION = '1.16.3';\n" > "$TMP/home/paredn-webmail/app/proxy.js"
line() {   # line <what curl should answer, or empty for failure>
    if [ -n "$1" ]; then
        printf '#!/bin/bash\nprintf "%%s" "{\\"version\\": \\"sara-fm-%s\\"}"\n' "$1" > "$TMP/bin/curl"
    else printf '#!/bin/bash\nexit 7\n' > "$TMP/bin/curl"; fi
    chmod +x "$TMP/bin/curl"
    HOME="$TMP/home" PATH="$TMP/bin:$PATH" PAREDN_PLAIN=1 PAREDN_NO_HANDOVER=1 \
        bash "$TMP/home/sara-fm/pi/paredn-menu.sh" <<<'10' 2>&1 |
        grep -i 'modem' | head -1
}
is "a stale running process is called out" "$(line 0.9.137)" \
   "modem 0.9.137 running, 0.9.141 on disk -- restart it | webmail 1.16.3"
is "when they agree, one version is shown"  "$(line 0.9.141)" "modem 0.9.141 | webmail 1.16.3"
is "a modem that is not answering falls back to the disk" "$(line '')" \
   "modem 0.9.141 | webmail 1.16.3"
echo "$P passed, $F failed"; [ "$F" -eq 0 ]
