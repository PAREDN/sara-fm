@echo off
REM ======================================================================
REM  build_exe.bat -- build the standalone SARA FM for Windows gateways.
REM
REM  Run ONCE per release on any Windows PC that has Python 3.12 installed
REM  (e.g. DW1IRF or K6IRF). It produces dist\SARA-FM\ and a ready-to-ship
REM  zip. Gateways that receive the zip need NO Python at all.
REM
REM  Usage:   build_exe.bat          (runs the 129-check self-test first)
REM           build_exe.bat notest   (skip the test suite, faster)
REM ======================================================================
setlocal
cd /d "%~dp0"

set PY=
python --version >nul 2>nul && set PY=python
if not defined PY ( py --version >nul 2>nul && set PY=py )
if not defined PY (
  echo ERROR: Python not found. Install Python 3.12 from python.org on THIS build PC.
  exit /b 1
)
echo Using: %PY%
%PY% --version

echo.
echo === Installing build requirements ===
%PY% -m pip install --upgrade pip || goto :fail
%PY% -m pip install -r requirements.txt pyinstaller || goto :fail

if /i not "%1"=="notest" (
  echo.
  echo === Running the offline test suite ^(a few minutes^) ===
  %PY% test_offline.py || ( echo TESTS FAILED -- not building. & goto :fail )
)

for /f "delims=" %%v in ('%PY% -c "import ofdm_core; print(ofdm_core.VERSION)"') do set VER=%%v

echo.
echo === Building %VER% ===
if exist build rmdir /s /q build
if exist dist\SARA-FM rmdir /s /q dist\SARA-FM
%PY% -m PyInstaller --noconfirm --clean --onedir --console --name SARA-FM ^
  --hidden-import hid --hidden-import serial --hidden-import serial.tools.list_ports --hidden-import fec_cc --hidden-import session_stats --hidden-import clock_stats --hidden-import caller_levels --hidden-import ping_window --hidden-import gauges --hidden-import chat --hidden-import chat_window --hidden-import ax25_term --hidden-import term_window --hidden-import term_core --hidden-import update_check --hidden-import baseline --hidden-import vara_mode --hidden-import vara_door --hidden-import vara_ping --hidden-import verityrf_setup --hidden-import verityrf_setup_window --hidden-import gateway_role --hidden-import radio_lock --hidden-import ptt_server --hidden-import second_radio --hidden-import aprs_afsk --hidden-import aprs_engine --hidden-import aprs_window --hidden-import aprs_map --hidden-import tomllib ^
  --exclude-module test_offline --exclude-module reedsolo ^
  sara_pingpong.py || goto :fail

copy /y README.md dist\SARA-FM\ >nul
copy /y HISTORY.md dist\SARA-FM\ >nul
copy /y LICENSE dist\SARA-FM\LICENSE.txt >nul
copy /y BPQ32.cfg.example dist\SARA-FM\ >nul
copy /y QUICKSTART_GATEWAY.txt dist\SARA-FM\ >nul
copy /y "SARA-FM Selftest.bat" dist\SARA-FM\ >nul

REM v0.9.253: APRS map symbols (aprs.fi set, github.com/hessu/aprs-symbols)
mkdir dist\SARA-FM\aprs_symbols 2>nul
xcopy /y /q "aprs_symbols\*" dist\SARA-FM\aprs_symbols\ >nul

REM v0.9.248: APRS -- Direwolf decodes, fed by SARA FM. Put the contents of Direwolf's
REM Windows release zip (https://github.com/wb2osz/direwolf/releases) in a "direwolf"
REM folder next to this file. Direwolf is GPL-2.0-or-later; it runs as its own program.
if not exist "direwolf\direwolf.exe" goto :nodw
mkdir dist\SARA-FM\direwolf 2>nul
xcopy /y /e /q "direwolf\*" dist\SARA-FM\direwolf\ >nul
if not exist "dist\SARA-FM\direwolf\SOURCE.txt" echo Dire Wolf, GPL-2.0-or-later. Source: https://github.com/wb2osz/direwolf> dist\SARA-FM\direwolf\SOURCE.txt
echo Direwolf included for APRS.
goto :dwdone
:nodw
echo WARNING: no direwolf\direwolf.exe next to build_exe.bat -- APRS will say Direwolf is missing.
:dwdone

REM v0.9.202: VerityRF's engine goes in with SARA FM, so VARA FM works out of the
REM box (Auto / VARA modes). Put the engine-only verityrf-windows-x86_64.zip's
REM contents in a "verityrf" folder next to this file, or have VerityRF installed.
REM VerityRF is GPL-3.0 like SARA FM: its source is at the address in SOURCE.txt.
set VRF=
if exist "verityrf\verityrf.exe" set VRF=verityrf\verityrf.exe
if not defined VRF if exist "%LOCALAPPDATA%\VerityRF\verityrf.exe" set VRF=%LOCALAPPDATA%\VerityRF\verityrf.exe
if not defined VRF goto :novrf
mkdir dist\SARA-FM\verityrf 2>nul
copy /y "%VRF%" dist\SARA-FM\verityrf\ >nul
REM v0.9.243 (4F1PUZ-10): verityrf.exe needs Microsoft's VCRUNTIME140.dll, which a fresh
REM Windows may lack ("VCRUNTIME140.dll was not found"). SARA FM's own build carries it;
REM a copy goes next to verityrf.exe, and from there to C:\VerityRF on a gateway.
if exist "dist\SARA-FM\_internal\VCRUNTIME140.dll" copy /y "dist\SARA-FM\_internal\VCRUNTIME140.dll" dist\SARA-FM\verityrf\ >nul
if not exist "dist\SARA-FM\verityrf\VCRUNTIME140.dll" if exist "dist\SARA-FM\VCRUNTIME140.dll" copy /y "dist\SARA-FM\VCRUNTIME140.dll" dist\SARA-FM\verityrf\ >nul
if not exist "dist\SARA-FM\verityrf\VCRUNTIME140.dll" if exist "%SystemRoot%\System32\vcruntime140.dll" copy /y "%SystemRoot%\System32\vcruntime140.dll" dist\SARA-FM\verityrf\VCRUNTIME140.dll >nul
if not exist "dist\SARA-FM\verityrf\VCRUNTIME140.dll" echo WARNING: VCRUNTIME140.dll not found for verityrf -- a PC without Microsoft's Visual C++ runtime will need it installed.
if exist "verityrf\LICENSE" copy /y "verityrf\LICENSE" dist\SARA-FM\verityrf\ >nul
REM v0.9.215: PAREDN's VerityRF ships in SARA FM's source, with its licence, source note and changes
if exist "verityrf\PAREDN-CHANGES.md" copy /y "verityrf\PAREDN-CHANGES.md" dist\SARA-FM\verityrf\ >nul
if exist "verityrf\SOURCE.txt" copy /y "verityrf\SOURCE.txt" dist\SARA-FM\verityrf\ >nul
if not exist "dist\SARA-FM\verityrf\SOURCE.txt" echo VerityRF Modem, GPL-3.0. Source: https://modem.verityrf.com/latest/verityrf-source.tar.gz  Site: https://verityrf.com/> dist\SARA-FM\verityrf\SOURCE.txt
echo VerityRF engine included: %VRF%
REM v0.9.212: say plainly when it is not PAREDN's build (no VARA FM ping, no VARA Tune)
set VRF_PAREDN=
"%VRF%" --version 2>nul | findstr /i "paredn" >nul && set VRF_PAREDN=1
if not defined VRF_PAREDN echo WARNING: that VerityRF is NOT PAREDN's build -- VARA Ping falls back to a short link and VARA Tune won't work. Put PAREDN's verityrf.exe in the "verityrf" folder next to this file.
if defined VRF_PAREDN echo   PAREDN's VerityRF: VARA FM ping and VARA Tune available
REM v0.9.216: gateways need 0.1.28-paredn.2 or later for the shared radio lock
set VRF_LOCK=
"%VRF%" --print-config --no-config 2>nul | findstr /c:"radio_lock" >nul && set VRF_LOCK=1
if defined VRF_PAREDN if not defined VRF_LOCK echo WARNING: this VerityRF has no radio lock (0.1.28-paredn.1) -- on a gateway it and SARA FM could transmit together. Rebuild it with build_verityrf.bat (0.1.28-paredn.2).
goto :vrfdone
:novrf
echo NOTE: VerityRF's engine not found -- the build works, but VARA FM needs it added by hand.
:vrfdone

echo.
echo === Self-test of the BUILT program ===
dist\SARA-FM\SARA-FM.exe --selftest
REM (A sound-device FAIL here only means this build PC has no audio interface.)

set ZIP=%VER%-win64.zip
if exist "%ZIP%" del "%ZIP%"
REM v0.8.2: never ship THIS PC's identity or history to other stations --
REM settings carry "My callsign" (a copied settings file once gave two test
REM stations the same callsign, and pings went unanswered).
for %%f in (sara_chat.json sara_chat.json.tmp sara_pp_settings.json sara_pp_settings.json.tmp sara_pp_speed.json sara_pp_speed.json.tmp sara_pingpong_log.csv selftest_result.txt sara_pp_crash.log) do (
  if exist "dist\SARA-FM\%%f" del /q "dist\SARA-FM\%%f"
)
if exist "dist\SARA-FM\logs" rmdir /s /q "dist\SARA-FM\logs"
if exist "dist\SARA-FM\chat_files" rmdir /s /q "dist\SARA-FM\chat_files"
powershell -NoProfile -Command "Compress-Archive -Path 'dist\SARA-FM' -DestinationPath '%ZIP%'" || goto :fail

REM v0.9.202: the one-file installer for volunteers, when Inno Setup 6 is on this PC
set SVER=%VER:sara-fm-=%
set ISCC=
if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe
if not defined ISCC goto :noiscc
echo.
echo === Building the installer ===
"%ISCC%" /Q /DMyVer=%SVER% installer\SARA-FM.iss || goto :fail
echo Installer: %CD%\SARA-FM-Setup-%SVER%.exe
goto :isccdone
:noiscc
echo NOTE: Inno Setup 6 not found -- no installer this time (free from jrsoftware.org/isinfo.php).
:isccdone

echo.
echo ======================================================================
REM v0.9.217: one installer for both; it asks volunteer station or PAREDN gateway
if defined ISCC echo  DONE.  Volunteers AND gateways:  %CD%\SARA-FM-Setup-%SVER%.exe
if defined ISCC echo         its first page asks which; a gateway gets C:\SARA-FM, C:\VerityRF and the radio lock
if defined ISCC echo  The zip, for running by hand without installing:  %CD%\%ZIP%
if not defined ISCC echo  DONE.  %CD%\%ZIP%  (no installer: Inno Setup 6 is not on this PC)
if defined VRF if not defined VRF_PAREDN echo  WARNING: the VerityRF in this build is NOT PAREDN's -- see above.
if defined VRF_PAREDN if not defined VRF_LOCK echo  WARNING: the VerityRF in this build has no radio lock -- see above.
echo ======================================================================
exit /b 0

:fail
echo.
echo BUILD FAILED.
exit /b 1
