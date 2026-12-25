@echo off
setlocal
pushd "%~dp0" || (echo Ordner nicht gefunden. & pause & exit /b 1)
tasklist /FI "IMAGENAME eq rekordbox.exe" 2>nul | "%SystemRoot%\System32\find.exe" /I "rekordbox.exe" >nul
if not errorlevel 1 (
    echo.
    echo Rekordbox laeuft bereits. Bitte Rekordbox selbst vollstaendig schliessen,
    echo dann diese Datei erneut starten. Danach erst Rekordbox oeffnen.
    echo Es wurde nichts beendet.
    echo.
    popd
    pause
    exit /b 1
)
call "%~dp0intern\Start-RekordJog.bat" --ddj-sx-jog-test --hercules-port --sx-protocol --mixer-mapping --mixer-utility --deck-mapping --pad-mapping --effects-mapping --mixer-pad-feedback --pad-metadata-colors --browser-ring-midi hercules --browser-ring-beat --beat-offset-ms 0 --beatmatch-guide --latency-log captures\rekordjog.csv
set "rj_exit=%errorlevel%"
if not "%rj_exit%"=="0" (
    echo.
    echo Inpulse 500 Bridge Rekordbox wurde mit Fehlercode %rj_exit% beendet. Meldung oben lesen.
    pause
)
popd
exit /b %rj_exit%
