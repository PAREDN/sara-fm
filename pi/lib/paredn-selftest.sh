#!/bin/bash
# PAREDN station self-test.
#
# Every check here exists because something went wrong on a real station.
# A volunteer with a go-kit should be able to run one command and be told,
# in plain words, what is not right and what to do about it -- rather than
# discovering it during an activation.
#
# Exit status: 0 if nothing FAILED (warnings are allowed), 1 otherwise.

ST_PASS=0; ST_WARN=0; ST_FAIL=0
ST_GREEN=''; ST_RED=''; ST_AMBER=''; ST_OFF=''
if [ -t 1 ]; then ST_GREEN=$'\033[32m'; ST_RED=$'\033[31m'; ST_AMBER=$'\033[33m'; ST_OFF=$'\033[0m'; fi

st_pass() { ST_PASS=$((ST_PASS+1)); printf '  %s[ ok ]%s %s\n' "$ST_GREEN" "$ST_OFF" "$1"; }
st_warn() { ST_WARN=$((ST_WARN+1)); printf '  %s[note]%s %s\n' "$ST_AMBER" "$ST_OFF" "$1"
            [ -n "${2-}" ] && printf '         %s\n' "$2"; return 0; }
st_fail() { ST_FAIL=$((ST_FAIL+1)); printf '  %s[FAIL]%s %s\n' "$ST_RED" "$ST_OFF" "$1"
            [ -n "${2-}" ] && printf '         %s\n' "$2"; return 0; }
st_head() { printf '\n== %s\n' "$1"; }

st_have()    { command -v "$1" >/dev/null 2>&1; }
st_active()  { systemctl is-active --quiet "$1" 2>/dev/null; }
st_enabled() { systemctl is-enabled --quiet "$1" 2>/dev/null; }
st_listening() { ss -ltn 2>/dev/null | grep -qE "[:.]$1 "; }

# ---------------------------------------------------------------- sound card
st_check_audio() {
    st_head "Sound card"
    if ! st_have arecord; then
        st_warn "arecord is not installed, so the sound card cannot be checked" \
                "sudo apt-get install -y alsa-utils"
        return
    fi
    local cards
    cards="$(arecord -l 2>/dev/null | grep -c '^card ')"
    if [ "${cards:-0}" -eq 0 ]; then
        st_fail "no capture device found" \
                "Plug the radio interface in, then: arecord -l"
        return
    fi
    st_pass "$cards capture device(s) present"

# Two seconds of what the sound card is delivering, as a percentage of full
# scale. Prints "busy" when something else holds the card, and nothing at all
# when the tools to measure are missing -- a self-test that guesses at levels
# is worse than one that stays quiet.
st_capture_level() {
    local card="$1"
    command -v arecord >/dev/null 2>&1 || return 0
    command -v python3 >/dev/null 2>&1 || return 0
    local raw; raw="$(mktemp)"
    if ! timeout 6 arecord -D "plughw:${card},0" -f S16_LE -r 48000 -c 1 -d 2 -t raw \
            > "$raw" 2>/dev/null; then
        rm -f "$raw"
        printf 'busy'
        return 0
    fi
    [ -s "$raw" ] || { rm -f "$raw"; printf 'busy'; return 0; }
    python3 - "$raw" <<'PYEOF'
import array, sys
a = array.array("h")
with open(sys.argv[1], "rb") as fh:
    data = fh.read()
a.frombytes(data[:len(data) // 2 * 2])
print(int(round(max((abs(v) for v in a), default=0) / 32767 * 100)))
PYEOF
    rm -f "$raw"
}

    # The USB interface, not the Pi's own audio
    local card
    card="$(arecord -l 2>/dev/null | grep -i -m1 'USB' | sed -n 's/^card \([0-9]\+\).*/\1/p')"
    [ -n "$card" ] || { st_warn "no USB audio interface found -- is this station using one?"; return; }
    st_pass "USB audio interface is card $card"

    local mix; mix="$(amixer -c "$card" 2>/dev/null)"
    [ -n "$mix" ] || { st_warn "could not read the mixer for card $card"; return; }

    # Auto Gain Control chases the signal and wrecks a decode
    if printf '%s' "$mix" | grep -qi 'Auto Gain Control'; then
        if printf '%s' "$mix" | grep -A4 -i 'Auto Gain Control' | grep -q '\[on\]'; then
            st_fail "Auto Gain Control is ON -- it will ruin reception" \
                    "amixer -c $card set 'Auto Gain Control' off && sudo alsactl store"
        else
            st_pass "Auto Gain Control is off"
        fi
    fi

    # v0.9.128: what is ACTUALLY arriving. Field (DW1IRF-5, two hours of it):
    # AGC off was not enough -- Mic sat at +23 dB and open-squelch hiss alone
    # pinned the input at 99% of full scale. A clipped preamble is rejected as
    # low_preamble_snr, so the station looked deaf while transmitting fine,
    # and every counter pointed somewhere else. The mixer settings cannot show
    # this; only the samples can.
    local capture_pct
    capture_pct="$(st_capture_level "$card")"
    case "$capture_pct" in
        busy)
            st_warn "capture level not measured -- the modem is using the card" \
                    "stop it first: sudo systemctl stop sara-fm" ;;
        "") : ;;   # no arecord or no python3: say nothing rather than guess
        *)
            local mic_cmd="amixer -c $card sset Mic 30% && sudo alsactl store"
            if [ "$capture_pct" -ge 90 ]; then
                st_fail "the input is at ${capture_pct}% of full scale with no signal -- it is clipping" \
                        "turn the capture gain DOWN: $mic_cmd"
            elif [ "$capture_pct" -ge 40 ]; then
                st_warn "the input is at ${capture_pct}% of full scale with no signal -- that is hot" \
                        "a real signal has no room above it: $mic_cmd"
            elif [ "$capture_pct" -le 1 ]; then
                # A closed squelch really is silent, so this is a note, not a
                # fault: it only matters if it stays silent with the squelch
                # open, which is the test to suggest rather than assume.
                st_warn "the sound card is silent (${capture_pct}%) -- normal with the squelch closed" \
                        "open the squelch and run this again; still silent means the lead or the interface"
            else
                st_pass "capture level ${capture_pct}% of full scale with no signal (room for a signal above it)"
            fi ;;
    esac

    # A PCM pad quietly costs 20 dB of transmit audio
    local pcm_db
    pcm_db="$(printf '%s' "$mix" | sed -n '/Simple mixer control .PCM./,/^Simple/p' \
             | grep -o '\[-\?[0-9.]\+dB\]' | head -1 | tr -d '[]dB')"
    # 0.9.246: SARA FM keeps this station's own levels (ra-board-levels.state) and
    # puts them back after a replug, so a lowered PCM there is a choice, not a pad.
    local kept_file; kept_file="$(conf_get SARA_DIR "$HOME/sara-fm")/ra-board-levels.state"
    if [ -n "$pcm_db" ] && [ -f "$kept_file" ]; then
        st_pass "PCM playback is ${pcm_db} dB (SARA FM keeps this station's levels and restores them)"
    elif [ -n "$pcm_db" ]; then
        if awk "BEGIN{exit !($pcm_db <= -3)}"; then
            st_warn "PCM playback is ${pcm_db} dB -- transmit audio is being padded" \
                    "amixer -c $card set PCM 100% && sudo alsactl store"
        else
            st_pass "PCM playback level is ${pcm_db} dB"
        fi
    fi
    # 0.9.146, field (DW1IRF-5): after a hard power-off the station came back
    # deaf, because the capture level had gone back to what was LAST SAVED --
    # not what the operator had set. This check used only to confirm the file
    # existed, which it did, so it passed while the saved level was still the
    # old one. Existing is not the same as current.
    if ! [ -f /var/lib/alsa/asound.state ]; then
        st_warn "mixer settings are not saved and will be lost on reboot" "sudo alsactl store"
    else
        # Both sides as the RAW mixer value, which is the only number the
        # two sources share -- amixer shows a percentage as well, the state
        # file does not, and comparing one against the other would cry wolf.
        local live_raw saved_raw live_pct
        live_raw="$(st_mic_raw "$(printf '%s' "$mix")" live)"
        saved_raw="$(st_mic_raw "$(cat /var/lib/alsa/asound.state 2>/dev/null)" saved)"
        live_pct="$(printf '%s' "$mix" | sed -n "/Simple mixer control .Mic./,/^Simple/p" |
                    grep -o '\[[0-9]\+%\]' | head -1 | tr -d '[]%')"
        if [ -n "$live_raw" ] && [ -n "$saved_raw" ] && [ "$live_raw" != "$saved_raw" ]; then
            st_fail "the capture level you are running is not the one that was saved -- a power cut brings the saved one back" \
                    "save what you are running now: sudo alsactl store"
        elif [ -n "$live_raw" ] && [ -n "$saved_raw" ]; then
            st_pass "the capture level${live_pct:+ (${live_pct}%)} is saved, so a reboot restores it"
        fi
    fi
}

# The microphone capture level as ALSA's own raw number, read out of
# either `amixer` output or a saved state file. One question in two
# shapes: what is the card set to, and what will it come back at? Prints
# nothing when it cannot tell, so the caller stays quiet rather than
# inventing a difference and sending someone to fix what is not broken.
st_mic_raw() {
    local text="$1" kind="${2:-live}"
    if [ "$kind" = saved ]; then
        # control.N { ... name 'Mic Capture Volume' ... value.0 23 ... }
        printf '%s' "$text" | awk "
            /name .Mic Capture Volume./ { want = 1; next }
            want && /value(\\.[0-9]+)? / {
                v = \$NF; gsub(/[^0-9]/, \"\", v); if (v != \"\") { print v; exit }
            }
            want && /^[[:space:]]*}/ { want = 0 }"
    else
        # Front Left: Capture 23 [72%] [12.00dB] [on]
        #
        # NOT "Limits: Capture 0 - 32", which sits above it and would read
        # as a level of 0 -- caught by the test, and it would have reported
        # every healthy station as mis-saved. The channel lines are the ones
        # where the number is followed by a bracket.
        printf '%s' "$text" | sed -n "/Simple mixer control .Mic./,/^Simple/p" |
            grep -v 'Limits:' | grep -o 'Capture [0-9]\+ \[' |
            head -1 | awk '{print $2}'
    fi
}

# ----------------------------------------------------------------------- PTT
st_check_ptt() {
    st_head "PTT"
    local method; method="$(conf_get PTT_METHOD "")"
    case "$method" in
        cm108|CM108|"")
            if ! lsusb 2>/dev/null | grep -qiE '0d8c:|1209:7388'; then
                # nothing plugged in: say so once, and do not go on to fail
                # every check that depends on hardware that is not there
                st_warn "no CM108 interface seen on USB -- is it plugged in?" "lsusb"
                return
            fi
            st_pass "a CM108-type interface is present"
            if ls /dev/hidraw* >/dev/null 2>&1; then
                st_pass "HID device nodes exist"
            else
                st_warn "no /dev/hidraw* -- PTT may not key"
            fi
            if ls /etc/udev/rules.d/*sara* >/dev/null 2>&1; then
                st_pass "the udev rule for PTT is installed"
            else
                st_fail "the interface is present but its udev rule is not -- PTT will be refused" \
                        "Re-run the SARA FM installer (pi/install_pi.sh)"
            fi
            ;;
        gpio|GPIO) st_pass "PTT is set to GPIO pin $(conf_get PTT_GPIO 17)" ;;
        vox|VOX)   st_warn "PTT is VOX -- fine for a test, poor for a node" ;;
        *)         st_warn "PTT method '$method' is not one this test knows" ;;
    esac
}

# ------------------------------------------------------------------ services
st_check_services() {
    st_head "Services"
    local svc
    for svc in sara-fm linbpq paredn-webmail; do
        if ! systemctl list-unit-files 2>/dev/null | grep -q "^${svc}.service"; then
            st_warn "$svc is not installed"
            continue
        fi
        if st_active "$svc"; then st_pass "$svc is running"
        else st_fail "$svc is not running" "sudo systemctl status $svc"; fi
        st_enabled "$svc" || st_warn "$svc will not start at boot" "sudo systemctl enable $svc"
    done

    # A station that keeps restarting is a station that keeps going off the air
    if systemctl list-unit-files 2>/dev/null | grep -q '^linbpq.service'; then
        local n
        n="$(journalctl -u linbpq --since '1 hour ago' --no-pager 2>/dev/null | grep -c 'Scheduled restart job')"
        if [ "${n:-0}" -ge 3 ]; then
            st_fail "LinBPQ has restarted ${n} times in the last hour" \
                    "journalctl -u linbpq -n 50 --no-pager -a"
        elif [ "${n:-0}" -gt 0 ]; then
            st_warn "LinBPQ restarted ${n} time(s) in the last hour"
        else
            st_pass "LinBPQ has not restarted in the last hour"
        fi
    fi
}

# --------------------------------------------------------------------- ports
st_check_ports() {
    st_head "Ports"
    if ! st_have ss; then st_warn "ss is not available, skipping port checks"; return; fi
    local kiss web mail sara
    kiss="$(conf_get KISS_PORT 8105)"; web="$(conf_get BPQ_HTTP_PORT 8080)"
    mail="$(conf_get WEBMAIL_PORT 3000)"; sara="$(conf_get SARA_WEB_PORT 8090)"
    local p n
    for p in "$sara:SARA FM web page" "$kiss:SARA FM KISS port" "$web:LinBPQ web page" "$mail:webmail"; do
        n="${p%%:*}"
        if st_listening "$n"; then st_pass "${p#*:} is listening on $n"
        else st_warn "nothing is listening on $n (${p#*:})"; fi
    done
}

# ------------------------------------------------------- KISS link SARA<->BPQ
st_check_kiss() {
    st_head "LinBPQ to SARA FM"
    local log
    log="$(ls -t "$(conf_get SARA_DIR "$HOME/sara-fm")"/logs/*.log 2>/dev/null | head -1)"
    if [ -z "$log" ]; then st_warn "no SARA FM log found to check the KISS link"; return; fi
    local last
    last="$(grep -a 'KISS client' "$log" 2>/dev/null | tail -1)"
    case "$last" in
        *connected*) st_pass "a KISS client is connected to SARA FM" ;;
        *disconnected*) st_fail "the last KISS event was a disconnect -- LinBPQ is not on the modem" \
                                "sudo systemctl restart linbpq" ;;
        *) st_warn "no KISS client has connected yet" ;;
    esac
}

# ------------------------------------------------------------- Winlink forms
st_check_forms() {
    st_head "Winlink forms"
    # LinBPQ 6.0.26.1 segfaults in DisplayWebForm when these are missing, and
    # takes the node, the BBS and the KISS link down with it. Found the hard
    # way at DW1IRF-5 on 2026-11-12.
    local bpq; bpq="$(conf_get LINBPQ_DIR "$HOME/linbpq")"
    [ -d "$bpq" ] || { st_warn "no LinBPQ directory at $bpq"; return; }
    local d ok=1
    for d in Standard_Templates Local_Templates; do
        if [ -d "$bpq/$d" ]; then st_pass "$d exists"
        else
            ok=0
            st_fail "$bpq/$d is missing -- LinBPQ will CRASH when a Winlink form is opened" \
                    "mkdir -p '$bpq/$d'"
        fi
    done
    if [ "$ok" = 1 ] && [ -z "$(ls -A "$bpq/Standard_Templates" 2>/dev/null)" ]; then
        st_warn "Standard_Templates is empty -- forms will not render when received" \
                "Copy them from PAREDN Webmail's app/Templates folder"
    fi
}

# ------------------------------------------------------------ mail settings
st_check_mail() {
    st_head "Mail settings"
    local bpq lm; bpq="$(conf_get LINBPQ_DIR "$HOME/linbpq")"; lm="$bpq/linmail.cfg"
    [ -f "$lm" ] || { st_warn "no linmail.cfg -- the mailbox has not been set up"; return; }

    # LinBPQ stores the Winlink password and the mail password in clear in
    # this file, and writes it world-readable. Every gateway has the same.
    local mode; mode="$(stat -c '%a' "$lm" 2>/dev/null)"
    case "$mode" in
        600|400) st_pass "linmail.cfg is private" ;;
        *) st_fail "linmail.cfg is mode $mode and holds your Winlink password in clear" \
                   "chmod 600 '$lm' '$bpq/bpq32.cfg'" ;;
    esac

    # An operator record with no RMS flags cannot send email, and says nothing
    # about it -- the message simply never leaves.
    local call; call="$(conf_get CALLSIGN '')"
    if [ -n "$call" ] && grep -q "^[[:space:]]*$call[[:space:]]*=" "$lm" 2>/dev/null; then
        st_pass "$call has a mail user record"
    elif [ -n "$call" ]; then
        st_fail "$call has no user record in Mail Management -- you cannot log in or send" \
                "Mail Mgmt > Users: add $call with BBS, Permit Email, RMS Express User, Poll RMS"
    fi

    # 0.9.184, field (DW1IRF Pi): this said "email has no way out" on a station
    # whose RMS entry held a six-gateway chain and was dialling DV1UK-10 at
    # that moment. TOCalls = "RMS" says an entry carries mail bound for email,
    # and THREE entries claimed it: DU3FS, RMS, and *4I1JKA. The two decoys
    # were gateways that had acquired partner entries of their own, each
    # inheriting TOCalls with no script. DU3FS sits first in the file, so the
    # old "first match within six lines" read the decoy and never reached the
    # real entry.
    #
    # The entry NAMED RMS is the one that matters, wherever it sits and
    # whatever else claims the same TOCalls. Read it by name.
    #
    # (The decoys are still worth removing -- an entry that claims email and
    # cannot dial will hold mail for ever if LinBPQ ever picks it -- but that
    # is a warning below, not a reason to call a working station broken.)
    _rms_entry_script() {
        awk '
          /^[[:space:]]*\*?[A-Za-z0-9][A-Za-z0-9._-]*[[:space:]]*:[[:space:]]*$/ {
              n=$0; sub(/^[[:space:]]*\*?/,"",n); sub(/[[:space:]]*:[[:space:]]*$/,"",n);
              cur=toupper(n); next }
          cur=="RMS" && /ConnectScript[[:space:]]*=/ {
              s=$0; sub(/.*ConnectScript[[:space:]]*=[[:space:]]*"/,"",s);
              sub(/"[[:space:]]*;[[:space:]]*$/,"",s); print s; exit }
        ' "$1" 2>/dev/null
    }
    if grep -q 'TOCalls *= *"RMS"' "$lm" 2>/dev/null; then
        if [ -z "$(_rms_entry_script "$lm")" ]; then
            st_fail "the RMS forwarding entry has no connect script -- email has no way out" \
                    "Mail Mgmt > Forwarding > RMS: add C 1 <gateway>"
        else
            st_pass "an RMS forwarding entry is set up"
            # 0.9.134, field (DW1IRF-5): a script ending "C 1 RMS". RMS names
            # the entry, not a station, so that line is a connect that can
            # only fail -- and last in the script, it is the one the cycle
            # ends on. The same goes for a gateway written without its SSID.
            local _rms_script _bad
            # 0.9.184: read by entry name, as above -- and split on "|" too.
            # A config this script generates separates the lines with \r\n,
            # but one BPQ32 has saved itself uses "|", and DW1IRF's did:
            # "C 1 DV1UK-10|ELSE|PAUSE 5|C 1 DX1FLR-10|...". Splitting on
            # \r\n alone leaves that as a single line, so only the FIRST
            # gateway was ever checked and a bad call later in the chain --
            # the exact thing this test exists to catch -- went unseen.
            _rms_script="$(_rms_entry_script "$lm")"
            _bad="$(printf '%s' "$_rms_script" | tr '|' '\n' | tr '\\r\\n' '\n\n' |
                    sed -n 's/^[[:space:]]*C[[:space:]]\{1,\}[0-9]\{1,\}[[:space:]]\{1,\}\([A-Z0-9-]*\).*/\1/p' |
                    grep -vE '^[A-Z0-9]+-[0-9]+$' | tr '\n' ' ')"
            if [ -n "$(printf '%s' "$_bad" | tr -d ' ')" ]; then
                st_fail "the RMS connect script calls ${_bad% } -- not a station that can answer" \
                        "Mail Mgmt > Forwarding > RMS: delete that line (and the ELSE/PAUSE above it). Gateways are callsigns with an SSID, e.g. DV1UK-10"
            fi
        fi
    else
        st_warn "no RMS forwarding entry -- this station cannot send email, only packet mail" \
                "Mail Mgmt > Forwarding: add an entry named RMS"
    fi

    # 0.9.120: LinBPQ keeps a forwarding entry only while a user record of
    # the same name exists. Without one the entry is in the file, looks right
    # in an editor, and is simply not there when the node runs -- which is how
    # a station ends up unable to send email with an RMS entry on disk.
    local fwd_names user_names missing
    fwd_names="$(awk '/^BBSForwarding/{f=1;next} f&&/^};/{f=0} f&&/^  [A-Z0-9]+ *:/{gsub(/[ :]/,"");print}' "$lm" 2>/dev/null)"
    user_names="$(awk '/^BBSUsers/{u=1;next} u&&/^};/{u=0} u&&/^  [A-Z0-9]+ *=/{sub(/ *=.*/,"");gsub(/ /,"");print}' "$lm" 2>/dev/null)"
    missing=""
    local nm
    for nm in $fwd_names; do
        printf '%s\n' "$user_names" | grep -qx "$nm" || missing="$missing $nm"
    done
    if [ -n "$missing" ]; then
        st_fail "forwarding entries LinBPQ will drop:${missing} -- each needs a user record" \
                "Mail Mgmt > Users: add${missing} with the BBS box ticked"
    elif [ -n "$fwd_names" ]; then
        st_pass "every forwarding entry has the user record it needs"
    fi

    # the H-Route decides where hierarchically addressed mail reaches you
    local hr; hr="$(grep -m1 'H-Route' "$lm" 2>/dev/null | sed 's/.*"#\?\([^"]*\)".*/\1/')"
    if [ -n "$hr" ]; then
        case "$hr" in
            *USA*|*NOAM*) st_warn "H-Route is $hr -- a default, probably not where this station is" \
                                  "Mail Mgmt > Configuration, e.g. NCR.LUZ.PHL.ASIA" ;;
            *) st_pass "H-Route is $hr" ;;
        esac
    fi
}

# -------------------------------------------------------------------- identity
st_check_identity() {
    st_head "Station"
    # Before anything else: can this user READ the settings at all? A
    # root-owned station.conf can be written through sudo and not read back,
    # and then every check below reports a station with no settings, whatever
    # is actually in the file. Say which it is.
    if [ -f "$PAREDN_CONF" ] && [ ! -r "$PAREDN_CONF" ]; then
        st_fail "$PAREDN_CONF cannot be read by $(id -un) -- your answers are in it, but nothing can read them" \
                "sudo chown $(id -un) $PAREDN_CONF, then run paredn-setup.sh and choose Write configs"
    fi
    local call; call="$(conf_get CALLSIGN "")"
    if [ -z "$call" ]; then
        st_fail "no callsign set" "paredn-setup, then Station identity"
    elif printf '%s' "$call" | grep -qiE 'changeme|^n0call'; then
        st_fail "the callsign is still a placeholder ($call)"
    else
        st_pass "callsign $call"
    fi
    local k
    for k in NODE_PASSWORD CMS_PASSWORD; do
        case "$(conf_get "$k" "")" in
            "")          st_warn "$k is not set" ;;
            *CHANGEME*)  st_fail "$k is still CHANGEME" ;;
            *)           st_pass "$k is set" ;;
        esac
    done
    # never print the value, only whether it looks real
    if [ -f "$PAREDN_CONF" ]; then
        local mode; mode="$(stat -c '%a' "$PAREDN_CONF" 2>/dev/null)"
        if [ "$mode" = "600" ]; then st_pass "the settings file is private (0600)"
        else st_fail "the settings file is mode $mode -- it holds passwords" "chmod 600 $PAREDN_CONF"; fi
    fi
}

# Disk and logging. A Pi has a card you can swap; a thin client such as a
# Wyse 3040 has 8 GB of eMMC soldered to the board, and a station writes logs
# every minute of every day. Filling that disk stops the node, and wearing it
# out ends the machine, so both are worth a look.
st_check_disk() {
    st_head "Disk and logs"
    local root_kb root_mb bpq; bpq="$(conf_get LINBPQ_DIR "$HOME/linbpq")"
    root_kb="$(df -Pk / 2>/dev/null | awk 'NR==2{print $4}')"
    root_mb=$(( ${root_kb:-0} / 1024 ))
    if [ "$root_mb" -lt 200 ]; then
        st_fail "only ${root_mb} MB free on / -- the node will stop when it fills" \
                "sudo journalctl --vacuum-size=50M; then remove what you can from $HOME"
    elif [ "$root_mb" -lt 800 ]; then
        st_warn "${root_mb} MB free on / -- worth watching on a small disk"
    else
        st_pass "${root_mb} MB free on /"
    fi

    # journald with no cap will happily grow to 10% of the disk.
    local cap=""
    [ -f /etc/systemd/journald.conf ] && \
        cap="$(grep -E '^[[:space:]]*SystemMaxUse=' /etc/systemd/journald.conf 2>/dev/null | tail -1)"
    if [ -d /etc/systemd/journald.conf.d ] && [ -z "$cap" ]; then
        cap="$(grep -rhE '^[[:space:]]*SystemMaxUse=' /etc/systemd/journald.conf.d 2>/dev/null | tail -1)"
    fi
    if [ -n "$cap" ]; then
        st_pass "the system log is capped (${cap#*=})"
    else
        local used; used="$(journalctl --disk-usage 2>/dev/null | grep -oE '[0-9.]+[KMG]' | tail -1)"
        st_warn "the system log has no size limit${used:+ (now $used)} -- it grows until the disk is tight" \
                "sudo mkdir -p /etc/systemd/journald.conf.d && printf '[Journal]\\nSystemMaxUse=100M\\n' | sudo tee /etc/systemd/journald.conf.d/paredn.conf && sudo systemctl restart systemd-journald"
    fi

    # And the node's own logs, which nothing rotates.
    if [ -d "$bpq/logs" ]; then
        local lkb; lkb="$(du -sk "$bpq/logs" 2>/dev/null | awk '{print $1}')"
        if [ "${lkb:-0}" -gt 512000 ]; then
            st_warn "LinBPQ's own logs are $(( lkb / 1024 )) MB in $bpq/logs" \
                    "delete the oldest: ls -t $bpq/logs | tail -n +30 | xargs -r -I{} rm $bpq/logs/{}"
        else
            st_pass "LinBPQ's logs are $(( ${lkb:-0} / 1024 )) MB"
        fi
    fi
}

# 0.9.135: the field Wi-Fi. A station that is meant to be its own network
# when there is none should say so before the day it is needed, not on it.
st_check_wifi() {
    [ "$(conf_get HOTSPOT_ENABLE 0)" = 1 ] || return 0
    st_head "Field Wi-Fi"
    if ! command -v nmcli >/dev/null; then
        st_fail "NetworkManager is not installed, so the station cannot be its own Wi-Fi" \
                "sudo apt-get install -y network-manager, then set it up from the menu"
        return
    fi
    local pw; pw="$(conf_get HOTSPOT_PASSWORD '')"
    if [ -z "$pw" ]; then
        st_warn "no password set -- the station's Wi-Fi would be open to anyone in range"
    elif [ "$pw" != open ] && [ "${#pw}" -lt 8 ]; then
        st_fail "the field Wi-Fi password is ${#pw} characters; Wi-Fi needs 8" \
                "Settings > Network and ports, set a longer one"
    fi
    if systemctl is-active --quiet paredn-hotspot.timer 2>/dev/null; then
        st_pass "field Wi-Fi armed as \"$(conf_get HOTSPOT_SSID "PAREDN-$(conf_get CALLSIGN STATION)")\""
    else
        st_fail "field Wi-Fi is asked for in the settings but not installed" \
                "Menu > Field Wi-Fi > Set up, or bash pi/install_hotspot.sh"
    fi
}

st_run_all() {
    printf 'PAREDN station self-test  --  %s\n' "$(date '+%Y-%m-%d %H:%M:%S %Z')"
    st_check_identity
    st_check_audio
    st_check_ptt
    st_check_services
    st_check_ports
    st_check_kiss
    st_check_forms
    st_check_mail
    st_check_wifi
    st_check_disk
    printf '\n----------------------------------------\n'
    printf '  %d ok, %d note(s), %d problem(s)\n' "$ST_PASS" "$ST_WARN" "$ST_FAIL"
    if [ "$ST_FAIL" -gt 0 ]; then
        printf '  Fix the problems above before relying on this station.\n'
        return 1
    fi
    printf '  Station looks ready.\n'
    return 0
}
