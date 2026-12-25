"""Tidy up old bridge logs (captures/rekordjog-*.csv) when the bridge starts.

Kept: the newest KEEP_NEWEST files, every file named in PROTECTED_LOGS and every file that
documents, code or tests mention (full name, name without the microseconds, or the abbreviated
form "...HHMMSS..." used in the handover). Everything else matching the pattern is deleted.
Other files in the folder are never touched. A failure here must never stop the bridge.
"""

import re
import tempfile
import time
from pathlib import Path

KEEP_NEWEST = 10
PATTERN = "rekordjog-*.csv"
# Evidence files that stay even when no document names them any more.
PROTECTED_LOGS = (
    "rekordjog-20261219-050319-373147Z.csv",   # Phase 21: On Air, Guide, Hot Cues
    "rekordjog-20261219-081356-600057Z.csv",   # Phase 23: Guide evidence
    "rekordjog-20261219-091755-427414Z.csv",   # Phase 24: left volume fader B1 00 moved by itself (observe)
    "rekordjog-20261224-055708-762184Z.csv",   # reference recording Rekordbox 7.3.0 (tests/referenz)
    "rekordjog-20261224-061137-205659Z.csv",   # reference recording Rekordbox 7.2.14 (tests/referenz)
    "rekordjog-20261224-090202-103567Z.csv",   # memory recording Rekordbox 7.3.0 (tests/referenz)
)
SOURCE_SUFFIXES = (".md", ".py", ".bat", ".txt")
SKIPPED_FOLDERS = {".git", "captures", "backups", "references", "__pycache__", "data"}
STAMP = re.compile(r"rekordjog-(\d{8})-(\d{6})-\d+Z\.csv")


def mentioned_text(root):
    """All text of documents, code and tests below `root` (without logs, backups and the like)."""
    parts = []
    for path in Path(root).rglob("*"):
        try:
            if (path.suffix.lower() in SOURCE_SUFFIXES and path.is_file()
                    and not SKIPPED_FOLDERS & set(path.relative_to(root).parts)):
                parts.append(path.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            continue
    return "\n".join(parts)


def is_mentioned(name, text):
    match = STAMP.fullmatch(name)
    needles = [name]
    if match:
        needles += [f"rekordjog-{match[1]}-{match[2]}", f"\u2026{match[2]}\u2026"]
    return any(needle in text for needle in needles)


def cleanup_logs(captures, project_root=None, *, keep_newest=KEEP_NEWEST, protected=PROTECTED_LOGS, remove=None):
    """Delete old logs; returns (count, bytes). Never raises."""
    deleted = freed = 0
    try:
        captures = Path(captures)
        files = sorted((path for path in captures.glob(PATTERN) if path.is_file()),
                       key=lambda path: (path.stat().st_mtime_ns, path.name), reverse=True)
        candidates = [path for path in files[keep_newest:] if path.name not in protected]
        if not candidates:
            return 0, 0
        text = mentioned_text(project_root if project_root is not None else captures.resolve().parent)
        for path in candidates:
            try:
                if is_mentioned(path.name, text):
                    continue
                size = path.stat().st_size
                (remove or Path.unlink)(path)
                deleted += 1
                freed += size
            except OSError:
                continue
    except Exception:
        return deleted, freed
    return deleted, freed


# Folders in %TEMP% that only stay behind when the program was killed: prefix -> the only files they ever hold.
TEMP_LEFTOVERS = {
    "rekordjog-pad-": {"master.db", "master.db-wal", "master.db-shm"},      # private copy of the library
    "Inpulse-500-Bridge-Rekordbox-loopMIDI-": {"loopMIDISetup.exe"},
    "RekordJog-loopMIDI-": {"loopMIDISetup.exe"},                            # up to 0.9.21
}
TEMP_AGE_S = 24 * 3600


def cleanup_temp(folder=None, now=None):
    """Remove such folders older than a day. Anything unexpected inside: the folder stays. Never raises."""
    removed = 0
    try:
        now = time.time() if now is None else now
        for path in Path(folder or tempfile.gettempdir()).iterdir():
            try:
                expected = next((files for prefix, files in TEMP_LEFTOVERS.items() if path.name.startswith(prefix)), None)
                if (expected is None or path.is_symlink() or not path.is_dir()
                        or now - path.stat().st_mtime < TEMP_AGE_S):
                    continue
                files = list(path.iterdir())
                if any(file.name not in expected or not file.is_file() for file in files):
                    continue
                for file in files:
                    file.unlink()
                path.rmdir()
                removed += 1
            except OSError:
                continue            # still in use
    except OSError:
        pass
    return removed
