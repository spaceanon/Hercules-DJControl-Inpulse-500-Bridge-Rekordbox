@echo off
rem Looks for a usable Python (3.10 or newer, 64 bit) and puts it into rj_py. Called by the start files.
rem With the argument "tkinter" it must also have the window library. Exit code 1: none, the reason is on the screen.
set "rj_py="
where py.exe >nul 2>nul
if not errorlevel 1 (
    for /f "usebackq delims=" %%P in (`py -3 -c "import sys;print(sys.executable)" 2^>nul`) do set "rj_py=%%P"
)
rem Windows has a python.exe that only opens the Store: it does not run anything, so it is skipped here.
if not defined rj_py (
    for /f "usebackq delims=" %%P in (`where python.exe 2^>nul`) do if not defined rj_py "%%P" -c "import sys" >nul 2>nul && set "rj_py=%%P"
)
if not defined rj_py (
    echo.
    echo Python was not found. Please install Python 3.10 or newer, 64 bit ^(python.org^), then start this file again.
    echo Python wurde nicht gefunden. Bitte Python 3.10 oder neuer, 64 Bit, installieren ^(python.org^), dann diese Datei erneut starten.
    echo.
    exit /b 1
)
"%rj_py%" -c "import sys;sys.exit(0 if sys.version_info>=(3,10) and sys.maxsize>2**32 else 3)" >nul 2>nul
if errorlevel 1 (
    echo.
    echo This Python does not fit: "%rj_py%"
    echo Inpulse 500 Bridge Rekordbox needs Python 3.10 or newer, 64 bit. Please install it from python.org, then start this file again.
    echo Dieses Python passt nicht. Inpulse 500 Bridge Rekordbox braucht Python 3.10 oder neuer, 64 Bit. Bitte von python.org installieren.
    echo.
    exit /b 1
)
if /I not "%~1"=="tkinter" exit /b 0
"%rj_py%" -c "import tkinter" >nul 2>nul
if errorlevel 1 (
    echo.
    echo This Python has no tkinter ^(window library^): "%rj_py%"
    echo Please use a Python with tkinter ^(the standard installer of python.org^).
    echo Dieses Python hat kein tkinter ^(Fensterbibliothek^). Bitte ein Python von python.org verwenden.
    echo.
    exit /b 1
)
exit /b 0
