"""The program's own output is English; errors of Windows carry their code and an English explanation."""

import ast
import re
import unittest
from pathlib import Path

from rekordjog500 import errors

PACKAGE = Path(__file__).resolve().parent.parent / "rekordjog500"
GERMAN = re.compile(
    r"[äöüÄÖÜß]|\b(und|oder|nicht|kein|keine|mit|ohne|für|der|die|das|den|dem|ein|eine|ist|sind|wird|werden|wurde|"
    r"bei|nach|vor|auf|zum|zur|von|aus|nur|auch|noch|fehlt|Datei|Fehler|Taste|Eingang|Ausgang|Aufnahme|Messung|Wert|"
    r"Spitze|Vergleich|Suche|Zeit|Protokoll|Pakete|Gerät|Schritte|Auswertung|Zeitprotokoll|Mindestabstand|"
    r"Empfangsprobe|Letzter|Sekunden|Ergebnis|Sicherung|Bezug|zeigt|hoch|runter)\b")
# Not output: the comments the program writes into the Rekordbox mapping file, and the German unofficial notice.
NOT_OUTPUT = {"pad_direct.py", "definitions.py"}


def german_texts():
    found = []
    for path in sorted(PACKAGE.rglob("*.py")):
        if "texte" in path.parts or path.name in NOT_OUTPUT:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                      if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                      and node.body and isinstance(node.body[0], ast.Expr)
                      and isinstance(node.body[0].value, ast.Constant)}
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings
                    and GERMAN.search(node.value)):
                found.append(f"{path.name}:{node.lineno}: {node.value!r}")
    return found


class EnglishLogTest(unittest.TestCase):
    def test_no_german_text_outside_the_language_files(self):
        self.assertEqual(german_texts(), [])

    def test_the_user_name_leaves_every_path_in_the_logs(self):
        home = r"C:\Users\Max Muster"
        for text, expected in (
                (r"[C:\Users\Max Muster\Desktop\x.exe]", r"[<user folder>\Desktop\x.exe]"),
                ("c:/users/max muster/x", "<user folder>/x"), (r"C:\\Users\\Max Muster\\x", r"<user folder>\\x"),
                (r"C:\Users\Other Name\x", r"<user folder>\x"), (r"C:\Program Files\x", r"C:\Program Files\x"),
                (r"C:\Users\Public\x", r"C:\Users\Public\x"), ("90 0B 7F", "90 0B 7F")):
            self.assertEqual(errors.without_user(text, home), expected)
        self.assertEqual(errors.without_user(r"D:\Profile\max\x (D:\Profile\max) D:\Profile\maxi", r"D:\Profile\max"),
                         r"<user folder>\x (<user folder>) D:\Profile\maxi")

    def test_the_midi_log_file_masks_the_user_folder(self):
        import tempfile
        from rekordjog500.latency import LatencyLog

        with tempfile.TemporaryDirectory() as folder:
            log = LatencyLog(Path(folder) / "a.csv")
            with log:
                log.mark("beat_source", detail=f"WinError 5 [{Path.home() / 'x.db'}]", external=True)
                log.mark("input", detail="deck=1")
            text = log.path.read_text(encoding="utf-8")
        self.assertIn(r"<user folder>\x.db", text)
        self.assertIn("deck=1", text)
        self.assertNotIn(str(Path.home()), text)

    def test_a_midi_error_names_the_code_in_english_and_keeps_the_windows_text(self):
        text = errors.midi("midiInStop", 6, "Es ist kein Treiber auf Ihrem System installiert.")
        self.assertIn("midiInStop: error 6 (MMSYSERR_NODRIVER", text)
        self.assertIn("because the device is gone", text)
        self.assertTrue(text.endswith("Es ist kein Treiber auf Ihrem System installiert."))

    def test_windows_and_file_errors_are_explained(self):
        error = OSError(13, "Zugriff verweigert", "x.json", 5)
        if getattr(error, "winerror", None) == 5:                  # only Windows fills winerror
            self.assertEqual(errors.describe(error), "WinError 5: access denied - Zugriff verweigert [x.json]")
        self.assertIn("ENOENT 2", errors.describe(FileNotFoundError(2, "No such file or directory", "x")))
        self.assertEqual(errors.describe(OSError("own text")), "own text")
        self.assertEqual(errors.describe(ValueError("value")), "value")


if __name__ == "__main__":
    unittest.main()
