"""Read stored pad colors from Rekordbox's own library and Pad FX settings."""

import ast
import ctypes as C
import hashlib
import json
import re
import shutil
import xml.etree.ElementTree as ET
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from .errors import describe
from .pad_colors import hot_cue_code, pad_code
from .pfade import KEY_SOURCE, SQLCIPHER
from .rekordbox_folders import brand_directory, settings_directory
from .supported_builds import UNSUPPORTED_RETRY_S, UnsupportedBuild
from .texte import t


# Without the key file (pfade.KEY_SOURCE), the DLL or the library the stored-color feature switches itself off.
# Tables and columns the stored-color queries need; another layout switches the feature off.
REQUIRED_LAYOUT = (
    ("djmdContent", "ID,AnalysisDataPath,rb_local_deleted"),
    ("djmdCue", "ContentID,Kind,ColorTableIndex,InMsec,OutMsec,ID,updated_at,rb_local_deleted"),
)
OFF_RETRY_S = 30.
FIXED_POLL_S = 1.         # without the library: how often the Sampler file is read again


class StoredColorsOff(Exception):
    """The stored-color feature cannot work on this PC (missing part or different library layout)."""
CUE_KINDS = {kind: slot for slot, kind in enumerate((1, 2, 3, 5, 6, 7, 8, 9))}
# I to P: one entry of kind 10 in the user's library right after H = 9 (23.12.2026), the rest continues that row
# (confirmed 24.12.2026: cues I to P set by the user gave the kinds 10 to 17).
CUE_KINDS_2 = {kind: slot for slot, kind in enumerate(range(10, 18))}
# The 7.2.14 Windows HotCueColorType switch at RVA 0x154045e selects
# these 17-entry application color tables; the seventeenth entry is Hot Loop.
# Entries 9 to 16 (I to P) repeat the first eight (read in rekordbox.exe for cold1, cold2, colorful).
HOT_CUE_PROFILES = {
    "cdj": (22, 22, 22, 22, 22, 22, 22, 22),
    "cold1": (4, 18, 58, 8, 12, 60, 14, 1),
    "cold2": (14, 11, 8, 5, 3, 1, 61, 59),
    "colorful": (43, 8, 23, 60, 19, 38, 1, 32),
}
SAVED_CUE_PROFILES = dict(zip(("1", "2", "3", "4"), HOT_CUE_PROFILES))


def library_path():
    pioneer = brand_directory("rekordbox/master.db")
    if pioneer is None:
        raise OSError("APPDATA is missing.")
    try:
        options = json.loads((pioneer / "rekordboxAgent/storage/options.json").read_text(encoding="utf-8-sig"))
        for pair in options["options"]:
            if len(pair) == 2 and pair[0] == "db-path" and Path(pair[1]).is_file():
                return Path(pair[1])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return pioneer / "rekordbox/master.db"


def library_key():
    # Reuse the published library-reader reference, without extracting any
    # secrets from the running application or writing its configuration.
    source = KEY_SOURCE.read_text(encoding="utf-8")
    encoded = re.search(r"kMasterKey\[\] = \{([^}]+)\}", source)
    mask = re.search(r'static const char blob\[\] = ("[^"\n]*")', source)
    if encoded is None or mask is None:
        raise ValueError("Reference for the library reader is missing.")
    blob = ast.literal_eval(mask[1]).encode()
    values = bytes(int(value, 16) for value in re.findall(r"0x[0-9a-fA-F]+", encoded[1]))
    return bytes(value ^ blob[index % len(blob)] for index, value in enumerate(values))


def stored_colors_unavailable():
    """Reason (German, short) why the stored colors cannot be read here, or None. Never raises, reads no key out."""
    try:
        if not SQLCIPHER.is_file():
            return t("br.colors.no_sqlcipher")
        try:
            C.CDLL(str(SQLCIPHER))
        except OSError:
            return t("br.colors.sqlcipher_load")
        try:
            library_key()
        except (OSError, ValueError):
            return t("br.colors.source")
        if not library_path().is_file():
            return t("br.colors.library")
    except (KeyError, OSError):
        return t("br.colors.library")
    return None


class ReadOnlyLibrary:
    def __init__(self, path, *, immutable=False, collection_path=None):
        self.path = path
        self.collection_path = collection_path or path
        self.immutable = immutable
        self.handle = C.c_void_p()

    def __enter__(self):
        dll = C.CDLL(str(SQLCIPHER))
        ptr, integer, string = C.c_void_p, C.c_int, C.c_char_p

        def bind(name, result, *args):
            function = getattr(dll, "sqlite3_" + name)
            function.restype, function.argtypes = result, args
            return function

        open_db = bind("open_v2", integer, string, C.POINTER(ptr), integer, string)
        key_db = bind("key", integer, ptr, string, integer)
        self.close = bind("close", integer, ptr)
        self.error = bind("errmsg", string, ptr)
        self.prepare = bind("prepare_v2", integer, ptr, string, integer, C.POINTER(ptr), ptr)
        self.bind_text = bind("bind_text", integer, ptr, integer, string, integer, ptr)
        self.step = bind("step", integer, ptr)
        self.column = bind("column_text", string, ptr, integer)
        self.columns = bind("column_count", integer, ptr)
        self.finalize = bind("finalize", integer, ptr)
        timeout = bind("busy_timeout", integer, ptr, integer)
        uri = self.path.resolve().as_uri() + "?mode=ro" + ("&immutable=1" if self.immutable else "")
        try:
            self.check(open_db(uri.encode(), C.byref(self.handle), 0x41, None))
            key = library_key()
            self.check(key_db(self.handle, key, len(key)))
            self.check(timeout(self.handle, 100))
            self.query("PRAGMA query_only=ON")
            self.query("SELECT count(*) FROM sqlite_master")
            for table, columns in REQUIRED_LAYOUT:
                try:
                    self.query(f"SELECT {columns} FROM {table} LIMIT 0")
                except OSError as error:
                    raise StoredColorsOff("The Rekordbox library has a different structure.") from error
            return self
        except BaseException:
            self.__exit__()
            raise

    def __exit__(self, *_):
        if self.handle:
            self.close(self.handle)
            self.handle = C.c_void_p()

    def check(self, code, expected=0):
        if code != expected:
            message = self.error(self.handle)
            raise OSError(message.decode(errors="replace") if message else f"SQLCipher error {code}")

    def query(self, sql, parameters=()):
        stmt = C.c_void_p()
        self.check(self.prepare(self.handle, sql.encode(), -1, C.byref(stmt), None))
        try:
            for index, value in enumerate(parameters, 1):
                self.check(self.bind_text(stmt, index, value.encode(), -1, C.c_void_p(-1)))
            rows = []
            while (code := self.step(stmt)) == 100:
                rows.append(tuple(value.decode() if (value := self.column(stmt, n)) is not None else None
                                  for n in range(self.columns(stmt))))
            self.check(code, 101)
            return rows
        finally:
            self.finalize(stmt)

    def cue_rows(self, analysis_path):
        try:
            relative = analysis_path.relative_to(self.collection_path.parent / "share").as_posix()
        except ValueError:
            return ()
        ids = self.query("SELECT ID FROM djmdContent WHERE coalesce(rb_local_deleted,0)=0 "
                         "AND lower(trim(replace(AnalysisDataPath,char(92),'/'),'/'))=lower(?)", (relative,))
        if len(ids) != 1:
            return ()
        return self.query("SELECT Kind,ColorTableIndex,InMsec,OutMsec,ID,updated_at FROM djmdCue "
                          "WHERE ContentID=? AND coalesce(rb_local_deleted,0)=0", (ids[0][0],))

    def sampler_info(self, ids):
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        return dict(self.query("SELECT ID,SamplerTrackInfo FROM djmdContent WHERE coalesce(rb_local_deleted,0)=0 "
                               f"AND ID IN ({placeholders})", tuple(ids)))


class SnapshotLibrary:
    """Refresh a private DB/WAL copy only when the source files change.

    Even SQLite read-only connections may need a writable WAL shared-memory
    index. The original collection is only ever opened as ordinary input files.
    """
    def __init__(self, source):
        self.source = source
        self.wal = source.with_name(source.name + "-wal")
        self.signature = None
        self.stack = ExitStack()

    def __enter__(self):
        self.refresh()
        return self

    def __exit__(self, *_):
        self.stack.close()

    def signature_of_source(self):
        entries = []
        for path in (self.source, self.wal):
            try:
                stat = path.stat()
                # Windows can defer WAL mtime updates while a writer keeps the
                # file open, including rewrites which do not change its size.
                digest = self.digest(path)
                after = path.stat()
                signature = stat.st_size, stat.st_mtime_ns, stat.st_ino
                if signature != (after.st_size, after.st_mtime_ns, after.st_ino):
                    raise OSError("The Rekordbox library was updated during the check.")
                entries.append((*signature, digest))
            except FileNotFoundError:
                if path == self.source:
                    raise
                entries.append(None)
        return tuple(entries)

    @staticmethod
    def digest(path):
        sha = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                sha.update(block)
        return sha.digest()

    def refresh(self):
        signature = self.signature_of_source()
        if signature == self.signature:
            return
        with ExitStack() as candidate:
            directory = Path(candidate.enter_context(TemporaryDirectory(prefix="rekordjog-pad-")))
            target = directory / self.source.name
            shutil.copyfile(self.source, target)
            if self.digest(target) != signature[0][3]:
                raise OSError("Library copy does not match the source.")
            if signature[1] is not None:
                target_wal = target.with_name(target.name + "-wal")
                shutil.copyfile(self.wal, target_wal)
                if self.digest(target_wal) != signature[1][3]:
                    raise OSError("WAL copy does not match the source.")
            if signature != self.signature_of_source():
                raise OSError("The Rekordbox library was updated during the copy.")
            reader = candidate.enter_context(ReadOnlyLibrary(target, immutable=signature[1] is None,
                                                               collection_path=self.source))
            previous = self.stack
            self.stack = candidate.pop_all()
            self.reader, self.signature = reader, signature
            previous.close()

    def cue_rows(self, path):
        return self.reader.cue_rows(path)

    def sampler_info(self, ids):
        return self.reader.sampler_info(ids)


def indexed_color(value):
    """Stored color of every mode except Hot Cue: the same table (pad_colors.py) as the live colors."""
    try:
        index = int(value)
    except (ValueError, TypeError):
        return None
    # The application color initializer at 0x5cab50 confirms the 62 RGB
    # colors and explicitly initializes entries 63 (black) and 64 (white).
    return pad_code(index)


def cue_indexed_color(value):
    """Hot Cue color of a stored Rekordbox index: the same table (pad_colors.py) as the live colors."""
    try:
        index = int(value)
    except (ValueError, TypeError):
        return None
    if index == 63:                                      # Rekordbox "black": no color
        return 0
    return hot_cue_code(index)


def cue_colors(rows, profile=None, kinds=CUE_KINDS):
    result, seen = {}, set()
    for kind, index, start, end, *_ in rows:
        slot = kinds.get(int(kind))
        if slot is None:
            continue
        if slot in seen:
            raise ValueError("Ambiguous stored hot cue slots.")
        seen.add(slot)
        color = cue_indexed_color(index)
        if color is None and index in (None, "0", "-1") and profile in HOT_CUE_PROFILES:
            loop = start is not None and end is not None and int(start) < int(end) < 0xFFFFFFFF
            color = cue_indexed_color(36 if loop else HOT_CUE_PROFILES[profile][slot])
        if color is not None:
            result[slot] = result[slot + 8] = color
    return result


def cue_revisions(rows, kinds=CUE_KINDS):
    revisions = {}
    for row in rows:
        if (slot := kinds.get(int(row[0]))) is not None:
            revisions[slot] = revisions[slot + 8] = tuple(row[1:])
    return revisions


def fx_colors(path):
    result = {(deck, bank): {} for deck in (0, 1) for bank in (1, 5)}
    seen = set()
    for item in ET.parse(path).getroot().iter("PADFXINFO_500"):
        deck, mode, slot = (int(item.get(key)) for key in ("deckNo", "modeIndex", "padIndex"))
        if deck not in (1, 2) or mode not in (0, 1) or not 0 <= slot < 16:      # 8 to 15: the lower half
            continue
        key = (deck - 1, (1, 5)[mode])
        if (*key, slot) in seen:
            raise ValueError("Ambiguous stored pad FX slots.")
        seen.add((*key, slot))
        if (color := indexed_color(item.get("colorTableIndex"))) is not None:
            result[key][slot] = color
    return result


def read_preferences(path):
    preferences = ET.parse(path).getroot()
    return {item.get("name"): item.get("val") for item in preferences.findall("VALUE")}


SAMPLER_BANKS = 4


class SamplerBankGuess:
    """Which of the four Sampler banks Rekordbox shows, without waiting for its settings file.

    Rekordbox writes `visibleBankL` into SamplerSettings1.xml about 3 s after the last page press (measured in the
    log of 22.12.2026: 3.16 s and 3.07 s; the bridge read the file the moment it changed). The bridge turns the
    pages itself, so it adds its own presses to the bank the file last said: file bank + (pages turned since). Whenever
    the file shows another bank than the one it showed before, the file is right (a page turned with the mouse, or the
    file catching up) and the count starts again from it."""

    def __init__(self):
        self.file_bank = None
        self.offset = 0

    def bank(self, file_bank, page):
        """The bank to show: `file_bank` is what the file says now, `page` the bridge's own page count (None = unknown)."""
        if page is None:
            self.file_bank = None
            return file_bank
        if file_bank != self.file_bank:
            self.file_bank, self.offset = file_bank, file_bank - page
        return min(max(page + self.offset, 0), SAMPLER_BANKS - 1)


def pause(stop, wake, seconds):
    """Wait `seconds`, but leave early when `stop` or `wake` is set (the wake-up is cleared)."""
    if wake is None:
        stop.wait(seconds)
        return
    end = perf_counter() + seconds
    while not stop.is_set() and not wake.is_set() and perf_counter() < end:
        stop.wait(min(.05, max(0., end - perf_counter())))
    wake.clear()


def sampler_slots(path, values, guess=None, page=None):
    """Resolve the saved 16-slot bank and its color mode; other layouts need their own mapping.

    With a `SamplerBankGuess` and the bridge's own page count the bank is the guessed one, not the file's."""
    if values.get("SamplerColorType") not in ("0", "1"):
        return {}, None
    slots = occupied_slots(path, values, guess, page)
    return (slots, int(values["SamplerColorType"])) if slots is not None else ({}, None)


def occupied_slots(path, values, guess=None, page=None):
    """{slot: track id} of the shown Sampler bank, from Rekordbox's settings file alone; None: unknown layout."""
    if values.get("SamplerSlotIs16") != "1":
        return None
    root = ET.parse(path).getroot()
    selected = root.find("./VALUE[@name='visibleBankL']")
    if selected is None or selected.get("val") not in ("0", "1", "2", "3"):
        return None
    bank = int(selected.get("val"))
    if guess is not None:
        bank = guess.bank(bank, page)
    first = bank * 16
    slots = {}
    for track in root.iter("Track"):
        slot = int(track.get("idx")) - first
        content = track.get("id")
        if not 0 <= slot < 16 or not content or content == "0" or content == "-1":
            continue
        if slot in slots:
            raise ValueError("Ambiguous stored sampler slots.")
        slots[slot] = content
    return slots


# Without the library nobody knows the color of a Sampler slot, and Rekordbox itself only reports "empty" (3F) or nothing
# (00) for it (logs of 24.12.2026, compared with the slots of the file). Filled slots then get the color of the group.
FIXED_SAMPLER_COLOR = 0x63


def fixed_sampler_colors(slots):
    result = {0: {}, 1: {}}
    for slot in slots or ():
        deck, pad = divmod(slot, 8)
        result[deck][pad] = result[deck][pad + 8] = FIXED_SAMPLER_COLOR
    return result


def sampler_colors(library, slots, mode):
    """Decode the saved sampler color fields verified in Windows 7.2.14."""
    result = {0: {}, 1: {}}
    info = library.sampler_info(set(slots.values()))
    for slot, content in slots.items():
        value = info.get(content)
        if value is None:
            continue
        packed = int(value)
        if not 0 <= packed <= 0xFFFFFFFF:
            continue
        deck, pad = divmod(slot, 8)
        # 0x1fa07a0 splits SamplerTrackInfo into the two color bytes;
        # the sampler panel chooses the second nonzero color first.
        manual, frequency = (packed >> 16) & 0xFF, (packed >> 8) & 0xFF
        if manual:
            index = manual
        elif mode == 0:
            index = frequency
        elif mode == 1:
            # Fixed-color branch reads the corresponding 8-slot group at
            # 0x37c4150, using the manual color when present.
            index = (56, 45)[deck]
        else:
            continue
        if (color := indexed_color(index)) is not None:
            result[deck][pad] = result[deck][pad + 8] = color
    return result


class TrackMatch:
    """Require stable live identity and reject a previous track after a load."""
    def __init__(self):
        self.generation = None
        self.path = None
        self.previous_track = None
        self.accepted = None
        self.epoch_ready = False
        self.saw_empty = False

    def ready(self, generation, path):
        if generation != self.generation:
            self.generation = generation
            self.previous_track = self.accepted
            self.path = path
            self.epoch_ready = False
            self.saw_empty = path is None
            return False
        if path is None and not self.epoch_ready:
            self.saw_empty = True
        if path != self.path:
            self.path = path
            return False
        if self.epoch_ready:
            return path == self.accepted and path is not None
        if path is not None and (path != self.previous_track or self.saw_empty):
            self.accepted = path
            self.epoch_ready = True
            return True
        return False


def watch_metadata(stop, generations, apply, report, profile, sampler_page=None, wake=None):
    """`sampler_page()` = the bridge's own Sampler page (None = unknown), `wake` = set by the bridge after it turned a page."""
    bank_guess = SamplerBankGuess()
    from .runtime_memory import WindowsProcess, read_pair
    from .system_status import rekordbox_running

    fx_path = (settings_directory("PadFxSettings.xml") or Path("missing")) / "PadFxSettings.xml"
    sampler_path = fx_path.with_name("SamplerSettings1.xml")
    preferences_path = fx_path.with_name("rekordbox3.settings")
    fx_stamp = None
    fx_cache = {}
    last_fx_error = None
    last_error = None
    last_sampler_error = None
    preferences = {}
    samples = {0: {}, 1: {}}
    matches = [TrackMatch(), TrackMatch()]
    pid = None
    off_reported = None
    failures = 0

    def switch_off(reason):
        """The library cannot be used here (no key, no SQLCipher, other layout): no cue colors from it, one short note.
        Filled Sampler slots show one fixed color, empty ones stay dark. Returns after OFF_RETRY_S."""
        nonlocal off_reported
        for deck in (0, 1):
            apply(deck, 0, {}, None)
            apply(deck, 8, {}, None)
        if reason != off_reported:
            off_reported = reason
            report(t("br.colors.off", reason=reason))
        end = perf_counter() + OFF_RETRY_S
        while not stop.is_set() and perf_counter() < end:
            if rekordbox_running():
                refresh_preferences()
                refresh_samples(None)
                refresh_fx()
            else:
                for deck in (0, 1):
                    for bank in (3, 6):
                        apply(deck, bank, {}, None)
            pause(stop, wake, min(FIXED_POLL_S, max(0., end - perf_counter())))

    def refresh_fx():
        nonlocal fx_stamp, fx_cache, last_fx_error
        try:
            stat = fx_path.stat()
            stamp = stat.st_mtime_ns, stat.st_size
            if stamp != fx_stamp:
                fx_cache = fx_colors(fx_path)
                fx_stamp = stamp
            last_fx_error = None
        except (OSError, ValueError, TypeError, ET.ParseError) as error:
            fx_stamp = None
            if isinstance(error, FileNotFoundError):
                fx_cache = {}
            if describe(error) != last_fx_error:
                report(describe(error))
                last_fx_error = describe(error)
        for deck in (0, 1):
            for bank in (1, 5):
                apply(deck, bank, fx_cache.get((deck, bank), {}), None)

    def refresh_preferences():
        nonlocal preferences
        try:
            preferences = read_preferences(preferences_path)
        except (OSError, ET.ParseError):
            pass

    def refresh_samples(library):
        """The Sampler colors; library None: the fixed color for every filled slot."""
        nonlocal samples, last_sampler_error
        page = None if sampler_page is None else sampler_page()
        try:
            if library is None:
                samples = fixed_sampler_colors(occupied_slots(sampler_path, preferences, bank_guess, page))
            else:
                slots, mode = sampler_slots(sampler_path, preferences, bank_guess, page)
                samples = sampler_colors(library, slots, mode)
            last_sampler_error = None
        except (OSError, ValueError, TypeError, ET.ParseError) as error:
            if isinstance(error, FileNotFoundError):
                samples = {0: {}, 1: {}}
            if describe(error) != last_sampler_error:
                report(describe(error))
                last_sampler_error = describe(error)
        for deck in (0, 1):
            for bank in (3, 6):
                apply(deck, bank, samples[deck], None)

    def files_only(error):
        """Unknown Rekordbox build: its memory stays closed, so nobody knows which track is loaded: no stored Hot Cue
        colors. The Sampler needs only Rekordbox's files, so its colors stay. Ends when another build runs."""
        nonlocal last_error, off_reported
        for deck in (0, 1):
            apply(deck, 0, {}, None)
            apply(deck, 8, {}, None)
        if str(error) != off_reported:
            off_reported = str(error)
            report(t("br.colors.files_only", reason=error.notice))
        with SnapshotLibrary(library_path()) as library:
            check_at = perf_counter() + UNSUPPORTED_RETRY_S
            while not stop.is_set():
                started = perf_counter()
                try:
                    library.refresh()
                    last_error = None
                except (OSError, ValueError) as problem:       # the library is being written: colors stay, try again
                    if describe(problem) != last_error:
                        last_error = describe(problem)
                        report(last_error)
                refresh_preferences()
                refresh_samples(library)
                refresh_fx()
                if perf_counter() >= check_at:
                    try:
                        with WindowsProcess():
                            return
                    except UnsupportedBuild:
                        check_at = perf_counter() + UNSUPPORTED_RETRY_S
                    except (OSError, ValueError):
                        return
                pause(stop, wake, max(.25, (perf_counter() - started) * 4))

    while not stop.is_set():
        refresh_fx()
        if (reason := stored_colors_unavailable()) is not None:
            switch_off(reason)
            continue
        try:
            with WindowsProcess() as process, SnapshotLibrary(library_path()) as library:
                if process.pid != pid:
                    matches = [TrackMatch(), TrackMatch()]
                    pid = process.pid
                    samples = {0: {}, 1: {}}
                    preferences = {}
                last_error = off_reported = None
                failures = 0
                while not stop.is_set():
                    started = perf_counter()
                    generation = generations()
                    decks, _, _ = read_pair(process)
                    ready = [match.ready(generation[deck], transport.analysis_path)
                             for deck, (transport, match) in enumerate(zip(decks, matches))]
                    for deck, valid in enumerate(ready):
                        if not valid:
                            apply(deck, 0, {}, generation[deck])
                            apply(deck, 8, {}, generation[deck])        # Hot Cue I to P (hot_cue_pages.STORED_BANK)
                    try:
                        library.refresh()
                    except (OSError, ValueError) as error:
                        # A concurrent database commit can invalidate the copy.
                        # Leave the last valid colors on a stable track and retry.
                        if describe(error) != last_error:
                            report(describe(error))
                            last_error = describe(error)
                        stop.wait(.25)
                        continue
                    refresh_preferences()
                    cue_profile = profile or SAVED_CUE_PROFILES.get(preferences.get("HotCueColorType"))
                    refresh_samples(library)
                    for deck, transport in enumerate(decks):
                        path = transport.analysis_path
                        if not ready[deck]:
                            continue
                        rows = library.cue_rows(path)
                        colors = cue_colors(rows, cue_profile)
                        current, _, _ = read_pair(process)
                        if current[deck].analysis_path == path:
                            apply(deck, 0, colors, generation[deck], cue_revisions(rows))
                            apply(deck, 8, cue_colors(rows, cue_profile, CUE_KINDS_2), generation[deck],
                                  cue_revisions(rows, CUE_KINDS_2))
                    last_error = None
                    refresh_fx()
                    pause(stop, wake, max(.25, (perf_counter() - started) * 4))
        except UnsupportedBuild as error:
            try:
                files_only(error)
            except StoredColorsOff as problem:
                switch_off(describe(problem))
            except (OSError, ValueError, TypeError, ET.ParseError) as problem:
                if describe(problem) != last_error:
                    last_error = describe(problem)
                    report(last_error)
                stop.wait(UNSUPPORTED_RETRY_S)
        except StoredColorsOff as error:
            switch_off(describe(error))
        except (OSError, ValueError, TypeError, ET.ParseError) as error:
            samples = {0: {}, 1: {}}
            for deck in (0, 1):
                apply(deck, 0, {}, None)
                apply(deck, 8, {}, None)
                for bank in (3, 6):
                    apply(deck, bank, {}, None)
            if describe(error) != last_error:
                report(describe(error))
                last_error = describe(error)
            failures += 1
            stop.wait(min(30., 2. ** min(failures, 5) / 2))


def keep_watching(watch, stop, problem, *arguments):
    """Run `watch(*arguments)` until `stop`; an unexpected error is named and it starts again after a while."""
    while not stop.is_set():
        try:
            watch(*arguments)
            return
        except Exception as error:
            problem(f"{type(error).__name__}: {describe(error)}")
            stop.wait(OFF_RETRY_S)


def main():
    """Audit the actual persisted metadata without revealing track names or IDs."""
    from .environment import rekordbox_running

    if rekordbox_running():
        raise SystemExit("Close Rekordbox before the offline library comparison.")
    with ReadOnlyLibrary(library_path(), immutable=True) as library:
        tracks, = library.query("SELECT count(*) FROM djmdContent")[0]
        rows = library.query("SELECT AnalysisDataPath FROM djmdContent WHERE ID IN "
                             "(SELECT ContentID FROM djmdCue WHERE coalesce(rb_local_deleted,0)=0)")
        settings = settings_directory("PadFxSettings.xml") / "PadFxSettings.xml"
        preferences = read_preferences(settings.with_name("rekordbox3.settings"))
        profile = SAVED_CUE_PROFILES.get(preferences.get("HotCueColorType"))
        explicit, effective = 0, 0
        for (relative,) in rows:
            if not relative:
                continue
            path = library.path.parent / "share" / relative.replace("\\", "/").lstrip("/")
            cues = library.cue_rows(path)
            explicit += len(cue_colors(cues)) // 2
            effective += len(cue_colors(cues, profile)) // 2
        fx = fx_colors(settings)
        slots, mode = sampler_slots(settings.with_name("SamplerSettings1.xml"), preferences)
        samples = sampler_colors(library, slots, mode)
        print(json.dumps({"tracks": int(tracks), "explicit_hot_cue_colors": explicit,
                          "hot_cue_color_profile": profile, "effective_saved_hot_cue_colors": effective,
                          "sampler_color_mode_raw": mode,
                          "sampler_configured_slots": {f"deck{deck + 1}": len(colors) // 2
                                                       for deck, colors in samples.items()},
                          "fx_configured_slots": {f"deck{deck + 1}_bank{bank + 1}": len(colors)
                                                  for (deck, bank), colors in fx.items()}}, indent=2))


if __name__ == "__main__":
    main()
