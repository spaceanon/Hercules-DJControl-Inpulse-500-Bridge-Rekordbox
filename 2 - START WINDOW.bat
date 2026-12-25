@echo off
setlocal
rem Opens the window (no console). The bridge is started in the window with "Start".
rem "1 - REKORDJOG STARTEN.bat" (console) keeps working and uses the same settings file.
rem The Python is the one of "py -3" (as in file 1). Start errors are visible: here as text with a pause,
rem later as a message and in %LOCALAPPDATA%\RekordJog\window-errors.txt.
pushd "%~dp0" || (echo Folder not found. / Ordner nicht gefunden. & pause & exit /b 1)
call "%~dp0intern\Find-Python.bat" tkinter
if errorlevel 1 (
    pause
    popd
    exit /b 1
)
set "rj_pyw=%rj_py:python.exe=pythonw.exe%"
if not exist "%rj_pyw%" set "rj_pyw=%rj_py%"
start "" "%rj_pyw%" -B "%~dp0intern\Fenster.pyw"
popd
exit /b 0
