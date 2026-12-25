"""Verify the mapping files saved by Rekordbox, without sending MIDI."""

import argparse
import csv
import re
from pathlib import Path

from .errors import describe
from .deck_mapping import DECK_MIDI_QUANTIZE_NOTE
from .definitions import HERCULES_PORT
from .mixer_mapping import SOFTWARE_MASTER
from .pad_direct import DIRECT_GROUPS, FX_LOWER_GROUP, PAGE_SPECS, fx_lower_rows, names_of, required_bindings as direct_bindings
from .performance_feedback import profile_bindings
from .pfade import ROOT
from .texte import t


MIDI_ADDRESS = re.compile(r"[89a-e][0-9a-f][0-7][0-9a-f]", re.IGNORECASE)
GLOBAL_ADDRESS = 0
REQUIRED = {
    # The one port: tempo and vinyl (both decks), master, quantize, loaded/On Air and all pad colors.
    HERCULES_PORT: (
        ("temposlider", "KnobSliderHiRes", "IN", 1, "B000"),
        ("temposlider", "KnobSliderHiRes", "IN", 2, "B100"),
        ("vinyl", "Button", "IN", 1, "9017"),
        ("vinyl", "Button", "IN", 2, "9117"),
        ("quantize", "Button", "IN", 1, f"90{DECK_MIDI_QUANTIZE_NOTE:02X}"),
        ("quantize", "Button", "IN", 2, f"91{DECK_MIDI_QUANTIZE_NOTE:02X}"),
        ("quantize", "Button", "OUT", 1, f"90{DECK_MIDI_QUANTIZE_NOTE:02X}"),
        ("quantize", "Button", "OUT", 2, f"91{DECK_MIDI_QUANTIZE_NOTE:02X}"),
        ("masterlevel", "KnobSlider", "IN", GLOBAL_ADDRESS, "".join(f"{n:02X}" for n in SOFTWARE_MASTER)),
    ),
}
INDICATORS = tuple((label, "Indicator", "OUT", deck + 1, f"{status}{note + deck:02X}")
                   for label, status, note in (("loadedindicator", "9B", 0), ("onairindicator", "BB", 4))
                   for deck in (0, 1))


# Rekordbox writes the type "Pad" as "DdjSxPad" when it saves a profile: the same thing.
KIND_ALIASES = {"ddjsxpad": "pad"}
SUMMARY_FROM = 12               # more missing rules than this are only counted, per group


def same_kind(kind):
    return "Pad" if KIND_ALIASES.get(kind.casefold()) == "pad" else kind


def addresses(columns, label, issues):
    base, *decks = columns
    has_decks = any(decks)
    if base and not MIDI_ADDRESS.fullmatch(base):
        issues.append(t("map.bad_address", label=label, address=base))
        return
    if base and not has_decks:
        yield GLOBAL_ADDRESS, base.upper()
    for deck, field in enumerate(decks, 1):
        if not field:
            continue
        if MIDI_ADDRESS.fullmatch(field):
            yield deck, field.upper()
        elif base and len(field) == 1 and field in "0123456789abcdefABCDEF":
            yield deck, f"{base[0].upper()}{field.upper()}{base[2:].upper()}"
        else:
            issues.append(t("map.bad_address_deck", label=label, address=field, deck=deck))


def inspect(path, port=HERCULES_PORT):
    issues, bindings, seen = [], set(), {}
    required = set(REQUIRED[port])
    required.update(INDICATORS)
    required.update((name.casefold(), kind, direction, deck, address)
                    for name, kind, direction, deck, address in profile_bindings())
    required.update(direct_bindings())          # the pad groups of Phase 30 (Beat Loop ... Memory Cue)
    required = {(name, same_kind(kind), direction, deck, address) for name, kind, direction, deck, address in required}
    checked_names = {rule[0] for rule in required}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.reader(stream, strict=True)
        header = next(rows, [])
        if not header:
            return [t("map.empty_file")]
        if len(header) < 3 or header[0] != "@file" or header[2].strip().casefold() != port.casefold():
            return [t("map.bad_header", port=port)]
        entries = 0
        for line, row in enumerate(rows, 2):
            if not row or not row[0].strip() or row[0].lstrip().startswith("#"):
                continue
            entries += 1
            name, function, kind, *routes = (field.strip() for field in (row + [""] * 13)[:13])
            if not kind:
                issues.append(t("map.no_kind", line=line, name=name))
                continue
            for direction, columns in (("IN", routes[:5]), ("OUT", routes[5:])):
                for deck, address in addresses(columns, t("map.row_dir", line=line, direction=direction), issues):
                    occupied = [address]
                    if kind == "KnobSliderHiRes" and address[0] == "B" and int(address[2:], 16) < 0x20:
                        occupied.append(f"{int(address, 16) + 0x20:04X}")
                    for midi in occupied:
                        key = (direction, midi)
                        if key in seen:
                            issues.append(t("map.twice", direction=direction, midi=midi, first=seen[key], line=line))
                        else:
                            seen[key] = line
                    for alias in {name.casefold(), function.casefold()} & checked_names:
                        bindings.add((alias, same_kind(kind), direction, deck, address))
    if not entries:
        issues.append(t("map.no_rows"))
    for expected, rules in ((True, required - bindings), (False, bindings - required)):
        label = t("map.expected" if expected else "map.unexpected")
        rules = sorted(rules)
        grouped = [rule for rule in rules if group_of_name_cf(rule[0]) is not None]
        if len(grouped) > SUMMARY_FROM:
            issues += summary(label, grouped, expected)
            rules = [rule for rule in rules if rule not in grouped]
        for function, kind, direction, deck, address in rules:
            where = t("map.deck", deck=deck) if deck else t("map.global")
            issues.append(t("map.rule", label=label, function=function, kind=kind, direction=direction,
                            address=address, where=where))
    return issues


def summary(label, rules, expected=True):
    """Count and groups instead of every row: 'Erwartet: 140 Regeln fehlen (Beat Loop 34, Keyboard 34, ...)'."""
    groups = {}
    for function, *_ in rules:
        group = group_of_name_cf(function)
        name = group.label if group is not None else t("map.other")
        groups[name] = groups.get(name, 0) + 1
    detail = ", ".join(f"{name} {count}" for name, count in groups.items())
    verb = t("map.verb.missing" if expected else "map.verb.unexpected")
    return [t("map.summary", label=label, count=len(rules), verb=verb, detail=detail)]


def group_of_name_cf(name):
    """Like pad_direct.group_of_name, but for the casefolded names used in the rules."""
    folded = name.casefold()
    for group in DIRECT_GROUPS:
        if not group.shares and folded in {text.casefold() for text in names_of(group)}:
            return group
    for spec in PAGE_SPECS.values():          # the page rows of Beat Jump and Sampler (old groups): counted per group, too
        if folded in (spec.right.name.casefold(), spec.left.name.casefold()):
            return spec
    if folded in {row[0].casefold() for row in fx_lower_rows()}:
        return FX_LOWER_GROUP
    return None


PROFILE_SOURCE = ROOT / "mappings" / f"{HERCULES_PORT}.midi.csv"


def profile_directory():
    from .rekordbox_folders import settings_directory

    folder = settings_directory("MidiMappings")
    return folder / "MidiMappings" if folder is not None else None


def direct_profile_complete(directory=None):
    """True/False: does the profile Rekordbox saved hold the rows of the direct pad groups? None: unknown."""
    try:
        directory = profile_directory() if directory is None else Path(directory)
        if directory is None:
            return None
        path = directory / f"{HERCULES_PORT}.midi.csv"
        if not path.is_file():
            return False
        wanted = {(name, same_kind(kind), direction, deck, address)
                  for name, kind, direction, deck, address in direct_bindings()}
        found = set()
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.reader(stream, strict=True)
            next(rows, None)
            for row in rows:
                row = [field.strip() for field in (row + [""] * 13)[:13]]
                if not row[0] or row[0].startswith("#"):
                    continue
                for direction, columns in (("IN", row[3:8]), ("OUT", row[8:13])):
                    for deck, address in addresses(columns, "", []):
                        found.add((row[0].casefold(), same_kind(row[2]), direction, deck, address))
        return wanted <= found
    except (OSError, UnicodeError, csv.Error):
        return None


def direct_groups_notice():
    return t("br.notice.groups")


def startup_notice(directory=None, source=PROFILE_SOURCE):
    """German lines for the start: empty when Rekordbox holds a complete profile, else what to do.

    Never raises. The start continues either way; nothing is written or changed here
    (Rekordbox rewrites imported profiles in its own form, so a copied file is no import).
    """
    try:
        directory = profile_directory() if directory is None else Path(directory)
        if directory is None:
            return []
        path = directory / f"{HERCULES_PORT}.midi.csv"
        if not path.is_file():
            problem = [t("map.not_saved", port=HERCULES_PORT)]
        else:
            try:
                issues = inspect(path, HERCULES_PORT)
            except (OSError, UnicodeError, csv.Error) as error:
                issues = [t("map.unreadable", error=describe(error))]
            if not issues:
                return []
            missing = [issue for issue in issues if issue.startswith(t("map.expected"))]
            problem = [t("map.incomplete", port=HERCULES_PORT)]
            if t("map.no_rows") in issues:
                problem.append("  " + t("map.no_rows_hint"))
            problem += [f"  {issue}" for issue in (missing[:8] or issues[:8])]
            if len(missing) > 8:
                problem.append("  " + t("map.more", count=len(missing) - 8))
        return [*problem,
                direct_groups_notice(),
                t("map.steps"),
                "  " + t("map.step1"),
                "  " + t("map.step2", port=HERCULES_PORT),
                "  " + t("map.step3", source=source),
                "  " + t("map.step4"),
                "  " + t("map.step5"),
                "  " + t("map.continues")]
    except Exception as error:      # a hint must never stop the bridge
        return [t("map.skipped", error=describe(error))]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path,
                        default=profile_directory(),
                        help="folder with the profiles Rekordbox saved")
    args = parser.parse_args(argv)
    if args.directory is None:
        parser.error("--directory is required when APPDATA is missing.")
    path = args.directory / f"{HERCULES_PORT}.midi.csv"
    try:
        issues = inspect(path)
    except FileNotFoundError:
        issues = [f"not saved in Rekordbox yet: start the bridge, then import {PROFILE_SOURCE} for the device "
                  f"\"{HERCULES_PORT}\" (MIDI window, Import; see the guide)"]
    except (OSError, UnicodeError, csv.Error) as error:
        issues = [describe(error)]
    if issues:
        print(f"{path}: ERROR")
        for issue in issues:
            print(f"  {issue}")
        return 1
    print(f"{path}: OK - tempo, vinyl, master, quantize, load indicator, On Air and all pad colors saved")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
