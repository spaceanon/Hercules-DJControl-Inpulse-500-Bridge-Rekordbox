@echo off
setlocal
rem Testprogramm: Erkennt Rekordbox Anschluesse, die erst nach seinem Start entstehen? (60 Sekunden, sendet nichts an Rekordbox)
rem Vorher: Rekordbox oeffnen, die Bruecke NICHT starten. Anleitung: docs\ANSCHLUSS_TEST.md
pushd "%~dp0.." || exit /b 1
where py.exe >nul 2>nul
if errorlevel 1 (
    python -m rekordjog500.anschluss_test %*
) else (
    py -3 -m rekordjog500.anschluss_test %*
)
set "rj_exit=%errorlevel%"
popd
echo.
pause
exit /b %rj_exit%
