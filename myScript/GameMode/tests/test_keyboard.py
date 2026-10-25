"""Tastiera: helper persistente, timeout, watchdog e alba/tramonto.

Nessuna scrittura reale: viene usato uno stub del pacchetto dtv2. Il test sul
device vero e' doppio opt-in (AMBILLIGHT_HW_TESTS=1 e AMBILLIGHT_KBD_HW=1).
"""
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from support import BASE, KBD_HW

VENDOR_PY = os.path.expanduser("~/.local/venvs/dtv2/bin/python3")


class KeyboardTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="amb-kbd-")
        self.tmp = self._tmp.name
        self.applied = os.path.join(self.tmp, "applied.txt")
        self.stub = os.path.join(self.tmp, "dtv2")
        os.makedirs(self.stub)
        with open(os.path.join(self.stub, "__init__.py"), "w") as f:
            f.write("from .dtv2 import dtv2\n")
        with open(os.path.join(self.stub, "dtv2.py"), "w") as f:
            f.write(f'''import os, time
class dtv2:
    def static(self, rgb, brightness=100):
        with open({self.applied!r}, "a") as fh:
            fh.write(f"{{rgb}} {{brightness}}\\n")
        if os.environ.get("DTV2_SLEEP") and tuple(rgb) == (1, 2, 3):
            time.sleep(float(os.environ["DTV2_SLEEP"]))
        if os.environ.get("DTV2_FAIL"):
            raise RuntimeError("fake failure")
''')
        self._env = {k: os.environ.get(k) for k in
                     ("PYTHONPATH", "DTV2_SLEEP", "DTV2_FAIL")}
        os.environ["PYTHONPATH"] = self.tmp
        import drevo_keyboard_sync as kbd
        self.kbd = kbd
        self._timeout = kbd.KBD_APPLY_TIMEOUT
        self._idle = kbd.HELPER_IDLE_SEC
        self.kbd.helper_close()

    def tearDown(self):
        self.kbd.helper_close()
        self.kbd.KBD_APPLY_TIMEOUT = self._timeout
        self.kbd.HELPER_IDLE_SEC = self._idle
        self.kbd.stop.set()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def applied_lines(self):
        if not os.path.exists(self.applied):
            return []
        with open(self.applied) as f:
            return f.read().splitlines()

    def test_stdin_protocol(self):
        env = dict(os.environ, PYTHONPATH=self.tmp)
        p = subprocess.Popen(
            [sys.executable, os.path.join(str(BASE), "kbd_apply_one.py"),
             "--stdin"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            env=env, text=True, bufsize=1)
        out = []
        for line in ("10 20 30 100\n", "bad line\n", "40 50 60 83\n"):
            p.stdin.write(line)
            p.stdin.flush()
            out.append(p.stdout.readline().strip())
        p.stdin.close()
        rc = p.wait(timeout=5)
        p.stdout.close()
        self.assertEqual(out[0], "OK")
        self.assertTrue(out[1].startswith("ERR"), out[1])
        self.assertEqual(out[2], "OK")
        self.assertEqual(self.applied_lines(),
                         ["(10, 20, 30) 100", "(40, 50, 60) 83"])
        self.assertEqual(rc, 0)

    def test_timeout_kills_helper(self):
        self.kbd.KBD_APPLY_TIMEOUT = 1.0
        os.environ["DTV2_SLEEP"] = "5"
        t0 = time.time()
        err = self.kbd.helper_apply((1, 2, 3), 100)
        dt = time.time() - t0
        os.environ.pop("DTV2_SLEEP")
        self.assertIsNotNone(err)
        self.assertGreaterEqual(dt, 0.9)
        self.assertLessEqual(dt, 1.8)
        self.assertIsNone(self.kbd.state["helper"])
        self.assertIsNone(self.kbd.helper_apply((7, 8, 9), 90))

    def test_watchdog_closes_idle_helper(self):
        self.assertIsNone(self.kbd.helper_apply((4, 5, 6), 80))
        self.kbd.HELPER_IDLE_SEC = 0.2
        self.kbd.state["last_apply"] = time.time()
        self.kbd.stop.clear()
        t = threading.Thread(target=self.kbd.watchdog, daemon=True)
        t.start()
        time.sleep(2.6)
        self.assertIsNone(self.kbd.state["helper"],
                          "l'helper inattivo deve essere chiuso")
        self.kbd.stop.set()
        t.join(timeout=3)

    def test_sun_times_and_night(self):
        from datetime import datetime
        sr, ss = self.kbd.sun_times(datetime.now().date())
        self.assertLess(sr, ss)
        self.assertTrue(self.kbd.is_night(datetime.now().replace(hour=3,
                                                                 minute=0)))
        self.assertFalse(self.kbd.is_night(datetime.now().replace(hour=13,
                                                                  minute=0)))

    def test_conf_load_uses_credential_file(self):
        path = os.path.join(self.tmp, "ambilight-mqtt")
        with open(path, "w") as fh:
            fh.write("MQTT_KBD_USER=ambilight-kbd\n"
                     "MQTT_KBD_PASS=kbd-secret\n")
        old = os.environ.get("MQTT_SECRETS_FILE")
        os.environ["MQTT_SECRETS_FILE"] = path
        try:
            self.assertEqual(self.kbd.conf_load(),
                             ("ambilight-kbd", "kbd-secret"))
        finally:
            if old is None:
                os.environ.pop("MQTT_SECRETS_FILE", None)
            else:
                os.environ["MQTT_SECRETS_FILE"] = old

    def test_on_connect_subscribes_only_ambilight_topics(self):
        class FakeClient:
            def subscribe(self, topics):
                self.topics = topics
                return 0, 1

        client = FakeClient()
        self.kbd._on_connect(client, None, None, 0)
        self.assertEqual(client.topics, [(self.kbd.TOPIC_COLOR, 0),
                                         (self.kbd.TOPIC_START, 0),
                                         (self.kbd.TOPIC_END, 0)])

    def test_on_message_color_uses_same_parser(self):
        msg = SimpleNamespace(topic=self.kbd.TOPIC_COLOR,
                              payload=b"10,20,30")
        old_session = self.kbd.state["in_session"]
        with mock.patch.object(self.kbd, "apply_color") as apply:
            self.kbd._on_message(None, None, msg)
        try:
            hsv = self.kbd.parse_color("10,20,30")
            apply.assert_called_once_with(*hsv, "mqtt")
            self.assertTrue(self.kbd.state["in_session"])
        finally:
            self.kbd.state["in_session"] = old_session

    def test_on_message_start_end(self):
        old_session = self.kbd.state["in_session"]
        try:
            with mock.patch.object(self.kbd, "apply_default") as apply, \
                    mock.patch.object(self.kbd, "helper_close") as close:
                self.kbd._on_message(
                    None, None, SimpleNamespace(topic=self.kbd.TOPIC_START,
                                                payload=b"1"))
                apply.assert_called_once_with("inizio sessione")
                self.assertTrue(self.kbd.state["in_session"])
                self.kbd._on_message(
                    None, None, SimpleNamespace(topic=self.kbd.TOPIC_END,
                                                payload=b"1"))
                self.assertEqual(apply.call_count, 2)
                self.assertEqual(apply.call_args.args[0], "ambilight spento")
                close.assert_called_once_with()
                self.assertFalse(self.kbd.state["in_session"])
        finally:
            self.kbd.state["in_session"] = old_session

    @unittest.skipUnless(KBD_HW, "scrittura reale: AMBILLIGHT_HW_TESTS=1 e "
                                 "AMBILLIGHT_KBD_HW=1")
    def test_real_device(self):
        if not os.path.exists(VENDOR_PY):
            self.skipTest(f"venv assente: {VENDOR_PY}")
        rgb, bri = self.kbd.default_target()
        proc = subprocess.run(
            [VENDOR_PY, os.path.join(str(BASE), "kbd_apply_one.py"),
             str(rgb[0]), str(rgb[1]), str(rgb[2]), str(bri)],
            capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr[-300:])


if __name__ == "__main__":
    unittest.main()
