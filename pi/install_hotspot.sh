#!/bin/bash
# PAREDN station -- install the Wi-Fi fallback.
#
#     bash pi/install_hotspot.sh
#
# After this, a station that finds none of its known Wi-Fi networks in
# range becomes an access point of its own, so phones and tablets can
# reach the mail page with no router, no internet and nothing to plug in.
# At home, where the operator's Wi-Fi is there, nothing changes.
#
# Safe to run again. Settings live in /etc/paredn/station.conf like
# everything else, and the setup questions ask for them.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/lib/paredn-conf.sh"

if [ "$(id -u)" -eq 0 ] && [ -z "${SUDO_USER:-}" ]; then
    echo "Run this as your normal user (it uses sudo where needed), not as root."
    exit 1
fi

echo "== The station's own Wi-Fi"

if ! command -v nmcli >/dev/null; then
    echo "   NetworkManager is not installed, and it is what does the work here."
    echo "   On Raspberry Pi OS Bookworm it is there already. On an older image:"
    echo "       sudo apt-get install -y network-manager"
    exit 1
fi

conf_load

CALL="$(conf_get CALLSIGN STATION)"
SSID="$(conf_get HOTSPOT_SSID "PAREDN-$CALL")"
PASS="$(conf_get HOTSPOT_PASSWORD '')"
WAIT="$(conf_get HOTSPOT_WAIT_S 45)"

if [ -z "$PASS" ]; then
    echo "   [!!] No hotspot password is set, so the station's Wi-Fi would be open"
    echo "        to anyone in range. Set one with the setup questions"
    echo "        (Network and ports), or accept an open network by setting"
    echo "        HOTSPOT_PASSWORD to the word 'open'."
    exit 1
fi
[ "$PASS" = open ] && PASS=""
if [ -n "$PASS" ] && [ "${#PASS}" -lt 8 ]; then
    echo "   [!!] The hotspot password must be at least 8 characters (Wi-Fi's rule),"
    echo "        and this one is ${#PASS}. Nothing has been changed."
    exit 1
fi

echo "   Network name phones will see:  $SSID"
echo "   Waits ${WAIT}s for a known network before taking over."

sudo install -m 755 "$HERE/hotspot-watch.sh" /usr/local/sbin/paredn-hotspot-watch

sudo tee /etc/systemd/system/paredn-hotspot.service >/dev/null <<'UNIT'
[Unit]
Description=PAREDN station's own Wi-Fi when no known network is in range
After=NetworkManager.service
Wants=NetworkManager.service

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/paredn-hotspot-watch
UNIT

sudo tee /etc/systemd/system/paredn-hotspot.timer >/dev/null <<'UNIT'
[Unit]
Description=Check every half minute whether this station needs to be its own Wi-Fi

[Timer]
OnBootSec=20s
OnUnitActiveSec=30s
AccuracySec=5s

[Install]
WantedBy=timers.target
UNIT

conf_set HOTSPOT_ENABLE 1 >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now paredn-hotspot.timer

cat <<DONE

   [OK] Installed and armed.

   In the field, with no known Wi-Fi in range, the station comes up as:

       network   $SSID
       address   http://10.42.0.1:3000/      the mail page
                 http://10.42.0.1:8090/      the modem
                 http://10.42.0.1:8080/      the node dashboard

   Those addresses never change, so they are worth writing on the box.

   While it is its own Wi-Fi the station has no internet, so email can
   only move by radio -- which is the point of it. It stays an access
   point until it is rebooted, or until you choose "Rejoin Wi-Fi" from
   the menu.

   To see what it is doing:
       journalctl -t paredn-hotspot -n 20
DONE
