# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 PAREDN (Philippine Amateur Radio Emergency Data Network) / DW1IRF
"""A second copy of SARA FM for a station's second radio (v0.9.235).

DW1IRF: "How can we use SARA FM if we have 2 radios like in our DU3FS Gateway.
VHF and UHF" -- DU3FS, DV1UK, DV1OTT and 4I1JKA run two. One copy of SARA FM
runs one radio: its settings, levels, logs and single-copy check all belong
to its folder. The second radio's copy is the installed program copied to
C:\\SARA-FM-2, with station-radio.txt saying "2" (gateway_role): on its first
start it takes VARA port 8400 and the next KISS port, and on a gateway the
radio lock PAREDN-RADIO-2. Nothing of the first copy's own (settings, logs,
levels, chat) is copied -- the second radio has its own.

SARA-FM-Setup updates C:\\SARA-FM-2 too when it finds it.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

import gateway_role

# the first copy's own files and folders: not copied
SKIP_FILES = {"sara_pp_settings.json", gateway_role.RADIO_FILE, "unins000.exe", "unins000.dat"}
SKIP_DIRS = {"logs", "reports", "__pycache__"}
SKIP_EXT = (".log", ".bak", ".lock")

KEEP_RUNNING = "SARA-FM-keep-running.bat"
STARTUP_NAME = "SARA FM radio 2.bat"


def _skip(name: str, is_dir: bool) -> bool:
    low = name.lower()
    if is_dir:
        return low in SKIP_DIRS
    return low in {f.lower() for f in SKIP_FILES} or low.endswith(SKIP_EXT) \
        or (low.startswith("sara_pp_") and low.endswith(".json"))


def keep_running_bat() -> str:
    return ("@echo off\r\n"
            "rem SARA FM for this station's second radio: started with Windows, and again if it crashes.\r\n"
            "cd /d \"%~dp0\"\r\n"
            ":loop\r\n"
            "\"%~dp0SARA-FM.exe\"\r\n"
            "if errorlevel 1 (\r\n"
            "  echo SARA FM stopped unexpectedly -- starting it again in 15 seconds.\r\n"
            "  timeout /t 15 /nobreak >nul\r\n"
            "  goto loop\r\n"
            ")\r\n")


def startup_dir(env=None) -> str:
    env = os.environ if env is None else env
    return os.path.join(env.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs", "Startup")


def make(src: str, dest: str, role: str = "volunteer", startup: bool = False, env=None) -> tuple:
    """Copy the program in src to dest for radio 2. -> (dest's SARA-FM.exe, problem or None)."""
    src, dest = os.path.abspath(src), os.path.abspath(dest)
    if os.path.normcase(src) == os.path.normcase(dest):
        return None, "This is already the second radio's folder."
    if os.path.isfile(os.path.join(dest, "sara_pp_settings.json")):
        return None, (f"{dest} already has a SARA FM with its own settings -- start that one "
                      f"(SARA-FM.exe there). Nothing was changed.")
    try:
        for root, dirs, files in os.walk(src):
            dirs[:] = [d for d in dirs if not (root == src and _skip(d, True))]
            rel = os.path.relpath(root, src)
            out = dest if rel == "." else os.path.join(dest, rel)
            os.makedirs(out, exist_ok=True)
            for f in files:
                if root == src and _skip(f, False):
                    continue
                shutil.copy2(os.path.join(root, f), os.path.join(out, f))
        with open(os.path.join(dest, gateway_role.RADIO_FILE), "w", encoding="utf-8") as fh:
            fh.write("2\n")
        with open(os.path.join(dest, gateway_role.ROLE_FILE), "w", encoding="utf-8") as fh:
            fh.write((role if role in gateway_role.ROLES else gateway_role.ROLE_VOLUNTEER) + "\n")
        if startup:
            with open(os.path.join(dest, KEEP_RUNNING), "w", encoding="ascii", newline="") as fh:
                fh.write(keep_running_bat())
            sd = startup_dir(env)
            os.makedirs(sd, exist_ok=True)
            with open(os.path.join(sd, STARTUP_NAME), "w", encoding="ascii", newline="") as fh:
                fh.write("@echo off\r\nrem SARA FM for the second radio (C:\\SARA-FM-2), started with Windows\r\n"
                         f"start \"\" /min \"{os.path.join(dest, KEEP_RUNNING)}\"\r\n")
    except OSError as e:
        return None, f"Could not copy SARA FM to {dest}: {e}"
    exe = os.path.join(dest, "SARA-FM.exe")
    return exe, None


def launch(exe: str):
    kw = {}
    if sys.platform.startswith("win"):
        kw["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0x8) | \
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
    subprocess.Popen([exe], cwd=os.path.dirname(exe), close_fds=True, **kw)
