#!/bin/bash
# PAREDN station -- bring up the station's own Wi-Fi when there is none.
#
# Run every half minute by paredn-hotspot.timer. The job it does:
#
#   At home the Pi joins the operator's Wi-Fi as usual and this does
#   nothing. Taken to the field, where none of its known networks is in
#   range, it waits HOTSPOT_WAIT_S and then turns the Pi into an access
#   point of its own, so a phone can still reach the mail page.
#
# One honest limitation, which decides the whole design: a Pi 4 has ONE
# Wi-Fi radio. While it is being an access point it cannot scan for other
# networks -- the radio is busy transmitting a beacon. So there is no way
# to notice "the operator's Wi-Fi is back" without dropping the access
# point, scanning, and putting it back if nothing was found, which throws
# every connected phone off for a few seconds.
#
# In the field that is the wrong trade: the phones are the point. So by
# default the station STAYS an access point once it becomes one, until it
# is rebooted or someone chooses "Rejoin Wi-Fi" from the menu. A station
# that would rather check can set HOTSPOT_RECHECK_MIN to a number of
# minutes, and accept the brief outage.
#
# Settings come from /etc/paredn/station.conf:
#   HOTSPOT_ENABLE       1 to arm this at all (0 = never)
#   HOTSPOT_SSID         the network name phones will see
#   HOTSPOT_PASSWORD     at least 8 characters, or empty for an open network
#   HOTSPOT_WAIT_S       seconds to wait for a known network first (default 45)
#   HOTSPOT_RECHECK_MIN  0 = stay an access point (default); N = look again
#                        every N minutes, dropping the phones while it does
set -uo pipefail

CONF=/etc/paredn/station.conf
AP_CON=paredn-hotspot
STATE=/run/paredn-hotspot.state
IFACE="${HOTSPOT_IFACE:-wlan0}"

log() { logger -t paredn-hotspot -- "$*"; printf '%s\n' "$*"; }

conf() {   # conf KEY DEFAULT -- one value out of station.conf
    local k="$1" d="${2-}" v
    v="$(sed -n "s/^[[:space:]]*$k[[:space:]]*=[[:space:]]*//p" "$CONF" 2>/dev/null | tail -1)"
    v="${v%\"}"; v="${v#\"}"
    printf '%s' "${v:-$d}"
}

[ -r "$CONF" ] || exit 0
[ "$(conf HOTSPOT_ENABLE 0)" = 1 ] || exit 0
command -v nmcli >/dev/null || { log "NetworkManager is not installed -- nothing to do"; exit 0; }

WAIT_S="$(conf HOTSPOT_WAIT_S 45)"
RECHECK="$(conf HOTSPOT_RECHECK_MIN 0)"

# Is the hotspot the thing currently on the air?
ap_is_up() {
    nmcli -t -f NAME connection show --active 2>/dev/null | grep -qx "$AP_CON"
}

# Are we joined to somebody's network (not our own AP)?
joined_a_network() {
    local name
    while IFS=: read -r name type dev; do
        [ "$type" = "802-11-wireless" ] || continue
        [ "$name" = "$AP_CON" ] && continue
        return 0
    done < <(nmcli -t -f NAME,TYPE,DEVICE connection show --active 2>/dev/null)
    # A cable counts too: if the Pi is on Ethernet, phones can reach it
    # through that and it has no need to become an access point.
    nmcli -t -f TYPE,STATE device status 2>/dev/null |
        grep -q '^ethernet:connected' && return 0
    return 1
}

start_ap() {
    local ssid pw
    ssid="$(conf HOTSPOT_SSID "PAREDN-$(conf CALLSIGN STATION)")"
    pw="$(conf HOTSPOT_PASSWORD '')"
    # Rebuilt every time, so a changed name or password in the settings
    # takes effect without anyone having to delete anything by hand.
    nmcli connection delete "$AP_CON" >/dev/null 2>&1
    if ! nmcli connection add type wifi ifname "$IFACE" con-name "$AP_CON" \
            autoconnect no ssid "$ssid" \
            802-11-wireless.mode ap 802-11-wireless.band bg \
            ipv4.method shared >/dev/null 2>&1; then
        log "could not create the access point connection"
        return 1
    fi
    if [ -n "$pw" ]; then
        nmcli connection modify "$AP_CON" \
            wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$pw" >/dev/null 2>&1 || {
                log "the hotspot password was refused (it must be 8 characters or more)"
                return 1; }
    fi
    if nmcli connection up "$AP_CON" >/dev/null 2>&1; then
        # NetworkManager's shared mode always puts the Pi on 10.42.0.1 and
        # runs a DHCP server there, so the address to tell people is fixed.
        log "no known Wi-Fi in range -- this station is now \"$ssid\" at 10.42.0.1"
        date +%s > "$STATE"
        return 0
    fi
    log "the access point would not start"
    return 1
}

stop_ap() {
    nmcli connection down "$AP_CON" >/dev/null 2>&1
    rm -f "$STATE"
}

# ----------------------------------------------------------------- the decision
# The menu's "Become the Wi-Fi now" for a deployment: do it regardless of
# what is in range, because the operator has decided, and waiting out
# HOTSPOT_WAIT_S in front of a room of people is not what they want.
if [ "${HOTSPOT_FORCE:-0}" = 1 ]; then
    ap_is_up && { log "already this station's own Wi-Fi"; exit 0; }
    start_ap
    exit $?
fi

if ap_is_up; then
    [ "$RECHECK" -gt 0 ] 2>/dev/null || exit 0        # stay put, as designed
    since=$(( $(date +%s) - $(cat "$STATE" 2>/dev/null || echo 0) ))
    [ "$since" -ge $(( RECHECK * 60 )) ] || exit 0
    log "dropping the access point for a moment to look for a known network"
    stop_ap
    sleep 10                                           # let NM try to join
    joined_a_network && { log "joined a known network again"; exit 0; }
    start_ap
    exit 0
fi

joined_a_network && exit 0

# Not connected and not an access point. Give the known networks a fair
# chance first -- at boot, or after a radio comes back, NetworkManager can
# take a while to associate, and a station that flipped to hotspot mode
# three seconds in would never join the operator's Wi-Fi at all.
up_for=$(cut -d. -f1 /proc/uptime)
[ "$up_for" -ge "$WAIT_S" ] 2>/dev/null || exit 0

start_ap
