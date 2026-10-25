"""Test software: parser argomenti e publisher MQTT persistente (fake)."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from support import import_portal

sp = None


def setUpModule():
    global sp
    sp = import_portal()


class ArgsTest(unittest.TestCase):
    def setUp(self):
        self._argv = sys.argv

    def tearDown(self):
        sys.argv = self._argv

    def test_both_syntaxes(self):
        sys.argv = ["x", "daemon", "--backend=kms", "--connector", "DP-1",
                    "--crtc=484"]
        self.assertEqual(sp._opt("--backend"), "kms")
        self.assertEqual(sp._opt("--connector"), "DP-1")
        self.assertEqual(sp._opt("--crtc"), "484")
        self.assertIsNone(sp._opt("--no-such"))

    def test_default(self):
        sys.argv = ["x", "daemon"]
        self.assertEqual(sp._opt("--backend", "portal"), "portal")


class PublisherTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="amb-pub-")
        self.rec = os.path.join(self._tmp.name, "rec.txt")
        self.fake = os.path.join(self._tmp.name, "mosquitto_pub")
        with open(self.fake, "w") as f:
            f.write(f"""#!/bin/bash
topic=""
while [ $# -gt 0 ]; do
  case "$1" in
    -t) topic="$2"; shift 2 ;;
    *) shift ;;
  esac
done
echo "PID $$ $topic" >> {self.rec}
while IFS= read -r line; do echo "$topic $line" >> {self.rec}; done
""")
        os.chmod(self.fake, 0o755)
        self._old_bin = sp.MQTT_PUB_BIN
        sp.MQTT_PUB_BIN = self.fake

    def tearDown(self):
        sp.MQTT_PUB_BIN = self._old_bin
        self._tmp.cleanup()

    def rows(self):
        with open(self.rec) as f:
            return f.read().splitlines()

    def test_single_connection_and_order(self):
        pub = sp.Publisher("t/test", "127.0.0.1", "u", "p")
        self.assertTrue(pub.publish("a,b,c"))
        self.assertTrue(pub.publish("d,e,f"))
        time.sleep(0.2)
        rows = self.rows()
        self.assertEqual(sum(r.startswith("PID") for r in rows), 1,
                         "una sola connessione per topic")
        self.assertEqual([r for r in rows if not r.startswith("PID")],
                         ["t/test a,b,c", "t/test d,e,f"])
        pub.close()

    def test_respawn_after_death(self):
        pub = sp.Publisher("t/x", "127.0.0.1", "u", "p")
        self.assertTrue(pub.publish("1"))
        time.sleep(0.1)
        pub._proc.kill()
        pub._proc.wait()
        self.assertTrue(pub.publish("2"))
        time.sleep(0.2)
        self.assertEqual(sum(r.startswith("PID") for r in self.rows()), 2)
        pub.close()

    def test_missing_binary_returns_false(self):
        sp.MQTT_PUB_BIN = "/nonexistent/mosquitto_pub"
        pub = sp.Publisher("t/x", "127.0.0.1", "u", "p")
        self.assertFalse(pub.publish("x"))
        pub.close()

    def test_one_shot_topic_is_closed(self):
        old_creds = sp._mqtt_creds
        sp._mqtt_creds = ("u", "p")
        try:
            sp.mqtt_pub("fedora/light/start", "1")
            sp.mqtt_close_topic("fedora/light/start")
        finally:
            sp._mqtt_creds = old_creds
        time.sleep(0.2)
        self.assertNotIn("fedora/light/start", sp._pubs)
        rows = self.rows()
        self.assertIn("fedora/light/start 1", rows)
        self.assertEqual(sum(r.startswith("PID") for r in rows), 1)


class KmsDeviceTest(unittest.TestCase):
    def test_detect_by_driver(self):
        import kms_capture as kc
        cards = ["/dev/dri/card0", "/dev/dri/card1"]
        with mock.patch.object(kc.glob, "glob", return_value=cards):
            with mock.patch.object(kc.os, "readlink",
                                   side_effect=["../../.../i915",
                                                "../../.../amdgpu"]):
                self.assertEqual(kc._detect_kms_device("amdgpu"),
                                 "/dev/dri/card1")

    def test_detect_no_match(self):
        import kms_capture as kc
        with mock.patch.object(kc.glob, "glob",
                               return_value=["/dev/dri/card0"]):
            with mock.patch.object(kc.os, "readlink",
                                   return_value="../../.../i915"):
                self.assertIsNone(kc._detect_kms_device("amdgpu"))


if __name__ == "__main__":
    unittest.main()
