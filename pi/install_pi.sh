#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 PAREDN / DW1IRF
#
# install_pi.sh -- set up SARA FM on a Raspberry Pi (Raspberry Pi OS Bookworm,
# Lite or Desktop; Pi 3B/3B+, 4 or 5). Run from the unzipped sara-fm folder:
#
#     bash pi/install_pi.sh
#
# It installs the packages SARA FM needs, lets your user reach the USB audio
# interface's PTT (CM108 / RA-Board / AIOC), serial ports and the GPIO pins,
# and sets SARA FM to start at boot with the phone web page on port 8090.
# Safe to run again after updating SARA FM.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
USER_NAME="${SUDO_USER:-$USER}"
PORT="${SARA_FM_WEB_PORT:-8090}"
MAIL_PORT="${PAREDN_WEBMAIL_PORT:-3000}"

if [ "$(id -u)" -eq 0 ] && [ -z "${SUDO_USER:-}" ]; then
  echo "Run this as your normal user (it uses sudo where needed), not as root."
  exit 1
fi

echo "== SARA FM for Raspberry Pi: installing into $DIR for user $USER_NAME"

echo "== 1/5 System packages"
sudo apt-get update
sudo apt-get install -y python3 python3-venv python3-numpy python3-scipy python3-pyaudio \
     python3-tk python3-serial python3-gpiozero xvfb libusb-1.0-0 \
     libudev-dev libusb-1.0-0-dev socat
# v0.9.248: APRS -- Direwolf decodes, fed by SARA FM (it never opens the
# RA-Board itself). Its own service, if the package brings one, stays off:
# a Direwolf started on its own would take the sound card from SARA FM.
if sudo apt-get install -y direwolf; then
    sudo systemctl disable --now direwolf >/dev/null 2>&1 || true
else
    echo "   (Direwolf did not install -- SARA FM works without it; APRS needs it: sudo apt install direwolf)"
fi

echo "== 2/5 Python environment (uses the system numpy/scipy, adds hidapi)"
# 0.9.136, field (DW1IRF-5): "venv/bin/pip: cannot execute: required file
# not found", which stopped the installer dead. A virtual environment is
# not relocatable: bin/pip is a script whose first line is the ABSOLUTE
# path of the python that built it. Copy the folder somewhere else and that
# line still points at the old place -- it works until the old folder is
# deleted, and then it does not. Re-running "python3 -m venv" over the top
# does NOT rewrite it, because ensurepip sees a pip already installed.
#
# So: check the environment actually runs, rebuild it from scratch if it
# does not, and use "python -m pip" rather than the pip script, since
# bin/python is a symlink and does not care where it lives.
if [ -e "$DIR/venv/bin/python" ] && ! "$DIR/venv/bin/python" -c '' 2>/dev/null; then
    echo "   The existing virtual environment does not run (usually because it"
    echo "   was copied from another folder). Building a fresh one."
    rm -rf "$DIR/venv"
fi
python3 -m venv --system-site-packages "$DIR/venv"
"$DIR/venv/bin/python" -m pip install --upgrade pip >/dev/null
"$DIR/venv/bin/python" -m pip install hidapi

echo "== 3/5 Permissions: USB PTT, serial ports, GPIO, audio"
sudo tee /etc/udev/rules.d/99-sara-fm.rules >/dev/null <<'RULES'
# SARA FM: let members of plugdev key PTT on CM108-family USB sound cards
# (C-Media 0d8c: RA-Board, DX1PRD interface, many others) and the AIOC.
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="0d8c", MODE="0660", GROUP="plugdev"
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="1209", ATTRS{idProduct}=="7388", MODE="0660", GROUP="plugdev"
# ...and through the USB device node, which is the one hidapi actually uses
# when it was built with the libusb backend -- as "pip install hidapi" does.
# Field (v0.9.100, first Pi, DW1IRF): every Start said "Audio error: open
# failed" with the sound card in perfect health, because hidapi opened
# /dev/bus/usb/... (root-only) and not /dev/hidraw0. The giveaway is the
# path hidapi reports: "1-1.4:1.3" instead of "/dev/hidraw0".
SUBSYSTEM=="usb", ATTRS{idVendor}=="0d8c", MODE="0660", GROUP="plugdev"
SUBSYSTEM=="usb", ATTRS{idVendor}=="1209", ATTRS{idProduct}=="7388", MODE="0660", GROUP="plugdev"
RULES
sudo udevadm control --reload-rules
sudo udevadm trigger
for g in audio dialout plugdev gpio; do
  if getent group "$g" >/dev/null; then sudo usermod -aG "$g" "$USER_NAME"; fi
done

echo "== 4/5 Self-test (no radio needed)"
"$DIR/venv/bin/python" "$DIR/sara_pingpong.py" --selftest || \
  echo "   (A sound-device FAIL only means no USB audio interface is plugged in yet.)"

# 0.9.138: one word to get the menu back. "bash ~/sara-fm/pi/paredn-menu.sh"
# is a lot to remember and retype on a phone over SSH, and an operator who
# cannot find the menu cannot fix anything else either.
sudo tee /usr/local/bin/paredn >/dev/null <<CMD
#!/bin/bash
# The PAREDN station menu. Written by install_pi.sh.
exec bash "$DIR/pi/paredn-menu.sh" "\$@"
CMD
sudo chmod 755 /usr/local/bin/paredn
echo "   Type 'paredn' from anywhere to get the menu."

# 0.9.161, field (DW1IRF-5): "probably best to put shutdown button on our
# webmail gui so when a station is done in the field it will be easy for them
# to get a good shutdown."
#
# A field operator has a phone and no terminal, and the order matters: stop
# LinBPQ on its own so it closes its databases, then sync, then let systemd
# halt and unmount. Done wrong, the BBS index or the SD card pays for it.
#
# So the webmail is allowed to run ONE script, and nothing else. The rule
# names the exact path with its two exact arguments, so it cannot be talked
# into running anything the script does not do. It is checked with visudo
# before being put in place: a bad file in sudoers.d breaks sudo for
# everyone, including the operator who would have to fix it.
echo "== Allow the webmail to shut the station down"
POWERDOWN=/usr/local/sbin/paredn-powerdown
sudo install -m 755 -o root -g root "$DIR/pi/paredn-powerdown.sh" "$POWERDOWN"
RULE=$(mktemp)
cat > "$RULE" <<SUDOERS
# Installed by PAREDN install_pi.sh -- lets the webmail shut the station
# down cleanly from its own page. One script, two fixed arguments.
$USER_NAME ALL=(root) NOPASSWD: $POWERDOWN shutdown, $POWERDOWN reboot
SUDOERS
if sudo visudo -cqf "$RULE" 2>/dev/null; then
    sudo install -m 440 -o root -g root "$RULE" /etc/sudoers.d/paredn-powerdown
    echo "   Shut down and Restart will appear in the webmail's Settings."
else
    echo "   !! the sudo rule did not check out, so it was NOT installed."
    echo "      The webmail will hide the buttons; nothing else is affected."
fi
rm -f "$RULE"

echo "== 5/5 Start at boot (systemd service 'sara-fm')"
sudo tee /etc/systemd/system/sara-fm.service >/dev/null <<UNIT
[Unit]
Description=SARA FM modem (headless, web page on port $PORT)
After=network-online.target sound.target
Wants=network-online.target

[Service]
User=$USER_NAME
WorkingDirectory=$DIR
ExecStart=/usr/bin/xvfb-run -a $DIR/venv/bin/python $DIR/sara_pingpong.py --headless --web=$PORT --mail-port=$MAIL_PORT --autostart
Environment=SARA_FM_XVFB=1
Restart=on-failure
RestartSec=5
Nice=-5

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable sara-fm.service

# 0.9.136, field (DW1IRF-5): this used to enable the service and stop there.
# On a first install that is right -- the user reboots next, for the group
# permissions. On an UPDATE it meant the old process kept running, out of
# the old folder, while every check said the update had worked: the unit
# file showed the new path, the files on disk were new, and the modem's own
# page still reported the version from the night before. Worse, the folder
# it was still running from was the one the operator had just been told was
# safe to delete.
WAS_RUNNING=0
if systemctl is-active --quiet sara-fm.service; then
    WAS_RUNNING=1
    echo "   SARA FM was running, so restarting it onto these files."
    sudo systemctl restart sara-fm.service
    sleep 2
    if systemctl is-active --quiet sara-fm.service; then
        echo "   [OK] running from $DIR"
    else
        echo "   [!!] it did not come back up. What it says:"
        sudo systemctl status sara-fm.service --no-pager -n 15 || true
    fi
fi

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
# Worked out BEFORE the message, never inside it: an apostrophe in a
# ${VAR:-default} inside a heredoc opens a quote that bash cannot close, so
# the whole message prints raw and cat exits 1 -- which reads to anything
# checking the exit code as a failed install.
[ -n "$IP" ] || IP="<this-pi-address>"

# 0.9.138: this told every run to reboot. On a first install that is right
# -- the audio, serial and GPIO groups only take effect on a new login. On
# an update it is wrong and a little alarming: the service has just been
# restarted onto the new files a few lines above, and telling an operator
# to reboot a live station for no reason is how a working station gets
# taken off the air at a bad moment.
if [ "$WAS_RUNNING" = 1 ]; then
cat <<DONE

Done. SARA FM has been restarted and is running the files just installed.
No reboot is needed.

On a phone or PC on the same network:

    http://$IP:$PORT/

The page shows the version it is actually running, which is the one worth
trusting after an update.

    paredn                              the station menu, from anywhere
    journalctl -u sara-fm -f            what the modem is saying
    sudo systemctl restart sara-fm      restart after a change
DONE
else
cat <<DONE

Done. Reboot once so the new permissions apply:

    sudo reboot

After the reboot SARA FM starts by itself. On a phone or PC on the same
network open:

    http://$IP:$PORT/

Go to Setup: enter your callsign, pick the USB audio interface for input and
output, pick the PTT method, then Save settings and press Start.

Useful commands:
    sudo systemctl status sara-fm       is it running?
    journalctl -u sara-fm -f            its output
    sudo systemctl restart sara-fm      restart after a change
    sudo systemctl disable --now sara-fm    stop starting at boot

This is the modem only. For the node, the mailbox and the mail page, the
easiest way on is the menu:

    paredn
DONE
fi
