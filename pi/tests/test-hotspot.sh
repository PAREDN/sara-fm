#!/bin/bash
# The Wi-Fi fallback, driven against a stubbed nmcli.
#
# There is no Wi-Fi radio on the machine this is written on, so what is
# tested here is the decision: given what nmcli reports, does the station
# become an access point, stay one, or leave well alone. The stub records
# every nmcli call so the test can assert on what would have been done.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WATCH="$HERE/../hotspot-watch.sh"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
PASS=0; FAIL=0
is()   { if [ "$2" = "$3" ]; then PASS=$((PASS+1)); else FAIL=$((FAIL+1)); echo "FAIL: $1"; echo "  wanted: $3"; echo "  got:    $2"; fi; }
did()  { if grep -qF -- "$2" "$TMP/calls"; then PASS=$((PASS+1)); else FAIL=$((FAIL+1)); echo "FAIL: $1 (no '$2' in the nmcli calls)"; cat "$TMP/calls"; fi; }
didnt(){ if grep -qF -- "$2" "$TMP/calls"; then FAIL=$((FAIL+1)); echo "FAIL: $1 (unexpected '$2')"; else PASS=$((PASS+1)); fi; }

mkdir -p "$TMP/bin"
cat > "$TMP/bin/nmcli" <<'STUB'
#!/bin/bash
printf '%s\n' "$*" >> "$CALLS"
case "$*" in
  *"connection show --active"*)
      case "$*" in
        *NAME,TYPE,DEVICE*) cat "$SCEN/active" 2>/dev/null ;;
        *-f\ NAME*)         cut -d: -f1 "$SCEN/active" 2>/dev/null ;;
      esac ;;
  *"device status"*) cat "$SCEN/devices" 2>/dev/null ;;
  *) exit "${NMCLI_RC:-0}" ;;
esac
exit 0
STUB
chmod +x "$TMP/bin/nmcli"
printf '#!/bin/sh\nexit 0\n' > "$TMP/bin/logger"; chmod +x "$TMP/bin/logger"

run() {   # run <active-connections> <device-status>
    mkdir -p "$TMP/scen"; : > "$TMP/calls"
    printf '%s' "$1" > "$TMP/scen/active"
    printf '%s' "$2" > "$TMP/scen/devices"
    PATH="$TMP/bin:$PATH" CALLS="$TMP/calls" SCEN="$TMP/scen" \
        HOTSPOT_IFACE=wlan0 bash "$WATCH" >/dev/null 2>&1
}

conf() { printf '%s\n' "$@" > "$TMP/station.conf"; }
# The watcher reads a fixed path, so point it at ours.
WATCH_SRC="$WATCH"; WATCH="$TMP/hotspot-watch.sh"
sed "s#^CONF=/etc/paredn/station.conf#CONF=$TMP/station.conf#; s#^STATE=.*#STATE=$TMP/state#" \
    "$WATCH_SRC" > "$WATCH"

echo "== the Wi-Fi fallback"

# 1. Off unless asked for.
conf 'CALLSIGN=K6IRF' 'HOTSPOT_ENABLE=0' 'HOTSPOT_PASSWORD=not-a-real-password'
run '' ''
didnt "a station that did not ask for this is left alone" "connection add"

# 2. Joined to the operator's Wi-Fi: do nothing.
conf 'CALLSIGN=K6IRF' 'HOTSPOT_ENABLE=1' 'HOTSPOT_PASSWORD=not-a-real-password' 'HOTSPOT_WAIT_S=0'
run 'HomeWiFi:802-11-wireless:wlan0
' 'wifi:connected'
didnt "a station already on Wi-Fi does not take over the radio" "connection add"

# 3. On a cable: phones can reach it anyway, so do nothing.
conf 'CALLSIGN=K6IRF' 'HOTSPOT_ENABLE=1' 'HOTSPOT_PASSWORD=not-a-real-password' 'HOTSPOT_WAIT_S=0'
run '' 'ethernet:connected'
didnt "a station on a cable does not become an access point" "connection add"

# 4. Nothing in range: become the network.
conf 'CALLSIGN=K6IRF' 'HOTSPOT_ENABLE=1' 'HOTSPOT_PASSWORD=not-a-real-password' 'HOTSPOT_WAIT_S=0'
run '' 'wifi:disconnected'
did  "with nothing in range the station becomes its own Wi-Fi" "connection add"
did  "...as an access point"        "802-11-wireless.mode ap"
did  "...sharing, which is what puts it on 10.42.0.1" "ipv4.method shared"
did  "...named for the station"     "ssid PAREDN-K6IRF"
did  "...with the password set"     "wifi-sec.psk not-a-real-password"
did  "...and brought up"            "connection up paredn-hotspot"

# 5. An open network only when that was actually chosen.
conf 'CALLSIGN=K6IRF' 'HOTSPOT_ENABLE=1' 'HOTSPOT_PASSWORD=' 'HOTSPOT_WAIT_S=0'
run '' 'wifi:disconnected'
didnt "no password means no WPA settings are invented" "wifi-sec.psk"

# 6. Already an access point: stay put, do not flap.
conf 'CALLSIGN=K6IRF' 'HOTSPOT_ENABLE=1' 'HOTSPOT_PASSWORD=not-a-real-password' 'HOTSPOT_RECHECK_MIN=0'
run 'paredn-hotspot:802-11-wireless:wlan0
' 'wifi:connected'
didnt "an access point already serving phones is not dropped" "connection down"
didnt "...and is not rebuilt underneath them" "connection add"

# 7. The station's own name is used when the operator set one.
conf 'CALLSIGN=K6IRF' 'HOTSPOT_ENABLE=1' 'HOTSPOT_SSID=PAREDN-FIELD-1' \
     'HOTSPOT_PASSWORD=not-a-real-password' 'HOTSPOT_WAIT_S=0'
run '' 'wifi:disconnected'
did "the chosen network name is used" "ssid PAREDN-FIELD-1"

echo "$PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
