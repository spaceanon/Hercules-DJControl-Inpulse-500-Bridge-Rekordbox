"""Builds "Inpulse 500 Bridge Rekordbox.exe" and the ZIP for a release, always the same way.

    <build venv>\\Scripts\\python.exe -B bau\\bauen.py

The build tools live outside the project (once: python -m venv %LOCALAPPDATA%\\RekordJog-Build\\venv, then
Scripts\\python -m pip install --require-hashes -r bau\\bau-werkzeuge.txt). The result goes to the folder
RekordJog-Release next to the project, never into Git. Nothing is uploaded.

Stops without a ZIP when something private, a measuring tool or a driver file is found in the result.
"""

import ast
import hashlib
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from importlib.metadata import version as installed
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import privat  # noqa: E402
from bau_symbol import icon  # noqa: E402

OUTPUT = ROOT.parent / "RekordJog-Release"
PYTHON = "3.10.10"
NAME = "Inpulse 500 Bridge Rekordbox"          # folder, .exe and file properties; the ZIP has hyphens instead of blanks
MAPPING = f"{NAME}.midi.csv"
KEY_SOURCE = ROOT / "lokal" / "pad-farben" / "library.cpp"
# Only for measuring and testing; `python -m rekordjog500` has them, the .exe refuses their switches (exe.py).
MEASURING = """anschluss_test app_probe audio_clock audio_response backup browser_led_probe catalog deck_calibration
desktop_capture guide_led_probe jog_benchmark jog_diagnostics jog_latency jog_sampling_benchmark live_deck_ui mixer_screen
mixer_value_probe position_probe probe_integrity runtime_feedback runtime_mixer sx_final_probe sx_load_audit
sx_search_conditions sx_search_replay wind_experiment""".split()
KEY_NOTE = """This file is only for the stored pad colors (Hot Cue and sampler colors from the Rekordbox library).
The program reads the library with it, it never writes to it. If you delete this file, everything else keeps working.

Diese Datei ist nur für die gespeicherten Pad-Farben. Fehlt sie, läuft alles andere weiter.

Origin: the two lines at the end are copied unchanged from library.cpp of the public project rkbx_wave_den, a fork of
rkbx_wave (https://github.com/mrmilbe/rkbx_wave). They were not taken from Rekordbox by this project.
License of rkbx_wave_den:

"""


def fail(text):
    sys.exit(f"STOPPED: {text}")


def check_tools():
    if platform.python_version() != PYTHON or struct.calcsize("P") != 8:
        fail(f"needs Python {PYTHON}, 64 bit")
    for line in (HERE / "bau-werkzeuge.txt").read_text(encoding="utf-8").splitlines():
        if "==" in line and not line.startswith("#"):
            name, wanted = line.split()[0].split("==")
            if installed(name) != wanted:
                fail(f"{name} {installed(name)} is installed, {wanted} is needed")
    unknown = [name for name in MEASURING if not (ROOT / "rekordjog500" / f"{name}.py").is_file()]
    if unknown:
        fail(f"modules in the list that do not exist: {unknown}")


def program_version():
    text = (ROOT / "rekordjog500" / "fenster.py").read_text(encoding="utf-8")
    return ast.literal_eval(re.search(r'^VERSION = (".*?")', text, re.M)[1])


def version_file(version):
    numbers = tuple(int(part) for part in version.split(".")) + (0,)
    pairs = {"CompanyName": f"{NAME} contributors", "FileDescription": NAME, "FileVersion": version,
             "InternalName": NAME, "LegalCopyright": "MIT License", "OriginalFilename": f"{NAME}.exe",
             "ProductName": NAME, "ProductVersion": version}
    strings = ", ".join(f"StringStruct({name!r}, {text!r})" for name, text in pairs.items())
    return (f"VSVersionInfo(ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3f, flags=0, OS=0x40004, "
            f"fileType=1, subtype=0, date=(0, 0)), kids=[StringFileInfo([StringTable('040904B0', [{strings}])]), "
            "VarFileInfo([VarStruct('Translation', [1033, 1200])])])\n")


def key_file():
    """The two lines the program needs, with origin and license. The value is never printed."""
    source = KEY_SOURCE.read_text(encoding="utf-8")
    values = re.search(r"[^\n]*kMasterKey\[\] = \{[^}]+\};", source)
    mask = re.search(r'static const char blob\[\] = "[^"\n]*";', source)
    if values is None or mask is None:
        fail("the key lines were not found in library.cpp")
    license_text = re.search(r"## 3\. .*?```text\n(.*?)```", (ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8"),
                             re.S)[1]
    return KEY_NOTE + license_text + "\n" + "-" * 70 + "\n" + values[0].strip() + "\n" + mask[0] + "\n"


def run_pyinstaller(work, stamp):
    environment = dict(os.environ, REKORDJOG_ROOT=str(ROOT), REKORDJOG_WORK=str(work), SOURCE_DATE_EPOCH=str(stamp),
                       REKORDJOG_NAME=NAME, REKORDJOG_LEFT_OUT=" ".join(MEASURING), PYTHONHASHSEED="0", PYTHONDONTWRITEBYTECODE="1",
                       PYINSTALLER_CONFIG_DIR=str(work / "cache"),
                       PATH=os.path.join(os.environ["SYSTEMROOT"], "System32"))      # nothing from other programs
    log = work / "pyinstaller.log"
    with log.open("w", encoding="utf-8") as target:
        done = subprocess.run([sys.executable, "-B", "-m", "PyInstaller", "--noconfirm", "--distpath", str(work / "dist"),
                               "--workpath", str(work / "build"), str(HERE / "RekordJog.spec")],
                              cwd=work, env=environment, stdout=target, stderr=subprocess.STDOUT)
    if done.returncode:
        fail(f"PyInstaller failed, see {log}")
    return work / "dist" / NAME


def add_files(folder, version):
    def put(source, name):
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(source, str):
            target.write_text(source, encoding="utf-8", newline="\r\n")
        else:
            shutil.copyfile(source, target)

    put(ROOT / "mappings" / MAPPING, f"mappings/{MAPPING}")
    for name in ("GUIDE.html", "ANLEITUNG.html"):
        put(ROOT / name, name)
    for picture in sorted((ROOT / "docs" / "bilder").glob("*.png")):
        if any(f"docs/bilder/{picture.name}" in (ROOT / guide).read_text(encoding="utf-8")
               for guide in ("GUIDE.html", "ANLEITUNG.html")):
            put(picture, f"docs/bilder/{picture.name}")
    put((HERE / "README.txt").read_text(encoding="utf-8").replace("{version}", version), "README.txt")
    if KEY_SOURCE.is_file():
        put(key_file(), "stored-colors/library-key.txt")
    else:
        print("  Note: without stored-colors/library-key.txt, its source is not part of the project.")
    put(ROOT / "LICENSE", "licenses/LICENSE.txt")
    put((ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8"), "licenses/THIRD_PARTY_LICENSES.txt")
    put(HERE / "python-parts-LICENSES.txt", "licenses/python-parts-LICENSES.txt")
    put(Path(sys.base_prefix) / "LICENSE.txt", "licenses/Python-LICENSE.txt")
    tools = Path(sys.prefix) / "Lib" / "site-packages" / "pyinstaller-6.16.0.dist-info" / "licenses" / "COPYING.txt"
    put(tools, "licenses/PyInstaller-COPYING.txt")


def check(folder):
    """Private data, measuring tools, drivers. Names the place, never the value."""
    from PyInstaller.archive.readers import CArchiveReader

    exe = folder / f"{NAME}.exe"
    machine = exe.read_bytes()
    at = struct.unpack_from("<I", machine, 0x3C)[0]
    if struct.unpack_from("<H", machine, at + 4)[0] != 0x8664 or struct.unpack_from("<H", machine, at + 24 + 68)[0] != 2:
        fail("the .exe is not a 64 bit program without console")
    if not (folder / "_internal" / "rekordjog500" / "window.ico").is_file():
        fail("the icon of the window is missing")
    archive = CArchiveReader(str(exe))
    modules = set(archive.open_embedded_archive(next(name for name in archive.toc if name.endswith(".pyz"))).toc)
    wrong = [name for name in MEASURING if f"rekordjog500.{name}" in modules]
    if wrong or "rekordjog500.fenster" not in modules:
        fail(f"wrong modules in the .exe: {wrong}")
    words = privat.private_words(ROOT)
    problems, addresses = [], set()
    files = sorted(path for path in folder.rglob("*") if path.is_file())
    for path in files:
        name = path.relative_to(folder).as_posix()
        if re.search(r"virtualmidi.*\.(dll|sys|inf|cat)$|loopmidi|handover|/tests?/|\.csv$|\.log$|\.wav$", name, re.I) \
                and name != f"mappings/{MAPPING}":
            problems.append(f"{name}: does not belong into the ZIP")
        for place, data in [(name, name.encode()), *privat.parts(name, path.read_bytes())]:
            problems += [f"{place}: {label}" for label in sorted(privat.look(data, words))]
            if not name.startswith("licenses/"):
                addresses |= {(place, mail) for mail in privat.mails(data)}
    return files, modules, problems, addresses


def make_zip(folder, files, target, stamp):
    when = datetime.fromtimestamp(stamp, timezone.utc).timetuple()[:6]
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            item = zipfile.ZipInfo(f"{NAME}/{path.relative_to(folder).as_posix()}", when)
            item.compress_type, item.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            archive.writestr(item, path.read_bytes())


def main():
    check_tools()
    version = program_version()
    git = lambda *words: subprocess.run(["git", *words], cwd=ROOT, capture_output=True, text=True).stdout.strip()  # noqa: E731
    stamp = int(git("log", "-1", "--format=%ct"))
    work = OUTPUT / "bau"
    if work.exists():
        shutil.rmtree(work)                         # only this script writes there
    work.mkdir(parents=True)
    (work / "window.ico").write_bytes(icon())
    (work / "version.txt").write_text(version_file(version), encoding="utf-8")
    folder = run_pyinstaller(work, stamp)
    add_files(folder, version)
    files, modules, problems, addresses = check(folder)
    for place, mail in sorted(addresses):
        problems += [f"{place}: e-mail address {mail}"] if mail not in KNOWN_MAILS else []
    if problems:
        fail("not for the public:\n  " + "\n  ".join(sorted(set(problems))))
    target = OUTPUT / f"{NAME.replace(' ', '-')}-{version}.zip"
    make_zip(folder, files, target, stamp)
    size = sum(path.stat().st_size for path in files)
    print(f"{target}\n  {target.stat().st_size / 1e6:.1f} MB, unpacked {size / 1e6:.1f} MB, {len(files)} files, "
          f"{len(modules)} Python modules\n  SHA-256 {hashlib.sha256(target.read_bytes()).hexdigest()}")
    if git("status", "--porcelain", "--untracked-files=no"):
        print("  Note: built with changes that are not committed yet.")


# Public addresses of authors in the source texts of Python and Tcl/Tk.
KNOWN_MAILS = set("""
ping@lfw.org yselivanov@sprymix.com bob@redivi.com vinay_sajip@red-dove.com gward@python.net info@egenix.com
optik-users@lists.sourceforge.net mal@lemburg.com lars@gustaebel.de das@users.sourceforge.net
142480216486.20800.16526388040877946887@nightshade.la.mastaler.com patthoyts@users.sourceforge.net ian@five-d.com
mhammond@skippinet.com sjoerd@acm.org brian@sweetapp.com amauryfa@gmail.com benjamin@python.org guido@python.org
mike.verdone@gmail.com solipsis@pitrou.net appro@openssl.org
""".split())

if __name__ == "__main__":
    main()
