"""Get loopMIDI (which installs the virtual MIDI driver teVirtualMIDI) from its official page.

Only the "Install loopMIDI" button of the window calls this, and only after the check found the driver missing.
The Setup tab otherwise only looks. Steps: read the official page, take the link to the setup file from it (only an
https link on tobias-erichsen.de), download it into a folder of its own, and start the installer. The user clicks
through the installation and the license; nothing runs silently. If any step fails (link changed, no internet,
not an installer), the official page opens in the browser instead. This program does not ship the driver.
"""

import io
import os
import re
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

OFFICIAL_PAGE = "https://www.tobias-erichsen.de/software/loopmidi.html"
OFFICIAL_HOST = "tobias-erichsen.de"
MAX_BYTES = 60 * 1024 * 1024          # far more than the installer; a larger answer is not the installer
PAGE_TIMEOUT_S, FILE_TIMEOUT_S = 15, 90
USER_AGENT = "Inpulse 500 Bridge Rekordbox"              # generic: no names, no addresses
LINK = re.compile(r"""href\s*=\s*["']([^"'#>\s]+)["']""", re.IGNORECASE)


class LoopMidiError(Exception):
    """A step failed; the message is a short English reason (it goes to the log)."""


def official(url) -> bool:
    """True for an https link on tobias-erichsen.de (or a subdomain), nothing else."""
    parts = urlparse(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and (host == OFFICIAL_HOST or host.endswith("." + OFFICIAL_HOST))


def find_installer_link(html, page_url=OFFICIAL_PAGE):
    """The link to the loopMIDI setup (.exe preferred, else .zip) on the page, or None."""
    found = []
    for raw in LINK.findall(html or ""):
        url = urljoin(page_url, raw)
        name = urlparse(url).path.rsplit("/", 1)[-1].lower()
        if official(url) and name.startswith("loopmidisetup") and name.endswith((".exe", ".zip")):
            found.append((0 if name.endswith(".exe") else 1, url))
    return min(found)[1] if found else None


def read(url, timeout, opener=urlopen):
    """The bytes behind an official https link (limited in size)."""
    if not official(url):
        raise LoopMidiError("not an official https link")
    request = Request(url, headers={"User-Agent": USER_AGENT})
    with opener(request, timeout=timeout) as answer:
        final = getattr(answer, "url", None) or getattr(answer, "geturl", lambda: url)()
        if final and not official(final):
            raise LoopMidiError("redirected away from tobias-erichsen.de")
        data = answer.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise LoopMidiError("answer too large")
    return data


def installer_from(data, url):
    """The setup program's bytes: the file itself, or the one .exe inside a zip. Must look like a Windows program."""
    if urlparse(url).path.lower().endswith(".zip"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = [info.filename for info in archive.infolist()
                         if info.filename.lower().rsplit("/", 1)[-1].startswith("loopmidisetup")
                         and info.filename.lower().endswith(".exe") and not info.is_dir()]
                if len(names) != 1:
                    raise LoopMidiError("the zip does not hold exactly one loopMIDI setup")
                data = archive.read(names[0])
        except zipfile.BadZipFile as error:
            raise LoopMidiError("not a zip file") from error
    if data[:2] != b"MZ":
        raise LoopMidiError("not a Windows program")
    return data


def fetch_installer(folder=None, *, opener=urlopen):
    """Download the installer of loopMIDI from the official page; returns the path of the .exe."""
    page = read(OFFICIAL_PAGE, PAGE_TIMEOUT_S, opener).decode("utf-8", "replace")
    url = find_installer_link(page)
    if url is None:
        raise LoopMidiError("no setup link on the page")
    program = installer_from(read(url, FILE_TIMEOUT_S, opener), url)
    folder = Path(folder) if folder is not None else Path(tempfile.mkdtemp(prefix="Inpulse-500-Bridge-Rekordbox-loopMIDI-"))
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "loopMIDISetup.exe"
    target.write_bytes(program)
    return target


def install(*, opener=urlopen, start=None, open_page=None, folder=None):
    """Download and start the installer. Returns ("started", path) or ("page", reason) when the official page
    was opened instead. `start(path)` and `open_page(url)` default to os.startfile / webbrowser."""
    start = start or os.startfile
    if open_page is None:
        import webbrowser

        open_page = webbrowser.open
    try:
        path = fetch_installer(folder, opener=opener)
        start(str(path))
        return "started", path
    except Exception as error:                      # whatever went wrong: the browser takes over
        reason = str(error) if isinstance(error, LoopMidiError) else type(error).__name__
        open_page(OFFICIAL_PAGE)
        return "page", reason
