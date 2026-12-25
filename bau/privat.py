"""Looks for private data in the finished files: user name, PC name, paths, e-mail. Also inside packed parts."""

import io
import os
import re
import subprocess
import zipfile
import zlib
from pathlib import Path

# Any Windows user folder but the made-up ones, and any e-mail address outside the license texts.
USER_PATH = re.compile(rb"[a-z]:[\\/]+users[\\/]+(?!(?:public|default|name|user|benutzer|x|\.\.\.|%|<|\{|\[|\()\b)[\w.\- ]{2,40}[\\/]",
                       re.I)
MAIL = re.compile(rb"[a-z0-9._%+\-]{2,40}@[a-z0-9\-]{2,40}(?:\.[a-z0-9\-]{2,20})*\.(?:com|de|net|org|at|ch|eu|io|info)\b", re.I)


def private_words(root):
    """The words of this PC, never printed: only the place of a hit is named."""
    def git(*arguments):
        return subprocess.run(["git", *arguments], cwd=root, capture_output=True, text=True).stdout.strip()

    words = {"user name": os.environ.get("USERNAME"), "PC name": os.environ.get("COMPUTERNAME"),
             "domain": os.environ.get("USERDOMAIN"), "home folder": str(Path.home()), "project folder": str(root),
             "name of the project folder": Path(root).name, "git e-mail": git("config", "user.email")}
    extra = Path(root) / "lokal" / "private-woerter.txt"          # optional, one per line, stays on this PC
    if extra.is_file():
        for number, line in enumerate(extra.read_text(encoding="utf-8").split("\n"), 1):
            words[f"private-woerter.txt line {number}"] = line.strip()
    return {label: word for label, word in words.items() if word and len(word) >= 4}


def forms(word):
    for text in {word, word.replace("\\", "/"), word.replace("\\", "\\\\")}:
        for encoding in ("utf-8", "utf-16-le"):
            yield text.lower().encode(encoding)


def look(data, words):
    """Labels of what was found in these bytes."""
    low = data.lower()
    found = {label for label, word in words.items() if any(form in low for form in forms(word))}
    for text in (data, data.replace(b"\0", b"")):                 # the second one catches UTF-16
        if USER_PATH.search(text):
            found.add("a user folder")
    return found


def mails(data):
    return {match.decode("ascii").lower() for match in MAIL.findall(data)}


def parts(name, data):
    """The file itself and everything packed in it."""
    yield name, data
    if zipfile.is_zipfile(io.BytesIO(data)) and not name.lower().endswith((".exe", ".dll", ".pyd")):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for item in archive.namelist():
                yield from parts(f"{name} > {item}", archive.read(item))
    if name.lower().endswith((".exe", ".pyz")):
        # every zlib stream of the starter: its small files and the Python modules
        for match in re.finditer(rb"\x78[\x01\x5e\x9c\xda]", data):
            stream = zlib.decompressobj()
            try:
                text = stream.decompress(data[match.start():], 64 * 1024 * 1024)
            except zlib.error:
                continue
            if len(text) > 16:
                yield f"{name} > packed part at {match.start()}", text
