"""Create and verify an offline snapshot of local Rekordbox files."""

import argparse
import json
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from .errors import describe
from .catalog import digest


def check_closed() -> None:
    from .environment import rekordbox_running

    if rekordbox_running(include_agent=True):
        raise ValueError("Close Rekordbox and RekordboxAgent before the backup.")


def files_below(path: Path) -> dict[str, str]:
    return {p.relative_to(path).as_posix(): digest(p) for p in sorted(path.rglob("*"))
            if p.is_file()}


def verify(path: Path) -> int:
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    actual = files_below(path / "files")
    if not actual or manifest["sha256"] != actual:
        raise ValueError(f"{path}: File list or SHA-256 does not match the manifest.")
    return len(actual)


def backup() -> Path:
    from .environment import installations

    check_closed()
    snapshot = Path("backups") / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    roots = {}
    for variable in ("APPDATA", "LOCALAPPDATA", "PROGRAMDATA"):
        location = os.environ.get(variable)
        if not location:
            continue
        for brand in ("Pioneer", "AlphaTheta"):
            directory = Path(location) / brand
            for source in sorted(directory.glob("rekordbox*")):
                if source.is_dir():
                    roots[f"{variable}/{brand}/{source.name}"] = source
    for version, exe in installations():
        for root in (exe.parent, exe.parent.parent):
            source = root / "MidiMappings"
            if source.is_dir():
                roots[f"presets/{version}/{source.name}"] = source
                break
    if not roots:
        raise ValueError("No Rekordbox source files found.")
    snapshot.mkdir(parents=True)
    try:
        checksums = {}
        for label, source in roots.items():
            original = files_below(source)
            target = snapshot / "files" / label
            shutil.copytree(source, target)
            if original != files_below(target):
                raise ValueError(f"Inconsistent backup: {source}")
            checksums.update({f"{label}/{file}": sha for file, sha in original.items()})
        check_closed()
        manifest = {"roots": {name: str(path) for name, path in roots.items()},
                    "sha256": checksums}
        (snapshot / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n",
                                                 encoding="utf-8")
    except BaseException:
        (snapshot / "UNVOLLSTAENDIG").touch()
        raise
    return snapshot


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", type=Path, help="verify an existing backup")
    args = parser.parse_args()
    try:
        path = args.verify or backup()
        print(f"{path}: {verify(path)} files verified by SHA-256.")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Rekordbox backup: {describe(exc)}\n")


if __name__ == "__main__":
    main()
