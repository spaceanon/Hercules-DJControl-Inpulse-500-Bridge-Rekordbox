@echo off
setlocal
rem Liegt in "intern": Arbeitsordner ist der Projektordner eine Ebene darueber.
pushd "%~dp0.." || exit /b 1
call "%~dp0Find-Python.bat"
if errorlevel 1 (
    popd
    if "%~1"=="" pause
    exit /b 1
)
"%rj_py%" -m rekordjog500 %*
set "rj_exit=%errorlevel%"
popd
if not "%rj_exit%"=="0" if "%~1"=="" pause
exit /b %rj_exit%
