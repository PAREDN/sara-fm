#!/usr/bin/env bash
# PAREDN's VerityRF for SARA FM on a Raspberry Pi (v0.9.224)
#
# Builds PAREDN's VerityRF (0.1.28-paredn.2 or later: VARA FM ping, VARA Tune,
# the shared radio lock) on the Pi itself and puts it where SARA FM looks:
# ~/sara-fm/verityrf/verityrf. Run once, and again for a new VerityRF.
#
#   1. Copy the VerityRF source zip to the Pi, e.g.
#        scp verityrf-0.1.28-paredn.2-source.zip YOURUSER@<pi-address>:~/
#   2. bash ~/sara-fm/pi/build_verityrf_pi.sh ~/verityrf-0.1.28-paredn.2-source.zip
#
# It installs Rust (rustup, for this user only) and the ALSA / udev headers,
# then builds without Hamlib and without PulseAudio (a Pi with SARA FM uses
# ALSA): about 30-60 minutes on a Pi 4, longer on a Pi 3. A Pi with less than
# 3 GB of memory gets a temporary swap file for the build, removed afterwards.
set -euo pipefail

SRC="${1:-}"
SARA="${SARA_DIR:-$HOME/sara-fm}"
WORK="${VRF_BUILD_DIR:-$HOME/verityrf-build}"
SWAP=/var/tmp/verityrf-build.swap

say() { printf '\n== %s\n' "$*"; }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

[ -n "$SRC" ] || die "give the VerityRF source: the zip (verityrf-...-source.zip) or its unpacked folder"
[ -d "$SARA" ] || die "SARA FM not found in $SARA (set SARA_DIR=...)"

case "$(uname -m)" in
  aarch64) say "64-bit Raspberry Pi OS (aarch64)";;
  armv7l)  say "32-bit Raspberry Pi OS (armv7l): this works, but slower to build; 64-bit is the one tested";;
  armv6l)  die "a Pi 1 / Zero (armv6) is too slow to build VerityRF and run SARA FM's VARA mode";;
  *)       say "not a Pi ($(uname -m)) -- building for this machine anyway";;
esac

say "Packages: build tools, ALSA and udev headers"
sudo apt-get update -qq
sudo apt-get install -y -qq build-essential pkg-config libasound2-dev libudev-dev curl unzip

if ! command -v cargo >/dev/null 2>&1 && [ ! -x "$HOME/.cargo/bin/cargo" ]; then
  say "Rust (rustup, for this user)"
  curl -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain none
fi
# shellcheck disable=SC1091
. "$HOME/.cargo/env"

say "Source"
rm -rf "$WORK"
mkdir -p "$WORK"
if [ -d "$SRC" ]; then
  cp -a "$SRC"/. "$WORK"/
else
  unzip -q "$SRC" -d "$WORK"
  inner="$(find "$WORK" -mindepth 1 -maxdepth 1 -type d | head -1)"
  [ -n "$inner" ] && [ -f "$inner/Cargo.toml" ] && WORK="$inner"
fi
[ -f "$WORK/Cargo.toml" ] || die "no Cargo.toml in the VerityRF source ($SRC)"
grep -q 'paredn' "$WORK/crates/verityrf/Cargo.toml" || die "this is not PAREDN's VerityRF (no 'paredn' in its version)"

mem_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
made_swap=0
if [ "$mem_mb" -lt 3000 ] && [ ! -f "$SWAP" ]; then
  say "Only ${mem_mb} MB of memory: a 3 GB swap file for the build"
  sudo fallocate -l 3G "$SWAP" && sudo chmod 600 "$SWAP" && sudo mkswap -q "$SWAP" && sudo swapon "$SWAP" && made_swap=1
fi
cleanup() { if [ "$made_swap" = 1 ]; then sudo swapoff "$SWAP" || true; sudo rm -f "$SWAP"; fi; }
trap cleanup EXIT

say "Building (rustup fetches the compiler named in rust-toolchain.toml first) -- this takes a while"
cd "$WORK"
jobs=2
[ "$mem_mb" -lt 3000 ] && jobs=1
[ "$mem_mb" -ge 6000 ] && jobs=4
# 0.9.225 (DW3IRF, a 2 GB Pi 4): the last step -- the verityrf program itself, with
# thin LTO and debug info -- ran out of memory. Here: no debug info, no LTO, and the
# program split into more pieces, which needs far less memory and runs about as fast.
export CARGO_PROFILE_RELEASE_DEBUG=0 CARGO_PROFILE_RELEASE_LTO=false CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16
VERITYRF_NO_HAMLIB=1 CARGO_BUILD_JOBS=$jobs \
  cargo build --release -p verityrf --no-default-features --features cpal,serial,cm108

BIN="$WORK/target/release/verityrf"
[ -x "$BIN" ] || die "the build made no verityrf"
ver="$("$BIN" --version 2>/dev/null || true)"
case "$ver" in *paredn*) ;; *) die "built, but it doesn't say paredn: $ver";; esac

say "Installing into $SARA/verityrf"
mkdir -p "$SARA/verityrf"
install -m 0755 "$BIN" "$SARA/verityrf/verityrf"
for f in LICENSE PAREDN-CHANGES.md; do [ -f "$WORK/$f" ] && cp "$WORK/$f" "$SARA/verityrf/"; done
"$SARA/verityrf/verityrf" --no-config --print-config 2>/dev/null | grep -q radio_lock \
  && echo "  shared radio lock: yes" || echo "  WARNING: no radio lock in this VerityRF"
echo "  $ver"
echo "  sound cards VerityRF sees:"
"$SARA/verityrf/verityrf" --list-devices 2>/dev/null | sed 's/^/    /' | head -20 || true

say "Done. SARA FM uses it from its next start: sudo systemctl restart sara-fm"
echo "  The build folder $WORK can be deleted (rm -rf \"$WORK\") to free about 2 GB."
