"""Child processes of the bridge must not wait on the window's stdin pipe (Phase 31)."""

import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PARENT = textwrap.dedent('''
    import sys, time
    from rekordjog500 import environment
    from rekordjog500.window_link import WindowLink

    link = WindowLink(lambda: None)
    link.start()                        # a thread now sits in a blocking read on stdin (the open pipe)
    time.sleep(.5)
    started = time.perf_counter()
    try:
        inputs, outputs = environment.query_midi_ports(6)
        print("PORTS:ANSWERED %d %d" % (len(inputs), len(outputs)))
    except Exception as error:
        print("PORTS:" + type(error).__name__)
    print("PORTS_SECONDS:%.1f" % (time.perf_counter() - started))
    started = time.perf_counter()
    print("RUNNING:" + str(environment.rekordbox_running()))
    print("RUNNING_SECONDS:%.1f" % (time.perf_counter() - started))
    link.close()
''')


class ChildStdinTest(unittest.TestCase):
    def run_parent(self, script=PARENT):
        # stdin is an open pipe that the test never closes while the parent runs: the real window situation
        process = subprocess.Popen([sys.executable, "-B", "-c", script], cwd=ROOT, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            output = process.stdout.read()
        finally:
            process.stdin.close()
            process.wait(timeout=20)
        return output

    def test_windmm_query_and_process_check_answer_while_a_thread_reads_the_stdin_pipe(self):
        output = self.run_parent()
        self.assertIn("PORTS:ANSWERED", output, output)             # the old failure: TimeoutExpired, no answer
        seconds = float(output.split("PORTS_SECONDS:")[1].split()[0])
        self.assertLess(seconds, 5, output)
        self.assertIn("RUNNING:", output, output)
        self.assertLess(float(output.split("RUNNING_SECONDS:")[1].split()[0]), 15, output)

    def test_every_child_process_of_the_bridge_gets_a_closed_stdin(self):
        """No subprocess call in the package inherits stdin, except the window starting the bridge (own pipe)."""
        import re

        for path in sorted((ROOT / "rekordjog500").glob("*.py")):
            text = path.read_text(encoding="utf-8")
            for match in re.finditer(r"subprocess\.(run|Popen|check_output|call)\(", text):
                call = text[match.start():match.start() + 600].split("\n\n")[0]
                if path.name == "bridge_process.py":
                    self.assertIn("stdin=subprocess.PIPE", call)
                else:
                    self.assertTrue("stdin=" in call or "**NO_STDIN" in call, f"{path.name}: {call[:120]}")


if __name__ == "__main__":
    unittest.main()
