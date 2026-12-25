"""Extract address inventories from the local manufacturer PDF and Mixxx preset."""

import argparse
import csv
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from .definitions import OUTPUT_NAME, TARGET_ROWS

ADDRESS = re.compile(r"\b([89ABCE][0-9A-F]) +([0-7][0-9A-F])\b")
AREA = re.compile(r"^\s*([A-Z]+\d*-?\d+)\s+(.*)")


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for data in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(data)
    return hasher.hexdigest()


def mixxx_addresses(path: Path) -> list[dict]:
    controller = ET.parse(path).getroot().find("controller")
    addresses = []
    for direction, nodes in (("from_controller", "controls/control"),
                             ("to_controller", "outputs/output")):
        for node in controller.findall(nodes):
            status, code = node.findtext("status"), node.findtext("midino")
            if status is None or code is None:
                continue
            row = {
                "direction": direction,
                "status": f"{int(status, 16):02X}",
                "data1": f"{int(code, 16):02X}",
                "group": node.findtext("group"),
                "function": node.findtext("key"),
            }
            options = [opt.tag for opt in node.findall("options/*")]
            if options:
                row["options"] = options
            for key in ("on", "off", "minimum", "maximum"):
                if (value := node.findtext(key)) is not None:
                    row[key] = value
            addresses.append(row)
    return addresses


def hercules_addresses(path: Path) -> list[dict]:
    from pypdf import PdfReader

    addresses = []
    for page, sheet in enumerate(PdfReader(path).pages, 1):
        area = label = None
        columns = None
        for line in sheet.extract_text(extraction_mode="layout").splitlines():
            if "Dec" in line and len(matches := list(re.finditer("Hex", line))) == 5:
                columns = {"from_controller": matches[0].start() - 8,
                           "to_controller": matches[3].start() - 7}
                continue
            if columns is None:
                continue
            found = list(ADDRESS.finditer(line))
            if (row := AREA.match(line)) and (found or row[1] != "D1-1"):
                area = row[1]
                label = re.split(r"\s{2,}", row[2])[0]
            for match in found:
                for direction, offset in columns.items():
                    if abs(match.start() - offset) > 5:
                        continue
                    # Jog and fader labels are centered in merged cells on
                    # pages 2 and 11. Addresses also appear before the label.
                    deck = {2: 1, 11: 2}.get(page)
                    block, control = area, label
                    touch = "Touch" in (label or "")
                    if deck and direction == "from_controller" and match[2] in (
                            "08", "09", "0A", "28"):
                        touch = match[2] == "08" and (
                            "Toggle" in line[:offset] or "(Touch)" in line[:offset])
                        jog = touch or match[2] in ("09", "0A")
                        block = f"D{deck}-{16 if jog else 15}"
                        control = "Jog-wheel" if jog else "Tempo Fader"
                    addresses.append({
                        "direction": direction,
                        "status": match[1],
                        "data1": match[2],
                        "page": page,
                        "area": block,
                        "label": control,
                        "shift": "+Shift" in line[:offset],
                        "touch": touch,
                    })
    return addresses


def write_mapping(path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("@file", 1, OUTPUT_NAME))
        writer.writerow(("#name", "function", "type", "input", "deck1", "deck2",
                         "deck3", "deck4", "output", "deck1", "deck2", "deck3",
                         "deck4", "option", "comment"))
        for name, function, kind, code, status, option in TARGET_ROWS:
            writer.writerow((name, function, kind, f"{status:02X}{code:02X}",
                             0, 1, "", "", "", "", "", "", "", option, ""))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mixxx", type=Path)
    parser.add_argument("--hercules", type=Path)
    parser.add_argument("--output", type=Path, default=Path("data/midi_catalog.json"))
    parser.add_argument("--mapping", type=Path)
    args = parser.parse_args()
    if bool(args.mixxx) != bool(args.hercules):
        parser.error("give --mixxx and --hercules together")
    if args.mixxx:
        data = {"controller": "Hercules DJControl Inpulse 500", "sources": {}}
        for name, path, extract in (("mixxx", args.mixxx, mixxx_addresses),
                                    ("hercules", args.hercules, hercules_addresses)):
            data["sources"][name] = {
                "file": path.name, "sha256": digest(path), "addresses": extract(path),
            }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                               encoding="utf-8")
    if args.mapping:
        args.mapping.parent.mkdir(parents=True, exist_ok=True)
        write_mapping(args.mapping)
    if not (args.mixxx or args.mapping):
        parser.error("give sources or --mapping")


if __name__ == "__main__":
    main()
