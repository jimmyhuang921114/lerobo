"""Launcher checks without Docker, serial ports or cameras."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]


class LauncherTests(unittest.TestCase):
    def launch(self, *args, **environment):
        env = {**os.environ, "ARM": "right", "LEADER_PORT": "/dev/ttyACM0", "FOLLOWER_PORT": "/dev/ttyACM1", **environment}
        return subprocess.run(["bash", str(SCRIPTS / "control.sh"), *args], env=env, text=True,
                              capture_output=True, timeout=5, cwd="/tmp")

    def test_targets_and_record(self):
        for mode, expected in [("sim", "--target sim"), ("real", "run_real_pair.py"),
                               ("record", "record_isaaclab dashboard"), ("scene", "start_vla.sh"),
                               ("build", "docker/build.sh")]:
            with self.subTest(mode=mode):
                result = self.launch(mode, "--dry-run", TASK="Pick up a bottle.")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(expected, result.stdout)

    def test_reject_same_device(self):
        self.assertNotEqual(self.launch("real", "--dry-run", FOLLOWER_PORT="/dev/ttyACM0").returncode, 0)

    def test_reject_outside_mount(self):
        self.assertNotEqual(self.launch("sim", "--dry-run", LEADER_CALIBRATION="/tmp/cal.json").returncode, 0)

    def test_task_required_and_right_arm_only(self):
        self.assertNotEqual(self.launch("record", "--dry-run", TASK="").returncode, 0)
        self.assertNotEqual(self.launch("record", "--dry-run", TASK="Pick", ARM="left").returncode, 0)

    def test_task_is_not_shell_code(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "must_not_exist"
            result = self.launch("record", "--dry-run", TASK=f"$(touch {marker})")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(marker.exists())

    def test_separate_control_targets(self):
        virtual = self.launch("virtual", "--dry-run")
        self.assertEqual(virtual.returncode, 0, virtual.stderr)
        self.assertIn("start_vla.sh", virtual.stdout)
        self.assertIn("--target sim", virtual.stdout)
        self.assertNotIn("run_real_pair", virtual.stdout)
        real = self.launch("real", "--dry-run")
        self.assertIn("run_real_pair", real.stdout)
        self.assertNotIn("start_vla", real.stdout)

    def test_single_arm_calibration(self):
        for role in ("leader", "follower"):
            result = self.launch(f"calibrate-{role}", "--dry-run")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"camera_entry.sh calibrate {role}", result.stdout)


class SupervisorTests(unittest.TestCase):
    def run_supervisor(self, commands):
        code = "import json, sys; from physical.run_real_pair import supervise; sys.exit(supervise(json.loads(sys.argv[1])))"
        return subprocess.Popen([sys.executable, "-c", code, json.dumps(commands)], cwd=SCRIPTS,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def child(self, ready, stopped):
        code = (
            "import signal, time; from pathlib import Path; "
            f"signal.signal(signal.SIGINT, lambda *args: (Path({str(stopped)!r}).touch(), exit(0))); "
            f"Path({str(ready)!r}).touch(); time.sleep(30)"
        )
        return [sys.executable, "-c", code]

    def test_one_failure_stops_other(self):
        with tempfile.TemporaryDirectory() as folder:
            ready, stopped = Path(folder) / "ready", Path(folder) / "stopped"
            failing = [sys.executable, "-c", "import time; time.sleep(0.5); exit(7)"]
            process = self.run_supervisor([self.child(ready, stopped), failing])
            try:
                process.communicate(timeout=5)
                self.assertEqual(process.returncode, 7)
                self.assertTrue(stopped.exists())
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.communicate(timeout=12)

    def test_termination_stops_both(self):
        with tempfile.TemporaryDirectory() as folder:
            ready = [Path(folder) / f"ready{i}" for i in range(2)]
            stopped = [Path(folder) / f"stopped{i}" for i in range(2)]
            process = self.run_supervisor([self.child(a, b) for a, b in zip(ready, stopped)])
            try:
                deadline = time.monotonic() + 3
                while not all(path.exists() for path in ready) and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(all(path.exists() for path in ready))
                process.send_signal(signal.SIGTERM)
                process.communicate(timeout=5)
                self.assertEqual(process.returncode, 0)
                self.assertTrue(all(path.exists() for path in stopped))
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.communicate(timeout=12)


if __name__ == "__main__":
    unittest.main()
