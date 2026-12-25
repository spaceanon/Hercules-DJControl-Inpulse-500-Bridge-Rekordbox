# PyInstaller: one folder, 64 bit, no console window. Started by bauen.py, which sets the variables used below.
import os
import sys
from pathlib import Path

ROOT, WORK = Path(os.environ["REKORDJOG_ROOT"]), Path(os.environ["REKORDJOG_WORK"])

# Not in the public program: the measuring tools (the bridge only loads them for its test switches).
LEFT_OUT = [f"rekordjog500.{name}" for name in os.environ["REKORDJOG_LEFT_OUT"].split()]
# Parts of Python nobody here uses.
PYTHON_LEFT_OUT = ["sqlite3", "_sqlite3", "bz2", "_bz2", "lzma", "_lzma", "decimal", "_decimal", "_pydecimal", "asyncio",
                   "multiprocessing", "unittest", "pydoc", "doctest", "pdb", "setuptools", "pkg_resources", "pip",
                   "distutils", "numpy", "PIL", "curses", "xmlrpc", "ftplib", "concurrent"]

analysis = Analysis(
    [str(ROOT / "bau" / "start.py")], pathex=[str(ROOT)],
    datas=[(str(ROOT / "rekordjog500" / "fonts"), "rekordjog500/fonts"), (str(WORK / "window.ico"), "rekordjog500")],
    # as data: PyInstaller must not look for its neighbours, it is loaded by its full path
    binaries=[(str(ROOT / "data" / "sqlcipher-pad.dll"), "data")],
    excludes=LEFT_OUT + PYTHON_LEFT_OUT, noarchive=False, optimize=0)

# Part of Windows 10 and 11; PyInstaller would copy them from any program of this PC that brings its own.
analysis.binaries = [item for item in analysis.binaries
                     if not item[0].lower().startswith(("api-ms-win-", "ucrtbase.dll"))]
FROM = (Path(sys.base_prefix), ROOT / "data")
strangers = [item[1] for item in analysis.binaries if not any(folder in Path(item[1]).parents for folder in FROM)]
if strangers:
    raise SystemExit(f"Program files that belong neither to Python nor to this project: {strangers}")

UNUSED = ("_tcl_data/tzdata/", "_tcl_data/http1.0/", "_tcl_data/opt0.4/", "_tk_data/demos/", "_tk_data/images/", "tcl8/")
analysis.datas = [item for item in analysis.datas
                  if not item[0].replace("\\", "/").startswith(UNUSED) and not item[0].endswith("Config.sh")]

exe = EXE(PYZ(analysis.pure), analysis.scripts, [("u", None, "OPTION")], exclude_binaries=True, name=os.environ["REKORDJOG_NAME"],
          console=False, icon=str(WORK / "window.ico"), version=str(WORK / "version.txt"), upx=False,
          disable_windowed_traceback=False)
COLLECT(exe, analysis.binaries, analysis.datas, name=os.environ["REKORDJOG_NAME"], upx=False)
