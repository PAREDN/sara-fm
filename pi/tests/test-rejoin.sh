#!/bin/bash
# Rejoining the normal Wi-Fi must not be undone by the watcher.
# Field (DW1IRF-5): "rejoin normal Wifi did not work and I am still
# connected to the hotspot". The watcher runs every 30s; it woke in the
# gap before NetworkManager had joined anything and put the hotspot back.
set -uo pipefail
M="$1"; TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
P=0; F=0
is(){ if [ "$2" = "$3" ]; then P=$((P+1)); else F=$((F+1)); echo "FAIL: $1"; echo "  wanted $3"; echo "  got    $2"; fi; }
has(){ if printf '%s' "$2" | grep -qF -- "$3"; then P=$((P+1)); else F=$((F+1)); echo "FAIL: $1"; echo "  not found: $3"; fi; }

# the rejoin command, lifted out of the menu exactly as it is written
body="$(sed -n "/rejoin) run_visible/,/' ;;/p" "$M" | sed -e "s/^ *rejoin) run_visible \"[^\"]*\" bash -c '//" -e "s/' ;;$//")"
[ -n "$body" ] || { echo "FAIL: could not lift the rejoin command out of the menu"; exit 1; }

mkdir -p "$TMP/bin"
cat > "$TMP/bin/sudo" <<'STUB'
#!/bin/bash
exec "$@"
STUB
cat > "$TMP/bin/systemctl" <<'STUB'
#!/bin/bash
printf '%s\n' "$*" >> "$CALLS"
exit 0
STUB
cat > "$TMP/bin/nmcli" <<'STUB'
#!/bin/bash
printf '%s\n' "$*" >> "$CALLS"
case "$*" in
  *"connection show --active"*) cat "$SCEN/active" 2>/dev/null ;;
esac
exit 0
STUB
printf '#!/bin/bash\necho 192.168.254.50\n' > "$TMP/bin/hostname"
chmod +x "$TMP/bin"/*

run() {  # run <what nmcli reports as active>
    : > "$TMP/calls"; printf '%s' "$1" > "$TMP/scen/active"
    PATH="$TMP/bin:$PATH" CALLS="$TMP/calls" SCEN="$TMP/scen" PAREDN_REJOIN_WAIT=2 timeout 60 bash -c "$body" 2>&1
}
mkdir -p "$TMP/scen"

# 1. The home network comes back: the watcher is held off, then restarted.
out="$(run 'HomeWiFi:802-11-wireless
')"
has "it says it joined the network"        "$out" "[OK] joined"
has "...and names it"                      "$out" "HomeWiFi"
has "...and gives the address to reconnect on" "$out" "192.168.254.50"
calls="$(cat "$TMP/calls")"
has "the watcher is stopped before the radio changes hands" "$calls" "stop paredn-hotspot.timer"
has "the hotspot is brought down"          "$calls" "connection down paredn-hotspot"
has "the radio is told to connect"         "$calls" "device connect wlan0"
has "...and the watcher is started again once there is a network" "$calls" "start paredn-hotspot.timer"
# order matters: the stop must come before the hotspot is taken down
stop_line=$(grep -n 'stop paredn-hotspot.timer' "$TMP/calls" | head -1 | cut -d: -f1)
down_line=$(grep -n 'connection down paredn-hotspot' "$TMP/calls" | head -1 | cut -d: -f1)
is "the watcher is held off FIRST, so it cannot re-arm in the gap" \
   "$([ "$stop_line" -lt "$down_line" ] && echo yes || echo no)" "yes"

# 2. No known network: the watcher must be left off, not restarted.
out="$(run '')"
has "with no network found it says so plainly" "$out" "No known Wi-Fi was found"
has "...naming how long it waited"            "$out" "2 seconds"
has "...and says the watcher is left off"      "$out" "watcher is left OFF"
is  "...and really does leave it off" \
    "$(grep -c 'start paredn-hotspot.timer' "$TMP/calls")" "0"

# 3. Still on the hotspot only: that is NOT a successful rejoin.
out="$(run 'paredn-hotspot:802-11-wireless
')"
is "being on our own hotspot is not mistaken for joining a network" \
   "$(printf '%s' "$out" | grep -c '\[OK\] joined')" "0"

echo "$P passed, $F failed"; [ "$F" -eq 0 ]
