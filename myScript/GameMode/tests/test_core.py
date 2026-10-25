"""Test software: argomenti, client MQTT paho/TLS e auto-detect KMS."""
import os
import ssl
import sys
import tempfile
import unittest
from unittest import mock

from support import import_portal

sp = None


def setUpModule():
    global sp
    sp = import_portal()


class FakeInfo:
    instances = []

    def __init__(self, rc=0):
        self.rc = rc
        self.waited = False
        FakeInfo.instances.append(self)

    def wait_for_publish(self, timeout=None):
        self.waited = True


class FakeClient:
    instances = []
    fail_rc = 0

    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.published = []
        self.user = None
        self.password = None
        self.cert_reqs = None
        self.insecure = None
        self.host = None
        self.port = None
        self.disconnected = False
        self.loop_running = False
        self.rc = FakeClient.fail_rc
        FakeClient.instances.append(self)

    def username_pw_set(self, user, password):
        self.user = user
        self.password = password

    def tls_set(self, **kwargs):
        self.cert_reqs = kwargs.get("cert_reqs")

    def tls_insecure_set(self, insecure):
        self.insecure = insecure

    def reconnect_delay_set(self, *args):
        self.reconnect = args

    def connect_async(self, host, port, keepalive=60):
        self.host = host
        self.port = port
        self.keepalive = keepalive

    def loop_start(self):
        self.loop_running = True

    def loop_stop(self):
        self.loop_running = False

    def disconnect(self):
        self.disconnected = True

    def publish(self, topic, payload, qos=0, retain=False):
        self.published.append({"topic": topic, "payload": payload,
                               "qos": qos, "retain": retain})
        return FakeInfo(self.rc)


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
        self.secrets = os.path.join(self._tmp.name, "ambilight-mqtt")
        with open(self.secrets, "w") as fh:
            fh.write("MQTT_PUB_USER=ambilight-pub\n"
                     "MQTT_PUB_PASS=pub-secret\n"
                     "MQTT_KBD_USER=ambilight-kbd\n"
                     "MQTT_KBD_PASS=kbd-secret\n")
        self._env = {k: os.environ.get(k) for k in
                     ("MQTT_SECRETS_FILE", "CREDENTIALS_DIRECTORY",
                      "MQTT_HOST", "MQTT_PORT", "MQTT_TLS",
                      "MQTT_PUB_PASS")}
        os.environ["MQTT_SECRETS_FILE"] = self.secrets
        os.environ.pop("CREDENTIALS_DIRECTORY", None)
        os.environ["MQTT_HOST"] = "lorenzo0932.duckdns.org"
        os.environ["MQTT_PORT"] = "8883"
        os.environ["MQTT_TLS"] = "1"
        os.environ.pop("MQTT_PUB_PASS", None)
        self._patch = mock.patch.object(sp.mqttcfg, "Client", FakeClient)
        self._patch.start()
        FakeClient.instances = []
        FakeInfo.instances = []
        FakeClient.fail_rc = 0
        self._reset()

    def tearDown(self):
        self._reset()
        self._patch.stop()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def _reset(self):
        sp._client = None
        sp._client_error = None
        sp._pubs.clear()
        sp._pending.clear()
        sp._mqtt_warned = False
        sp._mqtt_last_warn = 0.0
        sp._conn_fail_last = 0.0
        sp._disc_last = 0.0

    def test_single_client_tls_and_credentials(self):
        sp.mqtt_pub("t/a", "1")
        sp.mqtt_pub("t/b", "2")
        self.assertEqual(len(FakeClient.instances), 1,
                         "un solo client per tutti i topic")
        client = FakeClient.instances[0]
        self.assertEqual((client.user, client.password),
                         ("ambilight-pub", "pub-secret"))
        self.assertEqual((client.host, client.port),
                         ("lorenzo0932.duckdns.org", 8883))
        self.assertEqual(client.cert_reqs, ssl.CERT_REQUIRED)
        self.assertIs(client.insecure, False,
                      "hostname verification obbligatoria")
        self.assertEqual([p["topic"] for p in client.published],
                         ["t/a", "t/b"])
        self.assertEqual([p["payload"] for p in client.published], ["1", "2"])
        self.assertFalse(client.disconnected)

    def test_one_shot_keeps_shared_client_and_close_waits(self):
        sp.mqtt_pub("fedora/light/start", "1", qos=1)
        sp.mqtt_close_topic("fedora/light/start")
        self.assertNotIn("fedora/light/start", sp._pubs)
        client = FakeClient.instances[0]
        self.assertFalse(client.disconnected,
                         "chiudere un topic non chiude il client paho")
        sp.mqtt_pub("fedora/light/end", "1", qos=1)
        sp.mqtt_close()
        self.assertTrue(client.disconnected)
        self.assertFalse(client.loop_running)
        self.assertEqual([p["qos"] for p in client.published], [1, 1])
        self.assertTrue(all(info.waited for info in FakeInfo.instances))
        self.assertIsNone(sp._client)

    def test_qos1_before_connect_is_queued_by_paho(self):
        # paho accoda i QoS1 anche se publish() ritorna MQTT_ERR_NO_CONN:
        # il wrapper deve considerarlo valido e attenderlo alla chiusura.
        FakeClient.fail_rc = 4
        sp.mqtt_pub("fedora/light/start", "1", qos=1)
        client = FakeClient.instances[0]
        self.assertEqual(len(sp._pending), 1)
        self.assertIn("fedora/light/start", sp._pubs)
        self.assertEqual(len(client.published), 1)
        sp.mqtt_close()
        self.assertEqual(len(client.published), 1,
                         "nessun secondo publish: lo invia paho")
        self.assertTrue(FakeInfo.instances[0].waited)

    def test_publish_error_returns_false(self):
        client = FakeClient()
        client.rc = 4  # MQTT_ERR_NO_CONN
        pub = sp.Publisher("t/x", client)
        self.assertFalse(pub.publish("x"))
        client.rc = 0
        self.assertTrue(pub.publish("y"))

    def test_missing_credentials_is_not_fatal(self):
        os.environ["MQTT_SECRETS_FILE"] = os.path.join(self._tmp.name,
                                                       "missing")
        os.environ.pop("CREDENTIALS_DIRECTORY", None)
        sp._client = None
        sp.mqtt_pub("t/x", "1")
        self.assertIsNone(sp._client)
        self.assertEqual(FakeClient.instances, [])

    def test_credentials_from_systemd_directory(self):
        os.environ.pop("MQTT_SECRETS_FILE", None)
        cred_dir = os.path.join(self._tmp.name, "cred")
        os.makedirs(cred_dir)
        with open(os.path.join(cred_dir, "ambilight-mqtt"), "w") as fh:
            fh.write("MQTT_PUB_USER=ambilight-pub\n"
                     "MQTT_PUB_PASS=pub-secret\n"
                     "MQTT_KBD_USER=ambilight-kbd\n"
                     "MQTT_KBD_PASS=kbd-secret\n")
        os.environ["CREDENTIALS_DIRECTORY"] = cred_dir
        self.assertEqual(sp.mqttcfg.load_credentials("pub"),
                         ("ambilight-pub", "pub-secret"))
        self.assertEqual(sp.mqttcfg.load_credentials("kbd"),
                         ("ambilight-kbd", "kbd-secret"))

    def test_secrets_do_not_enter_environment(self):
        sp.mqtt_pub("t/a", "1")
        self.assertNotIn("MQTT_PUB_PASS", os.environ)
        self.assertNotIn("MQTT_PUB_USER", os.environ)
        self.assertEqual(os.environ["MQTT_SECRETS_FILE"], self.secrets)

    def test_tls_defaults(self):
        for key in ("MQTT_HOST", "MQTT_PORT", "MQTT_TLS"):
            os.environ.pop(key, None)
        self.assertEqual(sp.mqttcfg.settings(),
                         ("lorenzo0932.duckdns.org", 8883, True))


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
