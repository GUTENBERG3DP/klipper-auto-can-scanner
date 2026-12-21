"""Black-box tests for klipper-auto-can-scanner.py.

Each test builds a temporary working directory with config.json, a fake
scan.sh (prints canbus_query.py style output) and a printer.cfg, then runs
the scanner the same way the systemd service does (cwd = that directory).

Run:  python3 -m unittest discover -s tests -v
"""
import glob
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(REPO, "klipper-auto-can-scanner.py")

MAIN = "aaaaaaaaaaa1"
HEAD = "bbbbbbbbbbb1"
NEW_HEAD = "ccccccccccc1"
NEW_MAIN = "ddddddddddd1"

BASE_CFG = """# Machine notes: this comment must survive
[include mainsail.cfg]

[mcu]
canbus_uuid : {main}

[mcu EBB36]
canbus_uuid : {head}
restart_method : command

[gcode_macro TEST]
gcode:
    # comment inside a macro
    {{% if printer.toolhead.homed_axes != "xyz" %}}
      G28
    {{% endif %}}
    M117 done

#*# <---------------------- SAVE_CONFIG ---------------------->
#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.
#*#
#*# [probe]
#*# z_offset = 3.000
"""


def scanOutput(uuids):
    lines = ["Found canbus_uuid=%s, Application: Klipper" % u for u in uuids]
    lines.append("Total %d uuids found" % len(uuids))
    return "\n".join(lines) + "\n"


class ScannerTest(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="acs-test-")
        self.cfg = os.path.join(self.dir, "printer.cfg")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def run_scanner(self, cfgText, uuids=None, scanExit=0, scanStdout=None, newline=""):
        with open(self.cfg, "w", encoding="utf-8", newline=newline) as f:
            f.write(cfgText)
        os.chmod(self.cfg, 0o640)
        if scanStdout is None:
            scanStdout = scanOutput(uuids or [])
        with open(os.path.join(self.dir, "scan.out"), "w") as f:
            f.write(scanStdout)
        with open(os.path.join(self.dir, "scan.sh"), "w") as f:
            f.write("#!/bin/bash\ncat ./scan.out\nexit %d\n" % scanExit)
        with open(os.path.join(self.dir, "config.json"), "w") as f:
            json.dump({
                "scannerPath": "./scan.sh",
                "scanTimeout": 10,
                "deviceConfigName": "mcu EBB36",
                "mainMcuUsingCan": True,
                "klipperConfigFile": self.cfg,
                "backupKlipperConfig": True,
                "restartKlipper": False,
                "blackList": [],
                "whiteList": [],
            }, f)
        with open(self.cfg, "rb") as f:
            self.before = f.read()
        result = subprocess.run([sys.executable, SCRIPT], cwd=self.dir,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.output = result.stdout.decode("utf-8", "replace")
        with open(self.cfg, "rb") as f:
            self.after = f.read()
        return result.returncode

    def backups(self):
        return glob.glob(os.path.join(self.dir, "klipper-auto-can-scanner_backup-*_printer.cfg"))

    def assertUnchanged(self):
        self.assertEqual(self.before, self.after, self.output)
        self.assertEqual(self.backups(), [], self.output)

    def assertOnlyToolheadChanged(self, oldLine, newLine):
        self.assertEqual(self.before.count(oldLine), 1)
        self.assertEqual(self.after, self.before.replace(oldLine, newLine), self.output)
        self.assertEqual(stat.S_IMODE(os.stat(self.cfg).st_mode), 0o640)
        backups = self.backups()
        self.assertEqual(len(backups), 1, self.output)
        with open(backups[0], "rb") as f:
            self.assertEqual(f.read(), self.before)
        leftovers = [n for n in os.listdir(self.dir) if n.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    # --- toolhead replaced: the one case that should rewrite printer.cfg ---

    def test_toolhead_replaced_changes_only_that_line(self):
        rc = self.run_scanner(BASE_CFG.format(main=MAIN, head=HEAD), [MAIN, NEW_HEAD])
        self.assertEqual(rc, 0, self.output)
        self.assertOnlyToolheadChanged(
            ("canbus_uuid : %s\n" % HEAD).encode(),
            ("canbus_uuid : %s\n" % NEW_HEAD).encode())

    def test_duplicate_options_are_accepted_like_klipper(self):
        cfg = BASE_CFG.format(main=MAIN, head=HEAD).replace(
            "[gcode_macro TEST]",
            "[tmc2209 stepper_x]\nrun_current : 1.2\nrun_current : 1.2\n\n[gcode_macro TEST]")
        rc = self.run_scanner(cfg, [NEW_HEAD])
        self.assertEqual(rc, 0, self.output)
        self.assertOnlyToolheadChanged(
            ("canbus_uuid : %s\n" % HEAD).encode(),
            ("canbus_uuid : %s\n" % NEW_HEAD).encode())

    def test_inline_comments_on_uuid_lines(self):
        cfg = BASE_CFG.format(main=MAIN + "  # main board", head=HEAD + "  # toolhead board")
        rc = self.run_scanner(cfg, [MAIN, NEW_HEAD])
        self.assertEqual(rc, 0, self.output)
        self.assertOnlyToolheadChanged(
            ("canbus_uuid : %s  # toolhead board" % HEAD).encode(),
            ("canbus_uuid : %s  # toolhead board" % NEW_HEAD).encode())

    def test_crlf_and_non_ascii_comment_are_kept(self):
        cfg = ("# 日本語のメモ\n" + BASE_CFG.format(main=MAIN, head=HEAD)).replace("\n", "\r\n")
        rc = self.run_scanner(cfg, [NEW_HEAD])
        self.assertEqual(rc, 0, self.output)
        self.assertOnlyToolheadChanged(
            ("canbus_uuid : %s\r\n" % HEAD).encode(),
            ("canbus_uuid : %s\r\n" % NEW_HEAD).encode())

    # --- cases that must leave printer.cfg alone ---

    def test_inline_comment_and_nothing_new_on_bus(self):
        cfg = BASE_CFG.format(main=MAIN + "  # main board", head=HEAD + "  # toolhead board")
        rc = self.run_scanner(cfg, [MAIN, HEAD])
        self.assertEqual(rc, 0, self.output)
        self.assertUnchanged()

    def test_nothing_new_on_bus(self):
        rc = self.run_scanner(BASE_CFG.format(main=MAIN, head=HEAD), [MAIN, HEAD])
        self.assertEqual(rc, 0, self.output)
        self.assertUnchanged()

    def test_no_device_on_bus(self):
        rc = self.run_scanner(BASE_CFG.format(main=MAIN, head=HEAD), [])
        self.assertEqual(rc, 0, self.output)
        self.assertUnchanged()

    def test_scan_command_failure_is_an_error(self):
        # e.g. can0 does not exist: canbus_query.py exits 1 with a traceback on stderr
        rc = self.run_scanner(BASE_CFG.format(main=MAIN, head=HEAD), scanStdout="", scanExit=1)
        self.assertNotEqual(rc, 0, self.output)
        self.assertUnchanged()

    def test_main_mcu_replaced_is_not_written_to_toolhead(self):
        # Main board swapped: Klipper cannot reach the old main MCU, so the old
        # toolhead is never assigned and is still on the bus next to the new main MCU.
        rc = self.run_scanner(BASE_CFG.format(main=MAIN, head=HEAD), [NEW_MAIN, HEAD])
        self.assertNotEqual(rc, 0, self.output)
        self.assertUnchanged()

    def test_card_moved_to_another_printer(self):
        rc = self.run_scanner(BASE_CFG.format(main=MAIN, head=HEAD), [NEW_MAIN, NEW_HEAD])
        self.assertNotEqual(rc, 0, self.output)
        self.assertUnchanged()

    def test_last_of_duplicated_uuid_lines_is_changed(self):
        cfg = BASE_CFG.format(main=MAIN, head=NEW_MAIN + "\ncanbus_uuid : " + HEAD)
        rc = self.run_scanner(cfg, [NEW_HEAD])
        self.assertEqual(rc, 0, self.output)
        self.assertOnlyToolheadChanged(
            ("canbus_uuid : %s\nrestart_method" % HEAD).encode(),
            ("canbus_uuid : %s\nrestart_method" % NEW_HEAD).encode())

    def test_indented_uuid_line_is_not_touched(self):
        cfg = BASE_CFG.format(main=MAIN, head=HEAD).replace(
            "canbus_uuid : %s\n" % HEAD, "  canbus_uuid : %s\n" % HEAD)
        rc = self.run_scanner(cfg, [NEW_HEAD])
        self.assertNotEqual(rc, 0, self.output)
        self.assertUnchanged()

    def test_toolhead_uuid_in_included_file_is_not_touched(self):
        cfg = BASE_CFG.format(main=MAIN, head=HEAD).replace(
            "canbus_uuid : %s\n" % HEAD, "")
        rc = self.run_scanner(cfg, [NEW_HEAD])
        self.assertNotEqual(rc, 0, self.output)
        self.assertUnchanged()


if __name__ == "__main__":
    unittest.main()
