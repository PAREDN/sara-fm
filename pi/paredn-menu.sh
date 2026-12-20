#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 PAREDN / DW1IRF
#
# PAREDN station menu -- the front door for everything a station needs:
# installing it, changing a setting, checking it over, fixing the sound card,
# restarting a service, taking a backup.
#
#     bash paredn-menu.sh
#
# Written for a volunteer who has never used a terminal. Nothing here is
# destructive without asking, every item says what it is for, and the long
# jobs run in plain sight rather than behind a progress bar, because when an
# install stops, what it printed is the only thing that explains why.
#
# It uses whiptail when it is there (it is, on Raspberry Pi OS) and falls
# back to a numbered list when it is not, so this works over any connection.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"      # .../sara-fm/pi
SARA="$(cd "$HERE/.." && pwd)"                            # .../sara-fm
source "$HERE/lib/paredn-conf.sh"
# for st_capture_level, used by the sound-card item
source "$HERE/lib/paredn-selftest.sh" 2>/dev/null || true

TITLE="PAREDN station"

# 0.9.135: everything this menu installs, it installs from the copy it is
# itself running out of. That is right when the menu came from a freshly
# unzipped bundle, and quietly wrong otherwise: an operator who scp's a new
# zip, unzips it, and then runs the menu they are used to --
# ~/sara-fm/pi/paredn-menu.sh, the INSTALLED one -- would be reinstalling
# the version they already have, over the top of itself, and nothing would
# say so. The update would look like it worked and change nothing.
#
# So: look for an unzipped bundle newer than this copy, and offer it.
sara_version() {   # sara_version DIR -- 0.9.135, or nothing
    sed -n 's/^VERSION *= *"sara-fm-\([0-9.]*\)".*/\1/p' "$1/ofdm_core.py" 2>/dev/null | head -1
}
webmail_version() {   # webmail_version DIR -- 1.18.0, or nothing
    sed -n "s/.*APP_VERSION = '\([0-9.]*\)'.*/\1/p" "$1/app/proxy.js" 2>/dev/null | head -1
}

newer_bundle() {   # prints the path of a newer unzipped sara-fm, if there is one
    local mine best best_v d v
    mine="$(sara_version "$SARA")"; [ -n "$mine" ] || return 1
    best=""; best_v="$mine"
    for d in "$HOME"/paredn-station*/sara-fm "$HOME"/sara-fm "$HOME"/*/sara-fm; do
        [ -d "$d" ] || continue
        [ "$(cd "$d" && pwd)" = "$SARA" ] && continue
        v="$(sara_version "$d")"; [ -n "$v" ] || continue
        # The higher of the two version numbers, compared properly: 0.9.9
        # is older than 0.9.135, which a plain string compare gets wrong.
        [ "$(printf '%s\n%s\n' "$best_v" "$v" | sort -V | tail -1)" = "$v" ] || continue
        [ "$v" = "$best_v" ] && continue
        best="$(cd "$d" && pwd)"; best_v="$v"
    done
    [ -n "$best" ] || return 1
    printf '%s\t%s\t%s' "$best" "$best_v" "$mine"
}

# Where the other parts are. A bundle sets these; otherwise take the saved
# answers, then the usual places.
conf_load 2>/dev/null || true
WEBMAIL="${PAREDN_WEBMAIL_DIR:-$(conf_get WEBMAIL_DIR "$HOME/paredn-webmail")}"
LINBPQ="$(conf_get LINBPQ_DIR "$HOME/linbpq")"

# ----------------------------------------------------------------- plumbing
# PAREDN_PLAIN=1 forces the numbered list: for a terminal that draws boxes
# badly, a screen reader, or when copying a session into a bug report.
have_whiptail() {
    [ "${PAREDN_PLAIN:-0}" = 1 ] && return 1
    command -v whiptail >/dev/null 2>&1
}

# A box the user reads and dismisses.
# 0.9.139, field (DW1IRF-5): the "a newer station is unzipped" question
# appeared as
#
#     Everything this menu installs, it installs from its own folder -- so
#
# and stopped there. These boxes were a fixed 12 or 20 rows whatever was in
# them, so a longer message was silently cut off -- and the sentence that
# was lost is the one that says what happens if you answer No. A dialog
# that hides its own reasoning is worse than no dialog.
#
# Height from the text: wrapped line count, plus room for the border and
# the buttons, never taller than the terminal.
_box_rows() {   # _box_rows "text" WIDTH EXTRA
    local text="$1" w="$2" extra="$3" n=0 line len rows
    while IFS= read -r line; do
        len=${#line}
        if [ "$len" -le 0 ]; then n=$((n + 1)); else n=$(( n + (len + w - 1) / w )); fi
    done <<< "$text"
    n=$(( n + extra ))
    rows="$( (tput lines 2>/dev/null || echo 24) )"
    [ "$n" -gt $(( rows - 2 )) ] && n=$(( rows - 2 ))
    [ "$n" -lt 9 ] && n=9
    printf '%s' "$n"
}

ui_msg() {
    if have_whiptail; then whiptail --title "$TITLE" --msgbox "$1" "$(_box_rows "$1" 72 7)" 76
    else printf '\n%s\n\nPress Enter to go back. ' "$1"; read -r _ || true; fi
}

ui_yesno() {   # ui_yesno "Question"   -- 0 = yes
    if have_whiptail; then whiptail --title "$TITLE" --yesno "$1" "$(_box_rows "$1" 72 7)" 76
    else
        # printf, not read -p: bash prints a read prompt only to a terminal,
        # so a piped or logged session would ask nothing and look like it
        # decided on its own.
        local a
        printf '\n%s\n\n[y/N]: ' "$1" >&2
        read -r a
        case "$a" in [Yy]*) return 0 ;; *) return 1 ;; esac
    fi
}

# A file or a command's output.
#
# Short results go in a message box, long ones in a scrollable textbox.
# whiptail's textbox does not always close on Enter -- on some terminals the
# key goes to the scroller and the box looks frozen -- and a volunteer who
# cannot get out of a box has no way to tell that from a hung station. A
# msgbox always closes on Enter, so anything that fits in one goes there.
ui_text() {   # ui_text FILE "heading"
    if ! have_whiptail; then
        printf '\n'; cat "$1"
        printf '\nPress Enter to go back. '; read -r _ || true
        return 0
    fi
    local lines width
    lines="$(wc -l < "$1" 2>/dev/null || echo 999)"
    width="$(awk '{ if (length($0) > m) m = length($0) } END { print m + 0 }' "$1" 2>/dev/null || echo 999)"
    if [ "$lines" -le 16 ] && [ "$width" -le 72 ]; then
        whiptail --title "${2:-$TITLE}" --msgbox "$(cat "$1")" 22 76
    else
        # The way out goes in the title, where it cannot scroll away. Esc
        # first because that is what actually works: on DW1IRF-5's PuTTY,
        # Enter on a textbox did nothing at all and Esc closed it.
        whiptail --title "${2:-$TITLE}  --  press Esc to close" \
                 --ok-button "Close" --scrolltext --textbox "$1" 24 90
    fi
}

# Long jobs: clear the screen, run in the open, wait for the user. whiptail
# cannot show a running command's output, and hiding it is how people end up
# with a half-installed station and nothing to report.
run_visible() {   # run_visible "heading" command...
    local heading="$1"; shift
    clear
    printf '========================================================\n  %s\n========================================================\n\n' "$heading"
    "$@"
    local rc=$?
    printf '\n--------------------------------------------------------\n'
    if [ "$rc" = 0 ]; then printf '  Finished.\n'
    else printf '  Stopped with an error (code %s). What it printed above says why.\n' "$rc"; fi
    printf '  Press Enter to go back to the menu. '
    read -r _
    return "$rc"
}

# Run something and show what it printed in a scrollable box. For quick
# things, where a cleared screen would be more jarring than useful.
run_quiet() {   # run_quiet "heading" command...
    local heading="$1"; shift
    local out; out="$(mktemp)"
    "$@" > "$out" 2>&1
    local rc=$?
    ui_text "$out" "$heading"
    rm -f "$out"
    return "$rc"
}

installed() {   # installed sara|linbpq|webmail
    case "$1" in
        sara)    [ -f "$SARA/ofdm_core.py" ] && systemctl list-unit-files 2>/dev/null | grep -q '^sara-fm.service' ;;
        linbpq)  [ -x "$LINBPQ/linbpq" ] ;;
        webmail) [ -f "$WEBMAIL/app/proxy.js" ] && systemctl list-unit-files 2>/dev/null | grep -q '^paredn-webmail.service' ;;
    esac
}

station_ready() { [ -n "$(conf_get CALLSIGN '')" ] && [ -f "$LINBPQ/bpq32.cfg" ]; }

my_ip() { hostname -I 2>/dev/null | awk '{print $1}'; }

# --------------------------------------------------------------- the actions
do_install_all() {
    local script="$SARA/../install.sh"            # the bundle's own installer
    if [ -f "$script" ]; then
        ui_yesno "Install the whole station: the modem, the node and mailbox, the mail page, then the setup questions.

About half an hour on a fresh Pi, most of it downloads. You will be asked for your sudo password and then for your station's settings.

Go ahead?" || return 0
        run_visible "Installing the whole station" bash "$script"
    else
        # No bundle here: run the parts in the order that matters.
        ui_yesno "Install the whole station, part by part: the modem, the node and mailbox, the mail page, then the setup questions.

Go ahead?" || return 0
        local call; call="$(conf_get CALLSIGN '')"
        if [ -z "$call" ]; then
            if have_whiptail; then
                call="$(whiptail --title "$TITLE" --inputbox "Your callsign, no SSID (e.g. DW1IRF):" 10 60 3>&1 1>&2 2>&3)" || return 0
            else
                read -r -p "Your callsign, no SSID: " call
            fi
        fi
        call="$(printf '%s' "$call" | tr '[:lower:]' '[:upper:]')"
        [ -n "$call" ] || { ui_msg "No callsign given -- nothing done."; return 0; }
        run_visible "1 of 4 -- SARA FM, the modem"     bash "$SARA/pi/install_pi.sh" || return 1
        run_visible "2 of 4 -- LinBPQ, the node"       bash "$SARA/pi/install_linbpq.sh" "$call" || return 1
        if [ -d "$WEBMAIL" ]; then
            run_visible "3 of 4 -- PAREDN Webmail"     bash -c "cd '$WEBMAIL' && PAREDN_BUNDLE=1 bash linux/install.sh" || return 1
        else
            ui_msg "PAREDN Webmail is not unzipped at $WEBMAIL, so the mail page was skipped. Unzip it and install that part on its own."
        fi
        run_visible "4 of 4 -- your station's settings" bash "$SARA/pi/paredn-setup.sh"
    fi
}

# 0.9.135: a station's parts live at ~/sara-fm and ~/paredn-webmail, and the
# services point there. The bundle's install.sh copies them there as its
# first stage -- but updating ONE part from the menu did not, and both
# installers set up their service to run from whatever folder they were
# started in. So updating the modem from a freshly unzipped bundle pointed
# sara-fm.service at ~/paredn-station/sara-fm, the folder the install guide
# calls disposable, while ~/sara-fm sat at the old version. Delete the unzip
# folder afterwards, as the guide says you may, and the station stops.
#
# Now the part is put where it lives first, and installed from there.
# The version of whichever part this is, however it spells it.
part_version() {   # part_version DIR
    local v
    v="$(sara_version "$1")";    [ -n "$v" ] && { printf '%s' "$v"; return 0; }
    v="$(webmail_version "$1")"; [ -n "$v" ] && { printf '%s' "$v"; return 0; }
    return 1
}

sync_part() {   # sync_part SOURCE DEST NAME -- prints the dir to install from
    local src="$1" dest="$2" name="$3"
    if [ "$(cd "$src" 2>/dev/null && pwd)" = "$(cd "$dest" 2>/dev/null && pwd)" ]; then
        printf '%s' "$dest"; return 0
    fi

    # 0.9.150, field (DW1IRF-5): a webmail unzipped straight into place was
    # quietly overwritten by the older copy inside the bundle folder, because
    # the menu installs from the bundle it is running out of. The operator
    # updated, saw the old version number, and had no way to know why.
    #
    # Going backwards is sometimes deliberate, so this asks rather than
    # refuses -- but it never happens without being seen.
    local have want
    have="$(part_version "$dest" 2>/dev/null)"
    want="$(part_version "$src" 2>/dev/null)"
    if [ -n "$have" ] && [ -n "$want" ] && [ "$have" != "$want" ] &&
       [ "$(printf '%s\n%s\n' "$have" "$want" | sort -V | tail -1)" = "$have" ]; then
        # 0.9.243, field (DW3IRF): sync_part runs inside $( ), so whiptail's screen
        # went into the captured path ("cd: ...: File name too long") -- the
        # question is drawn on stderr (the terminal), not into the capture
        ui_yesno "$name on this station is NEWER than the one about to be installed.

    installed   $have   ($dest)
    installing  $want   ($src)

This menu installs from its own folder, so a part you unzipped straight
into place is about to be replaced by the older one that came with this
bundle.

Go back to $want anyway?" >&2 || { printf '%s' "$dest"; return 1; }
    fi
    mkdir -p "$dest" || return 1
    # Over the top: the bundle carries no settings or address book, so an
    # existing station keeps both.
    #
    # Except the virtual environment, which must NOT be copied. It is not
    # relocatable: venv/bin/pip is a script carrying the absolute path of
    # the python that built it, so a copied one works only until the folder
    # it came from is deleted. The installer builds it where it belongs.
    # Same for node_modules and __pycache__ -- all three are rebuilt.
    ( cd "$src" && tar -cf - \
        --exclude=./venv --exclude=./node_modules --exclude='*/__pycache__' . ) |
      ( cd "$dest" && tar -xf - ) || return 1
    printf '%s' "$dest"
}

do_install_part() {
    local pick
    pick="$(ui_menu "Install or update one part" \
        "Use this when you are updating a station that already works, or when installing everything stopped partway." \
        sara    "SARA FM -- the modem $(installed sara    && echo '(installed)')" \
        linbpq  "LinBPQ -- the node and mailbox $(installed linbpq  && echo '(installed)')" \
        webmail "PAREDN Webmail -- the mail page $(installed webmail && echo '(installed)')" \
        back    "Back")" || return 0
    case "$pick" in
        sara)   local sdir
                sdir="$(sync_part "$SARA" "$HOME/sara-fm" "SARA FM")" || {
                    ui_msg "Could not copy SARA FM to $HOME/sara-fm. Nothing was changed."; return 0; }
                run_visible "SARA FM" bash "$sdir/pi/install_pi.sh" ;;
        linbpq) local call; call="$(conf_get CALLSIGN '')"
                [ -n "$call" ] || { ui_msg "Answer the setup questions first -- LinBPQ needs your callsign."; return 0; }
                run_visible "LinBPQ" bash "$SARA/pi/install_linbpq.sh" "$call" ;;
        webmail)
                [ -d "$WEBMAIL" ] || { ui_msg "PAREDN Webmail is not at $WEBMAIL. Unzip it there, or set WEBMAIL_DIR in the settings."; return 0; }
                local wdir
                wdir="$(sync_part "$WEBMAIL" "$HOME/paredn-webmail" "PAREDN Webmail")" || {
                    ui_msg "Could not copy PAREDN Webmail to $HOME/paredn-webmail. Nothing was changed."; return 0; }
                run_visible "PAREDN Webmail" bash -c "cd '$wdir' && PAREDN_BUNDLE=1 bash linux/install.sh" ;;
    esac
}

do_settings()  { run_visible "Station settings" bash "$SARA/pi/paredn-setup.sh"; }
do_selftest()  { run_quiet   "Checking the station over" bash "$SARA/pi/paredn-selftest.sh"; }

# The two sound-card faults every new station has, with the commands run for
# them rather than printed at them.
do_sound() {
    local card dev
    card="$(arecord -l 2>/dev/null | awk -F'[ :]' '/USB/{print $2; exit}')"
    [ -n "$card" ] || card="$(arecord -l 2>/dev/null | awk -F'[ :]' '/^card/{print $2; exit}')"
    [ -n "$card" ] || { ui_msg "No capture device found. Is the sound interface plugged in?"; return 0; }
    dev="$(arecord -l 2>/dev/null | grep "^card $card" | head -1)"

    ui_yesno "Sound card $card:
  $dev

This will:
  * turn Auto Gain Control OFF   (it ruins reception)
  * set PCM playback to 100%     (so transmit audio is not padded)
  * save the mixer so it survives a reboot

Receive and transmit levels themselves are set on SARA FM's own page, not here.

Go ahead?" || return 0

    local out; out="$(mktemp)"
    {
        if amixer -c "$card" sget 'Auto Gain Control' >/dev/null 2>&1; then
            amixer -c "$card" sset 'Auto Gain Control' off 2>&1 | tail -2
            echo "-- Auto Gain Control: off"
        else
            echo "-- this card has no Auto Gain Control setting, nothing to turn off"
        fi
        if [ -f "$HOME/sara-fm/ra-board-levels.state" ]; then
            # 0.9.246: SARA FM keeps this station's own levels -- put those back
            # rather than forcing PCM to 100% over a level chosen on purpose
            alsactl -f "$HOME/sara-fm/ra-board-levels.state" restore "$card" 2>&1 | tail -2
            echo "-- levels: put back to the ones SARA FM keeps for this station"
        elif amixer -c "$card" sget PCM >/dev/null 2>&1; then
            amixer -c "$card" sset PCM 100% 2>&1 | tail -2
            echo "-- PCM playback: 100%"
        else
            echo "-- this card has no PCM playback control"
        fi
        # v0.9.128: AGC off is only half of it. Field (DW1IRF-5): with Mic
        # left at its maximum, open-squelch hiss alone pinned the input at
        # 99% and nothing decoded for hours. So measure, and say what the
        # number means, rather than leaving the volunteer to find out on air.
        pct="$(st_capture_level "$card" 2>/dev/null)"
        case "$pct" in
            ''|busy) echo "-- capture level: not measured (the modem is using the card)" ;;
            *) echo "-- capture level: ${pct}% of full scale right now"
               if [ "$pct" -ge 90 ]; then
                   echo "   TOO HOT -- it is clipping, and a clipped preamble never decodes."
                   echo "   Turn it down:  amixer -c $card sset Mic 30%"
               elif [ "$pct" -ge 40 ]; then
                   echo "   Hot. With the squelch open this should be 10-15%, not ${pct}%."
                   echo "   Turn it down:  amixer -c $card sset Mic 30%"
               elif [ "$pct" -le 1 ]; then
                   echo "   Silent -- normal with the squelch closed. Open it and look again."
               else
                   echo "   Healthy: hiss low, with room for a signal above it (aim 25-40% on a signal)."
               fi ;;
        esac
        if sudo alsactl store 2>&1; then echo "-- mixer saved"; else echo "-- could not save the mixer"; fi
    } > "$out" 2>&1
    ui_text "$out" "Sound card"
    rm -f "$out"
}

do_services() {
    local pick
    while :; do
        pick="$(ui_menu "Services" "The three programs a station runs." \
            status  "Are they running?" \
            restart "Restart all three, in the right order" \
            logsara "Recent SARA FM log" \
            logbpq  "Recent LinBPQ log" \
            logmail "Recent webmail log" \
            back    "Back")" || return 0
        case "$pick" in
            status)  run_quiet "Services" bash -c 'for s in sara-fm linbpq paredn-webmail; do printf "== %s\n" "$s"; systemctl status "$s" --no-pager -n 0 2>&1 | sed -n "2,4p"; echo; done' ;;
            restart) run_visible "Restarting" bash -c '
                        set -e
                        sudo systemctl restart sara-fm   && echo "[OK] sara-fm"
                        echo "waiting five seconds -- LinBPQ dials the modem KISS port"; sleep 5
                        sudo systemctl restart linbpq    && echo "[OK] linbpq"
                        sudo systemctl restart paredn-webmail && echo "[OK] paredn-webmail"' ;;
            logsara) run_quiet "SARA FM log"  journalctl -u sara-fm -n 200 --no-pager ;;
            logbpq)  run_quiet "LinBPQ log"   journalctl -u linbpq -n 200 --no-pager ;;
            logmail) run_quiet "Webmail log"  journalctl -u paredn-webmail -n 200 --no-pager ;;
            back|"") return 0 ;;
        esac
    done
}

# Small, private, and the thing that turns a dead card into an afternoon
# rather than a lost station.
do_backup() {
    local pick
    pick="$(ui_menu "Backup" \
        "The settings and the address book -- a few kilobytes. Not the card image." \
        save    "Save a backup to ~/paredn-backup.tgz" \
        restore "Put a saved backup back" \
        back    "Back")" || return 0
    case "$pick" in
        save)
            local out; out="$(mktemp)"
            {
                rm -rf "$HOME/paredn-backup"; mkdir -p "$HOME/paredn-backup"
                sudo cp "$PAREDN_CONF" "$HOME/paredn-backup/" 2>/dev/null && echo "station.conf"
                sudo chown "$(id -un)" "$HOME/paredn-backup/station.conf" 2>/dev/null
                for f in bpq32.cfg linmail.cfg; do
                    cp "$LINBPQ/$f" "$HOME/paredn-backup/" 2>/dev/null && echo "$f"
                done
                cp "$WEBMAIL/app/paredn-config.txt" "$HOME/paredn-backup/" 2>/dev/null && echo "paredn-config.txt"
                cp -r "$WEBMAIL/app/data" "$HOME/paredn-backup/" 2>/dev/null && echo "address book"
                cp "$SARA"/*.json "$HOME/paredn-backup/" 2>/dev/null && echo "modem settings"
                tar czf "$HOME/paredn-backup.tgz" -C "$HOME" paredn-backup && chmod 600 "$HOME/paredn-backup.tgz"
                echo; echo "Saved: $HOME/paredn-backup.tgz"
            } > "$out" 2>&1
            ui_text "$out" "Backup saved"
            rm -f "$out"
            ui_msg "Now copy it off the Pi and keep it somewhere private -- it holds your passwords:

    scp $(id -un)@$(my_ip):~/paredn-backup.tgz ."
            ;;
        restore)
            [ -f "$HOME/paredn-backup.tgz" ] || { ui_msg "No ~/paredn-backup.tgz here. Copy one over first:

    scp paredn-backup.tgz $(id -un)@$(my_ip):~/"; return 0; }
            ui_yesno "Put the saved settings back from ~/paredn-backup.tgz?

Your callsign, passwords, ports, partners and gateways come back as they were. The configs are then written from them." || return 0
            run_visible "Restoring" bash -c '
                set -e
                cd "$HOME"; tar xzf paredn-backup.tgz
                sudo mkdir -p "$(dirname "'"$PAREDN_CONF"'")"
                sudo cp paredn-backup/station.conf "'"$PAREDN_CONF"'"
                sudo chown "$(id -un)" "'"$PAREDN_CONF"'"; sudo chmod 600 "'"$PAREDN_CONF"'"
                [ -d paredn-backup/data ] && cp -r paredn-backup/data "'"$WEBMAIL"'/app/" || true
                if [ -f paredn-backup/linmail.cfg ]; then
                    sudo systemctl stop linbpq 2>/dev/null || true
                    cp paredn-backup/linmail.cfg "'"$LINBPQ"'/"
                fi
                echo "Settings restored. Writing the configs from them:"
                bash "'"$SARA"'/pi/paredn-setup.sh" --apply'
            ;;
    esac
}

do_pages() {
    local ip; ip="$(my_ip)"; [ -n "$ip" ] || ip="<this-pi>"
    ui_msg "Open these from a phone or PC on the same network:

  Modem   http://$ip:$(conf_get SARA_WEB_PORT 8090)/
          sound device, levels, ping, Auto-Tune

  Node    http://$ip:$(conf_get BPQ_HTTP_PORT 8080)/
          LinBPQ's own pages: mail management, forwarding

  Mail    http://$ip:$(conf_get WEBMAIL_PORT 3000)/
          the phone-friendly mail page

Sign in to the mail page with your callsign and the mail password from the setup questions."
}

# ------------------------------------------------------------------ the menu
# 0.9.135: the station's own Wi-Fi, for a deployment with no router. One
# radio means it is either joining a network or being one, so this is where
# the operator switches between the two without a terminal.
do_wifi() {
    local on ssid state
    on="$(conf_get HOTSPOT_ENABLE 0)"
    ssid="$(conf_get HOTSPOT_SSID "PAREDN-$(conf_get CALLSIGN STATION)")"
    if systemctl is-active --quiet paredn-hotspot.timer 2>/dev/null; then
        if nmcli -t -f NAME connection show --active 2>/dev/null | grep -qx paredn-hotspot; then
            state="Right now this station IS the Wi-Fi \"$ssid\".
Phones join it and open http://10.42.0.1:3000/
There is no internet while it is, so mail moves by radio only."
        else
            state="Armed. On a network now; becomes \"$ssid\" if none is in range."
        fi
    elif [ "$on" = 1 ]; then
        state="Asked for in the settings, but not installed yet."
    else
        state="Off. This station will never be its own Wi-Fi."
    fi
    local pick
    pick="$(ui_menu "Field Wi-Fi" "$state" \
        arm    "Set up / update the station's own Wi-Fi" \
        now    "Become the Wi-Fi now (for a deployment)" \
        rejoin "Rejoin the normal Wi-Fi" \
        off    "Turn this off" \
        back   "Back")" || return 0
    case "$pick" in
        # 0.9.142, field (DW1IRF-5): "it doesn't say anything, as if nothing
        # happened" -- because nothing did. run_visible takes a HEADING and
        # then the command, and all four of these passed the command as the
        # heading, leaving nothing to run. The menu printed a banner, ran an
        # empty command, and reported "Finished." A menu item that silently
        # does nothing while claiming success is the worst of tonight's
        # faults, and it was mine, in code I shipped an hour ago.
        arm)    run_visible "Setting up the station's own Wi-Fi" \
                    bash "$SARA/pi/install_hotspot.sh" ;;
        now)    ui_yesno "This station is about to become its own Wi-Fi.

It has one radio, so it will LEAVE the network it is on now. If you are
connected over that network, this will cut you off.

To get back: join the station's Wi-Fi and use http://10.42.0.1:3000/,
or reboot the Pi and it rejoins the normal Wi-Fi after 45 seconds.

Become the Wi-Fi now?" || return 0
                run_visible "Becoming the station's own Wi-Fi" \
                    sudo HOTSPOT_FORCE=1 /usr/local/sbin/paredn-hotspot-watch ;;
        # 0.9.145, field (DW1IRF-5): "Rejoin" dropped the hotspot and the
        # hotspot came straight back. The watcher runs every 30 seconds; it
        # woke during the gap before NetworkManager had joined anything,
        # saw no network, and did exactly what it is built to do. Rejoining
        # was fighting the watchdog.
        #
        # So hold the watcher off while the radio changes hands, and only
        # let it go once there is a network -- or, if none was found, leave
        # it off and say so, rather than silently flipping back and leaving
        # the operator wondering whether they pressed the wrong thing.
        rejoin) run_visible "Rejoining the normal Wi-Fi" bash -c '
                    set -u
                    echo "Holding the field Wi-Fi watcher while the radio changes over..."
                    sudo systemctl stop paredn-hotspot.timer 2>/dev/null
                    sudo nmcli connection down paredn-hotspot 2>/dev/null
                    sudo nmcli device connect wlan0 2>/dev/null
                    echo "Waiting for a known network (up to ${PAREDN_REJOIN_WAIT:-45} seconds)..."
                    for i in $(seq ${PAREDN_REJOIN_WAIT:-45}); do
                        # One question, asked once: which wireless network are
                        # we on that is not our own hotspot? Asking in two
                        # calls let the hotspot itself count as success.
                        net="$(nmcli -t -f NAME,TYPE connection show --active 2>/dev/null |
                               grep ":802-11-wireless" | cut -d: -f1 |
                               grep -vx "paredn-hotspot" | head -1)"
                        if [ -n "$net" ]; then
                            echo
                            echo "[OK] joined \"$net\"."
                            echo "     This station is at $(hostname -I | awk "{print \$1}")"
                            sudo systemctl start paredn-hotspot.timer 2>/dev/null
                            exit 0
                        fi
                        printf "."; sleep 1
                    done
                    echo
                    echo "[!!] No known Wi-Fi was found in ${PAREDN_REJOIN_WAIT:-45} seconds."
                    echo "     The field Wi-Fi watcher is left OFF, so the hotspot will"
                    echo "     not come back on its own and you can keep working."
                    echo "     Turn it on again from this menu, or reboot, once the"
                    echo "     normal network is in range."' ;;
        off)    conf_set HOTSPOT_ENABLE 0 >/dev/null
                run_visible "Turning the field Wi-Fi off" bash -c \
                    'sudo systemctl disable --now paredn-hotspot.timer; sudo nmcli connection down paredn-hotspot 2>/dev/null; true' ;;
        back|"") return 0 ;;
    esac
}

# ui_menu "heading" "blurb" tag1 label1 tag2 label2 ... -- prints the tag
ui_menu() {
    local heading="$1" blurb="$2"; shift 2
    if have_whiptail; then
        local n=$(( $# / 2 ))
        whiptail --title "$TITLE -- $heading" --notags --menu "$blurb" \
                 $(( n + 9 )) 76 "$n" "$@" 3>&1 1>&2 2>&3
        return $?
    fi
    # Plain numbered list. Everything the user reads goes to stderr, because
    # this function's stdout is the chosen tag.
    local -a tags=() labels=()
    while [ "$#" -gt 1 ]; do tags+=("$1"); labels+=("$2"); shift 2; done
    printf '\n== %s\n%s\n\n' "$heading" "$blurb" >&2
    local i
    for i in "${!tags[@]}"; do printf '  %2d) %s\n' "$(( i + 1 ))" "${labels[$i]}" >&2; done
    local sel
    printf '\nChoose: ' >&2
    read -r sel
    case "$sel" in
        ''|*[!0-9]*) return 1 ;;
    esac
    [ "$sel" -ge 1 ] && [ "$sel" -le "${#tags[@]}" ] || return 1
    printf '%s' "${tags[$(( sel - 1 ))]}"
}

main_menu() {
    local pick state
    while :; do
        conf_load 2>/dev/null || true
        # 0.9.141: the versions, on the menu. Checking what a station is
        # actually running meant quitting to the shell and typing two
        # commands -- and after an update that is the first thing anyone
        # wants to know. The modem's is asked of the RUNNING process, not
        # read off the disk: tonight's whole mess was a disk that said one
        # thing and a process doing another.
        local _run _mv _wv
        _run="$(curl -s -m 2 "http://127.0.0.1:$(conf_get SARA_WEB_PORT 8090)/api/state" 2>/dev/null |
                sed -n 's/.*"version": *"sara-fm-\([0-9.]*\)".*/\1/p' | head -1)"
        _mv="$(sara_version "$HOME/sara-fm")"
        _wv="$(sed -n "s/.*APP_VERSION = '\([0-9.]*\)'.*/\1/p" \
               "$HOME/paredn-webmail/app/proxy.js" 2>/dev/null | head -1)"
        local _vers="modem ${_run:-${_mv:-?}}"
        [ -n "$_run" ] && [ -n "$_mv" ] && [ "$_run" != "$_mv" ] &&
            _vers="modem $_run running, $_mv on disk -- restart it"
        [ -n "$_wv" ] && _vers="$_vers | webmail $_wv"

        if station_ready; then
            state="Station: $(conf_get CALLSIGN) -- installed."
        elif installed sara || installed linbpq || installed webmail; then
            state="Station: partly installed. \"Install everything\" picks up where it stopped."
        else
            state="Station: nothing installed yet. Start with \"Install everything\"."
        fi
        # The versions go on every state: after an install of any kind,
        # what is actually running is the first thing anyone wants.
        [ -n "${_run}${_mv}${_wv}" ] && state="$state
$_vers"
        pick="$(ui_menu "main menu" "$state" \
            install  "Install everything  (a new station, start to finish)" \
            part     "Install or update one part" \
            settings "Station settings  (callsign, radio, ports, partners)" \
            check    "Check the station over" \
            sound    "Check and fix the sound card  (AGC, levels, clipping)" \
            wifi     "Field Wi-Fi  (be its own network when there is none)" \
            services "Services and logs" \
            backup   "Backup and restore" \
            pages    "Where to open the station's pages" \
            quit     "Quit")" || return 0
        case "$pick" in
            install)  do_install_all ;;
            part)     do_install_part ;;
            settings) do_settings ;;
            check)    do_selftest ;;
            sound)    do_sound ;;
            wifi)     do_wifi ;;
            services) do_services ;;
            backup)   do_backup ;;
            pages)    do_pages ;;
            quit|"")  clear; return 0 ;;
        esac
    done
}

# --------------------------------------------------------------------- start
[ "$(id -u)" -ne 0 ] || { printf 'Run this as your normal user, not with sudo.\nIt asks for sudo where it needs it.\n' >&2; exit 1; }

# 0.9.144, field (DW1IRF-5, over SSH from cmd.exe): "nothing is happening,
# just a blinking cursor". The menu WAS running -- it was asking whether to
# install a newer version -- but the window had not drawn yet, so there was
# a question on the screen that could not be seen and could only be answered
# blind. On a slow link the first draw takes a moment, and silence is
# indistinguishable from a hung command, so the operator runs it again and
# now has two menus reading the same keyboard.
#
# One line, before anything slow, so there is always something to see.
printf 'PAREDN station menu -- starting...\n'

if [ "${PAREDN_PLAIN:-0}" = 1 ]; then
    printf 'Plain numbered list (PAREDN_PLAIN=1).\n\n'
elif ! have_whiptail; then
    printf 'whiptail is not installed, so this will use a plain numbered list.\n'
    printf 'For the nicer menu:  sudo apt install -y whiptail\n\n'
fi

# An unzipped bundle newer than this copy: offer to hand over to it, since
# installing from here would reinstall what is already on the station.
if [ "${PAREDN_NO_HANDOVER:-0}" != 1 ] && _nb="$(newer_bundle)"; then
    IFS=$'\t' read -r _nb_dir _nb_ver _my_ver <<<"$_nb"
    if ui_yesno "A newer PAREDN station is unzipped and waiting.

    this menu   $_my_ver   ($SARA)
    unzipped    $_nb_ver   ($_nb_dir)

Everything this menu installs, it installs from its own folder -- so
updating from here would put $_my_ver back on the station, not $_nb_ver.

Answering Yes switches to it AND installs it. Nothing else on the
station is touched, and your settings are kept.

Update this station to $_nb_ver now?"; then
        # 0.9.140, field (DW1IRF-5): this used to hand over to the newer
        # menu and stop there -- so an operator who said Yes, reasonably
        # reading it as "yes, update me", got a menu that looked identical
        # and a station still on the old version. It happened three
        # releases running, and each time the only sign was a version
        # number checked by hand afterwards.
        #
        # Now Yes means what it looks like it means: hand over, and go
        # straight into installing the part this menu is for.
        PAREDN_HANDOVER_INSTALL=1 exec bash "$_nb_dir/pi/paredn-menu.sh" "$@"
    fi
fi

# Arrived here from the question above: do the install the operator asked
# for, then drop into the menu as usual.
#
# 0.9.149, field (DW1IRF-5): "I updated to version 0.9.148 but my Webmail
# still have the old buttons." Of course it did -- this installed the modem
# and stopped, while the question above said "Update this station to
# 0.9.149 now?". A station is both parts, and a bundle carries both, so an
# operator who answers Yes to that has every reason to expect both.
#
# Half an update is the worst kind: the version on the menu says the new
# number, so there is nothing to suggest anything was missed.
if [ "${PAREDN_HANDOVER_INSTALL:-0}" = 1 ]; then
    export PAREDN_HANDOVER_INSTALL=0
    sdir="$(sync_part "$SARA" "$HOME/sara-fm" "SARA FM")" &&
        run_visible "SARA FM" bash "$sdir/pi/install_pi.sh"

    # The webmail too, when the bundle this menu came from carries a newer
    # one. Left alone when it does not, so updating the modem alone stays
    # quick.
    _wm_src="$(cd "$SARA/../paredn-webmail" 2>/dev/null && pwd)"
    if [ -n "$_wm_src" ] && [ -d "$_wm_src" ]; then
        _wm_new="$(webmail_version "$_wm_src")"
        _wm_now="$(webmail_version "$HOME/paredn-webmail")"
        # 0.9.243, field (DW3IRF): only a NEWER one. A bundle without a webmail left
        # an old bundle's 1.21.0 in ~/paredn-station, and "different" offered to
        # put it over the station's 1.32.0.
        if [ -n "$_wm_new" ] && [ "$_wm_new" != "$_wm_now" ] &&
           [ "$(printf '%s\n%s\n' "${_wm_now:-0}" "$_wm_new" | sort -V | tail -1)" = "$_wm_new" ]; then
            wdir="$(sync_part "$_wm_src" "$HOME/paredn-webmail" "PAREDN Webmail")" &&
                run_visible "PAREDN Webmail ${_wm_now:-none} -> $_wm_new" \
                    bash -c "cd '$wdir' && PAREDN_BUNDLE=1 bash linux/install.sh"
        fi
    fi
fi

main_menu
