#!/bin/bash
# PAREDN station answers -- one file, read by every part of the station.
#
#   /etc/paredn/station.conf     mode 0600, owned by the station user
#
# Everything a volunteer is asked during setup is kept here, and the
# component configs (bpq32.cfg, SARA FM's settings, the webmail's
# paredn-config.txt) are generated FROM it. Nobody hand-edits bpq32.cfg.
#
# The file is KEY=value, one per line. It is parsed, never sourced: a
# config file should not be able to run commands.
#
# Secrets (passwords, passcodes) live in the same file because it is 0600
# and because splitting them across two files has never once stopped anyone
# pasting a password into a bug report. They are never echoed, never logged,
# and never printed by conf_show.

PAREDN_CONF_DIR="${PAREDN_CONF_DIR:-/etc/paredn}"
PAREDN_CONF="${PAREDN_CONF:-$PAREDN_CONF_DIR/station.conf}"

# keys whose value must never be printed, logged or shown in a menu
PAREDN_SECRET_KEYS="NODE_PASSWORD TELNET_PASSWORD CMS_PASSWORD APRS_PASSCODE SYSOP_PASSWORD HOTSPOT_PASSWORD"

declare -A PAREDN_CFG

conf_is_secret() {
    case " $PAREDN_SECRET_KEYS " in *" $1 "*) return 0 ;; *) return 1 ;; esac
}

# Create the file if it is not there, and make sure it cannot be read by
# anyone else. Safe to call repeatedly.
conf_init() {
    local dir; dir="$(dirname "$PAREDN_CONF")"
    if [ ! -d "$dir" ]; then
        if ! mkdir -p "$dir" 2>/dev/null; then
            sudo mkdir -p "$dir" || return 1
            # made with sudo, so it belongs to root: hand it to the station
            # user, or nothing in it can be read back later.
            sudo chown "$(conf_owner)" "$dir" 2>/dev/null || true
        fi
    fi
    if [ ! -f "$PAREDN_CONF" ]; then
        { printf '# PAREDN station settings -- written by paredn-setup\n'; } > "$PAREDN_CONF" 2>/dev/null \
            || printf '# PAREDN station settings -- written by paredn-setup\n' | sudo tee "$PAREDN_CONF" >/dev/null \
            || return 1
    fi
    conf_protect
}

# Who the file should belong to: the person running setup, even when the
# directory had to be made with sudo. Under sudo that is the real user, not
# root.
conf_owner() { printf '%s' "${SUDO_USER:-$(id -un)}"; }

# 0600 always: this file holds the station's passwords. And owned by the
# station user, always -- a root-owned 0600 file can be written through sudo
# but not READ back, which looks exactly like a station with no settings.
conf_protect() {
    [ -f "$PAREDN_CONF" ] || return 0
    local who; who="$(conf_owner)"
    [ "$who" = root ] || [ -O "$PAREDN_CONF" ] || \
        sudo chown "$who" "$PAREDN_CONF" 2>/dev/null || true
    chmod 600 "$PAREDN_CONF" 2>/dev/null || sudo chmod 600 "$PAREDN_CONF" 2>/dev/null || true
}

# Read the file into PAREDN_CFG. Parsed line by line -- never sourced.
conf_load() {
    PAREDN_CFG=()
    [ -f "$PAREDN_CONF" ] || return 0
    # A file we cannot read would otherwise load as no settings at all, and
    # every later conf_get would hand back its default: a station that answered
    # every question and still says it has no callsign. So repair the ownership
    # and, if that is not possible, read it through sudo rather than return
    # silently empty.
    if [ ! -r "$PAREDN_CONF" ]; then
        conf_protect
        if [ ! -r "$PAREDN_CONF" ]; then
            if sudo -n true 2>/dev/null || sudo true 2>/dev/null; then
                local tmp; tmp="$(mktemp)" || return 1
                chmod 600 "$tmp"
                sudo cat "$PAREDN_CONF" > "$tmp" 2>/dev/null
                local keep="$PAREDN_CONF"
                PAREDN_CONF="$tmp"
                conf_load
                PAREDN_CONF="$keep"
                rm -f "$tmp"
                return 0
            fi
            echo "conf_load: cannot read $PAREDN_CONF -- settings will look empty" >&2
            return 1
        fi
    fi
    local line key val
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\r'}"                       # tolerate a file edited on Windows
        case "$line" in ''|'#'*) continue ;; esac
        case "$line" in *=*) : ;; *) continue ;; esac
        key="${line%%=*}"
        val="${line#*=}"
        key="$(printf '%s' "$key" | tr -d '[:space:]')"
        case "$key" in ''|*[!A-Za-z0-9_]*) continue ;; esac   # ignore anything odd
        PAREDN_CFG["$key"]="$val"
    done < "$PAREDN_CONF"
    return 0
}

# conf_get KEY [default]
conf_get() {
    local k="$1" d="${2-}"
    if [ -n "${PAREDN_CFG[$k]+set}" ] && [ -n "${PAREDN_CFG[$k]}" ]; then
        printf '%s' "${PAREDN_CFG[$k]}"
    else
        printf '%s' "$d"
    fi
}

conf_has() { [ -n "${PAREDN_CFG[$1]+set}" ] && [ -n "${PAREDN_CFG[$1]}" ]; }

# conf_set KEY VALUE -- updates in place, keeps the rest of the file, and
# rewrites through a temp file so an interrupted write cannot leave the
# station with half a config.
conf_set() {
    local k="$1" v="$2" tmp found=0 line
    case "$k" in ''|*[!A-Za-z0-9_]*) echo "conf_set: bad key '$k'" >&2; return 1 ;; esac
    v="${v//$'\n'/ }"                              # a value is one line
    PAREDN_CFG["$k"]="$v"
    conf_init || return 1
    tmp="$(mktemp)" || return 1
    chmod 600 "$tmp"
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\r'}"
        if [ "$found" = 0 ] && [ "${line%%=*}" = "$k" ] && [ "${line#*=}" != "$line" ]; then
            printf '%s=%s\n' "$k" "$v" >> "$tmp"; found=1
        else
            printf '%s\n' "$line" >> "$tmp"
        fi
    done < "$PAREDN_CONF"
    [ "$found" = 1 ] || printf '%s=%s\n' "$k" "$v" >> "$tmp"
    if cat "$tmp" > "$PAREDN_CONF" 2>/dev/null; then :; else sudo cp "$tmp" "$PAREDN_CONF" || { rm -f "$tmp"; return 1; }; fi
    rm -f "$tmp"
    conf_protect
}

conf_unset() {
    local k="$1" tmp line
    conf_init || return 1
    tmp="$(mktemp)" || return 1
    chmod 600 "$tmp"
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\r'}"
        [ "${line%%=*}" = "$k" ] && [ "${line#*=}" != "$line" ] && continue
        printf '%s\n' "$line" >> "$tmp"
    done < "$PAREDN_CONF"
    if cat "$tmp" > "$PAREDN_CONF" 2>/dev/null; then :; else sudo cp "$tmp" "$PAREDN_CONF"; fi
    rm -f "$tmp"
    unset 'PAREDN_CFG[$k]'
    conf_protect
}

# Print the settings for a human. Secrets show as "(set)" or "(not set)" --
# never the value, not even partially.
conf_show() {
    local k
    for k in $(printf '%s\n' "${!PAREDN_CFG[@]}" | sort); do
        if conf_is_secret "$k"; then
            if [ -n "${PAREDN_CFG[$k]}" ]; then printf '  %-22s (set)\n' "$k"; else printf '  %-22s (not set)\n' "$k"; fi
        else
            printf '  %-22s %s\n' "$k" "${PAREDN_CFG[$k]}"
        fi
    done
}

# conf_ask KEY "Question" [default] -- show the current value as the
# default, keep it on Enter.
conf_ask() {
    local k="$1" q="$2" d="${3-}" cur ans
    cur="$(conf_get "$k" "$d")"
    read -r -p "$q [${cur:-none}]: " ans
    [ -n "$ans" ] && cur="$ans"
    [ "$cur" = "none" ] && cur=""
    conf_set "$k" "$cur"
}

# conf_ask_secret KEY "Question" -- never echoes what is typed, and never
# shows the current value. Enter keeps what is already there.
conf_ask_secret() {
    local k="$1" q="$2" ans cur
    cur="$(conf_get "$k" "")"
    if [ -n "$cur" ]; then
        read -r -s -p "$q [unchanged]: " ans; echo
    else
        read -r -s -p "$q: " ans; echo
    fi
    [ -n "$ans" ] && conf_set "$k" "$ans"
}
