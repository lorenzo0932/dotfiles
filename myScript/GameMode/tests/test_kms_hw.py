"""Test hardware KMS: reader, daemon end-to-end, follow monitor.

Opt-in (aprono una finestra ffplay fullscreen e leggono lo scanout DRM):

    AMBILLIGHT_HW_TESTS=1 python3 -m unittest discover -s tests -v

Non pubblicano nulla di reale: usano un mosquitto_pub finto. Il daemon scrive
pero' nel log reale ~/.local/state/ambilight/ambilight.log (puo' ruotarlo).
"""
import contextlib
import os
import re
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time
import unittest

from support import BASE, HW, daemon_running

KC = None


def setUpModule():
    global KC
    if not HW:
        raise unittest.SkipTest("test hardware: richiede AMBILLIGHT_HW_TESTS=1")
    if daemon_running():
        raise unittest.SkipTest("un ambilight daemon e' gia' in esecuzione")
    import kms_capture as kc
    KC = kc
    ok, msg = kc.check_capable()
    if not ok:
        raise unittest.SkipTest(f"KMS non disponibile: {msg}")
    try:
        outputs = kc.active_outputs()
    except Exception as exc:
        raise unittest.SkipTest(f"enumerazione DRM fallita: {exc}")
    if not outputs:
        raise unittest.SkipTest("nessun output DRM attivo")
    if not shutil_which("ffplay"):
        raise unittest.SkipTest("ffplay non installato (serve per il motion)")
    if not shutil_which("modetest"):
        raise unittest.SkipTest("modetest non installato")


def shutil_which(name):
    return shutil.which(name)


@contextlib.contextmanager
def motion():
    """Pattern animato fullscreen: kmsgrab emette frame solo sui page flip."""
    p = subprocess.Popen(
        ["ffplay", "-fs", "-loglevel", "error", "-f", "lavfi", "-i",
         "testsrc=size=1280x720:rate=30"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2.0)
    if p.poll() is not None:
        raise unittest.SkipTest("ffplay non parte (display non disponibile?)")
    try:
        yield
    finally:
        p.terminate()
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(timeout=2)


def fake_pub(tmp):
    path = os.path.join(tmp, "mosquitto_pub")
    rec = os.path.join(tmp, "mqtt.txt")
    with open(path, "w") as f:
        f.write(f"""#!/bin/bash
topic=""
while [ $# -gt 0 ]; do
  case "$1" in
    -t) topic="$2"; shift 2 ;;
    *) shift ;;
  esac
done
echo "PID $$ $topic" >> {rec}
while IFS= read -r line; do echo "$topic $line" >> {rec}; done
""")
    os.chmod(path, 0o755)
    return path, rec


class KmsHwTest(unittest.TestCase):
    def test_reader_frames(self):
        target = KC.pick_target(log=lambda m: None)
        with motion():
            r = KC.KMSReader(target["crtc_id"], fps=10, log=lambda m: None)
            r.start()
            time.sleep(2.5)
            seq = r.seq
            frame = r.get_frame()
            t = r.frame_time
            time.sleep(0.4)
            self.assertGreaterEqual(seq, 4, f"seq={seq}")
            self.assertIsNotNone(frame)
            self.assertEqual(frame.shape, (180, 320, 3))
            self.assertFalse(frame.flags.writeable)
            self.assertGreater(r.frame_time, t)
            r.stop()
            self.assertFalse(r._thread.is_alive())

    def _run_daemon(self, tmp, extra, deadline):
        pub, rec = fake_pub(tmp)
        env = dict(os.environ, MOSQUITTO_PUB=pub, MQTT_PASS="test",
                   MQTT_USER="test")
        log = os.path.join(tmp, "out.log")
        out = open(log, "w")
        proc = subprocess.Popen(
            [sys.executable, os.path.join(str(BASE), "screenshot_portal.py"),
             "daemon", "--backend=kms", "--verbose", *extra],
            stdout=out, stderr=subprocess.STDOUT, env=env, text=True)
        time.sleep(deadline)
        proc.send_signal(signal.SIGTERM)
        rc = proc.wait(timeout=20)
        out.close()
        with open(log) as f:
            text = f.read()
        rows = []
        if os.path.exists(rec):
            with open(rec) as f:
                rows = f.read().splitlines()
        return rc, text, rows

    def test_daemon_end_to_end(self):
        with tempfile.TemporaryDirectory(prefix="amb-kms-") as tmp:
            with motion():
                rc, text, rows = self._run_daemon(
                    tmp, ["--no-follow"], deadline=10)
        ages = [float(m) for m in re.findall(r"frame_age: ([0-9.]+)ms", text)]
        self.assertEqual(rc, 0)
        self.assertGreaterEqual(len(ages), 10, "nessuna analisi")
        self.assertLess(statistics.median(ages), 200,
                        f"frame_age mediano {statistics.median(ages):.0f}ms")
        self.assertIn("fedora/light/start 1", rows)
        self.assertIn("fedora/light/end 1", rows)
        led = {r.split()[1] for r in rows if r.startswith("PID")
               and r.endswith("fedora/light/led/color")}
        self.assertEqual(len(led), 1, "una sola connessione per il topic LED")
        self.assertNotIn("Traceback", text)

    def test_follow_stat_not_polling(self):
        real = shutil.which("modetest")
        with tempfile.TemporaryDirectory(prefix="amb-follow-") as tmp:
            fake_mt = os.path.join(tmp, "modetest")
            calls = os.path.join(tmp, "calls.txt")
            with open(fake_mt, "w") as f:
                f.write(f'#!/bin/bash\necho "$@" >> {calls}\n'
                        f'exec {real} "$@"\n')
            os.chmod(fake_mt, 0o755)
            old_path = os.environ.get("PATH", "")
            os.environ["PATH"] = tmp + ":" + old_path
            try:
                rc, _, _ = self._run_daemon(tmp, [], deadline=8)
            finally:
                os.environ["PATH"] = old_path
            with open(calls) as f:
                n = len(f.read().splitlines())
        self.assertEqual(rc, 0)
        self.assertGreaterEqual(n, 4, "startup: pick_target + active_outputs")
        self.assertLessEqual(n, 8, f"{n} modetest in 8s: follow troppo frequente")


if __name__ == "__main__":
    unittest.main()
