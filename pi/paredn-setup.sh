#!/bin/bash
# PAREDN station setup.
#
#     bash pi/paredn-setup.sh
#
# First run walks through the questions. After that the same command opens a
# menu, so changing the radio later does not mean reinstalling anything.
#
# Everything is kept in /etc/paredn/station.conf and the component configs
# are generated from it -- nobody hand-edits bpq32.cfg.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/lib/paredn-conf.sh"
source "$HERE/lib/paredn-gen.sh"
source "$HERE/lib/paredn-selftest.sh"

BOLD=''; DIM=''; OFF=''
if [ -t 1 ]; then BOLD=$'\033[1m'; DIM=$'\033[2m'; OFF=$'\033[0m'; fi

say()  { printf '%s\n' "$*"; }
head2() { printf '\n%s%s%s\n' "$BOLD" "$*" "$OFF"; }
note() { printf '%s  %s%s\n' "$DIM" "$*" "$OFF"; }

yesno() {   # yesno "Question" [Y|N]
    local q="$1" d="${2:-Y}" a
    read -r -p "$q [$( [ "$d" = Y ] && echo 'Y/n' || echo 'y/N' )]: " a
    a="${a:-$d}"
    case "$a" in [Yy]*) return 0 ;; *) return 1 ;; esac
}

# ------------------------------------------------------------- the questions
ask_profile() {
    head2 "What is this station for?"
    say "  1) Go-kit / client   -- your own mail, out to the network's gateways."
    note "                         Nothing advertised, nobody else connects in."
    say "  2) Portable node     -- a hilltop or temporary digipeater others route through."
    say "  3) Full gateway      -- BBS, chat and RMS for the network."
    local cur sel
    cur="$(conf_get PROFILE client)"
    read -r -p "Choose [1-3, now: $cur]: " sel
    case "$sel" in
        1) conf_set PROFILE client ;;
        2) conf_set PROFILE portable ;;
        3) conf_set PROFILE gateway ;;
        "") : ;;
        *) say "  Not one of the three -- keeping $cur." ;;
    esac
    conf_load
}

ask_identity() {
    head2 "Your station"
    conf_ask CALLSIGN "Callsign (no SSID)" ""
    local call; call="$(conf_get CALLSIGN)"
    if [ -z "$call" ]; then say "  A callsign is needed before anything else works."; return 1; fi
    conf_set CALLSIGN "$(printf '%s' "$call" | tr '[:lower:]' '[:upper:]')"
    conf_ask LOCATOR "Grid square (e.g. PK04lx)" ""
    conf_ask OPERATOR_NAME "Your first name (shown on your mail)" ""
    conf_ask QTH "Town or city" ""
    # feeds both the node's H-Route and the mailbox's home BBS
    conf_ask HROUTE "Hierarchical route for your area" "NCR.LUZ.PHL.ASIA"
    conf_ask HOME_BBS "Your home BBS in full" "DV1UK.$(conf_get HROUTE NCR.LUZ.PHL.ASIA)"
    conf_load

    local profile; profile="$(conf_get PROFILE client)"
    if [ "$profile" = "client" ]; then
        # derive everything: the volunteer never sees an SSID
        conf_set NODE_SSID 7; conf_set BBS_SSID 4
        conf_set NODE_ALIAS "$(printf '%s' "$(conf_get CALLSIGN)" | cut -c1-6)"
        note "Mailbox $(gen_bbscall), node $(gen_nodecall) (not advertised)."
    else
        conf_ask NODE_ALIAS "Node alias (up to 6 characters)" "$(printf '%s' "$call" | cut -c1-6)"
        conf_ask BBS_SSID  "BBS SSID"  4
        conf_ask CHAT_SSID "Chat SSID" 12
        conf_ask NODE_SSID "Node SSID" 7
    fi
    conf_load

    head2 "Passwords"
    note "Typed blind, kept in $PAREDN_CONF (readable only by you), never shown again."
    conf_ask_secret NODE_PASSWORD   "Sysop password for the node"
    conf_ask_secret TELNET_PASSWORD "Password for logging into your own mail"
    conf_ask_secret CMS_PASSWORD    "Winlink password for $(conf_get CALLSIGN)"
    conf_load
}

ask_radio() {
    head2 "Radio interface"
    if command -v arecord >/dev/null 2>&1; then
        say "Capture devices seen:"; arecord -l 2>/dev/null | grep '^card ' | sed 's/^/    /'
    fi
    note "SARA FM's own web page picks the device and sets the levels."
    note "Open http://$(hostname -I 2>/dev/null | awk '{print $1}'):$(conf_get SARA_WEB_PORT 8090)/ then Setup."
    conf_ask PTT_METHOD "PTT: cm108, gpio or vox" "$(conf_get PTT_METHOD cm108)"
    [ "$(conf_get PTT_METHOD)" = "gpio" ] && conf_ask PTT_GPIO "GPIO pin for PTT" 17
    conf_load
}

ask_network() {
    head2 "Network"
    conf_ask SARA_WEB_PORT   "SARA FM web page port" 8090
    conf_ask KISS_PORT       "SARA FM KISS port (LinBPQ connects here)" 8105
    conf_ask BPQ_HTTP_PORT   "LinBPQ web page port" 8080
    conf_ask WEBMAIL_PORT    "Webmail port for phones" 3000
    local profile; profile="$(conf_get PROFILE client)"
    if [ "$profile" = "client" ]; then
        conf_set LOCALNET "127.0.0.1/32"
        note "Only this Pi may log in as sysop."
    else
        conf_ask LOCALNET "Networks allowed to log in as sysop" "127.0.0.1/32,192.168.0.0/16"
    fi

    # 0.9.135: in the field there is no router. With this on, a station that
    # finds none of its known networks becomes one itself, so phones can
    # still reach the mail page.
    note "In the field, with no Wi-Fi around, this station can be its own."
    note "Phones then join it and open http://10.42.0.1:3000/"
    conf_ask HOTSPOT_ENABLE   "Be its own Wi-Fi when there is none (1 yes, 0 no)" 1
    if [ "$(conf_get HOTSPOT_ENABLE 1)" = 1 ]; then
        conf_ask HOTSPOT_SSID "Name phones will see" "PAREDN-$(conf_get CALLSIGN STATION)"
        note "At least 8 characters, or the word open for no password at all."
        conf_ask HOTSPOT_PASSWORD "Password for that Wi-Fi" ""
        local hp; hp="$(conf_get HOTSPOT_PASSWORD '')"
        if [ -n "$hp" ] && [ "$hp" != open ] && [ "${#hp}" -lt 8 ]; then
            note "[!!] That is ${#hp} characters; Wi-Fi needs 8. Please set it again."
            conf_ask HOTSPOT_PASSWORD "Password for that Wi-Fi" ""
        fi
    fi
    conf_load
}

ask_forwarding() {
    head2 "Where your mail goes"
    # 0.9.134, field (DW1IRF-5): this example used to end "RMS:Check Email",
    # which reads as an instruction to put RMS in the list. RMS is the name of
    # the entry email leaves by, not a station anyone can call -- the next
    # question is where the gateways go.
    # 0.9.184, field (DW1IRF-5): this used to invite a LIST, and a list is
    # what caused the trouble. Every partner was written as able to carry
    # mail for the whole area, so one bulletin went on the air once per
    # partner. A client has one uplink -- its home BBS -- and that station
    # routes onward, which is what the hierarchical address is for.
    #
    # So the home BBS is now the default answer, already filled in from the
    # question above. Pressing Enter gives a correct client station, and the
    # volunteer who has a real reason for a second partner can still type
    # one. Every PAREDN station is in the mail page's dropdown either way:
    # the dropdown comes from the station list, not from this answer.
    local _home_bbs; _home_bbs="$(conf_get HOME_BBS '' | cut -d. -f1 | cut -d- -f1 |
        tr '[:lower:]' '[:upper:]')"
    note "The BBS that carries your packet mail onward -- normally just your"
    note "home BBS. Email goes in the next question, and the mail page lists"
    note "every PAREDN station whatever you answer here."
    note "Name it, e.g.  ${_home_bbs:-DV1UK}-4:Home BBS"
    note "A second one is only for a station that forwards for others."
    conf_ask FORWARD_PARTNERS "Forwarding partners" \
        "$([ -n "$_home_bbs" ] && printf '%s-4:Home BBS' "$_home_bbs")"
    note "And the RMS gateways that carry your email out, best first."
    note "Callsigns with their SSID, usually -10, e.g. DV1UK-10,DX1FLR-10"
    note "They are tried in turn, five seconds apart. Do not type RMS here."
    note "A VARA FM gateway (needs VerityRF built): VARA: in front, e.g. VARA:4I1JKA-10"
    conf_ask RMS_GATEWAYS "RMS gateways" ""
    conf_load
}

# ------------------------------------------------------------------- applying
apply_configs() {
    head2 "Writing the configs"
    local call; call="$(conf_get CALLSIGN)"
    if [ -z "$call" ]; then say "  No callsign yet -- nothing to write."; return 1; fi

    local bpq; bpq="$(conf_get LINBPQ_DIR "$HOME/linbpq")"
    if [ -d "$bpq" ]; then
        if gen_bpq32 | gen_write "$bpq/bpq32.cfg"; then
            say "  [OK] $bpq/bpq32.cfg  (previous kept as bpq32.cfg.bak)"
        else
            say "  [!!] could not write $bpq/bpq32.cfg"
        fi
        mkdir -p "$bpq/Standard_Templates" "$bpq/Local_Templates" 2>/dev/null && \
            say "  [OK] Winlink form directories"

        # LinBPQ owns linmail.cfg -- it rewrites it from memory as it runs.
        # So write one only when there is none, and never over a station's
        # own Mail Management settings.
        if [ -f "$bpq/linmail.cfg" ]; then
            note "linmail.cfg already exists -- left alone (LinBPQ owns it)."
            note "Mail Management settings stay as you set them."
        elif [ -n "$(conf_get RMS_GATEWAYS '')" ]; then
            if systemctl is-active --quiet linbpq 2>/dev/null; then
                sudo systemctl stop linbpq
                gen_linmail | gen_write "$bpq/linmail.cfg" && say "  [OK] $bpq/linmail.cfg"
                sudo systemctl start linbpq
            else
                gen_linmail | gen_write "$bpq/linmail.cfg" && say "  [OK] $bpq/linmail.cfg"
            fi
        else
            note "No gateways given, so no linmail.cfg written -- set them up in Mail Mgmt."
        fi
        # it holds the Winlink password in clear, as LinBPQ writes it
        chmod 600 "$bpq/linmail.cfg" "$bpq/bpq32.cfg" 2>/dev/null || true
    else
        note "LinBPQ is not installed at $bpq -- skipping bpq32.cfg"
    fi

    local wm; wm="$(conf_get WEBMAIL_DIR "$HOME/paredn-webmail")"
    if [ -d "$wm/app" ]; then
        if gen_webmail_config | gen_write "$wm/app/paredn-config.txt"; then
            say "  [OK] $wm/app/paredn-config.txt"
        fi
    else
        note "PAREDN Webmail is not installed at $wm -- skipping its config"
    fi

    if yesno "Restart the station's services now?" Y; then
        local s
        for s in sara-fm linbpq paredn-webmail; do
            systemctl list-unit-files 2>/dev/null | grep -q "^${s}.service" || continue
            sudo systemctl restart "$s" && say "  [OK] restarted $s"
            [ "$s" = "sara-fm" ] && sleep 5     # LinBPQ dials its KISS port
        done
    fi
}

# ---------------------------------------------------------------- first run
wizard() {
    cat <<'INTRO'

========================================================
  PAREDN station setup
========================================================
  Answer these once. Everything else is worked out from
  them, and you can change any of it later by running
  this again.
INTRO
    ask_profile
    ask_identity || return 1
    ask_radio
    ask_network
    ask_forwarding
    apply_configs

    head2 "Checking the station over"
    st_run_all || true
    cat <<INTRO

  Setup is done. Two things worth doing now:

    1. Open SARA FM at http://$(hostname -I 2>/dev/null | awk '{print $1}'):$(conf_get SARA_WEB_PORT 8090)/
       and set the sound device and levels. Aim for -12 dBFS on receive.
    2. Ping a station you can hear, and run Auto-Tune once.

  Run this command again any time to change a setting.
INTRO
}

# -------------------------------------------------------------------- menu
menu() {
    while true; do
        cat <<MENU

========================================================
  PAREDN station -- $(conf_get CALLSIGN '(no callsign)')  [$(conf_get PROFILE client)]
========================================================
  1) What this station is for
  2) Station identity and passwords
  3) Radio interface
  4) Network and ports
  5) Where mail goes
  6) Write configs and restart
  7) Check the station over
  8) Show all settings
  9) Quit
MENU
        local c; read -r -p "Choose [1-9]: " c
        case "$c" in
            1) ask_profile ;;
            2) ask_identity ;;
            3) ask_radio ;;
            4) ask_network ;;
            5) ask_forwarding ;;
            6) apply_configs ;;
            7) st_run_all || true ;;
            8) head2 "Settings"; conf_show ;;
            9|q|Q) return 0 ;;
            *) say "  1 to 9, please." ;;
        esac
    done
}

conf_init || { echo "Cannot write $PAREDN_CONF -- try: sudo $0"; exit 1; }
conf_load
[ -n "$(conf_get SARA_DIR '')" ]    || conf_set SARA_DIR "$(cd "$HERE/.." && pwd)"
[ -n "$(conf_get LINBPQ_DIR '')" ]  || conf_set LINBPQ_DIR "$HOME/linbpq"
[ -n "$(conf_get WEBMAIL_DIR '')" ] || conf_set WEBMAIL_DIR "$HOME/paredn-webmail"
conf_load

case "${1-}" in
    --check|--selftest) st_run_all ;;
    --apply)            apply_configs ;;
    --wizard)           wizard ;;
    "")  if conf_has CALLSIGN; then menu; else wizard; fi ;;
    *)   echo "usage: $0 [--wizard|--apply|--check]"; exit 2 ;;
esac
