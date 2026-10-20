"""GStreamer: import lazy (KMS) e conversione sample -> numpy (portal)."""
import subprocess
import sys
import unittest

import numpy as np

from support import BASE, import_portal

sp = None


def setUpModule():
    global sp
    sp = import_portal()


class GstTest(unittest.TestCase):
    def test_not_imported_at_startup(self):
        out = subprocess.check_output(
            [sys.executable, "-c",
             "import screenshot_portal as s; print(s._gst)"],
            cwd=BASE, text=True, timeout=30)
        self.assertEqual(out.strip(), "None",
                         "GStreamer deve restare lazy nel backend KMS")

    def test_sample_to_frame(self):
        Gst, _ = sp.gst()
        self.assertTrue(Gst.is_initialized())
        arr = np.zeros((135, 240, 3), np.uint8)
        arr[..., 0] = 200
        buf = Gst.Buffer.new_wrapped(arr.tobytes())
        caps = Gst.Caps.from_string(
            "video/x-raw,format=RGB,width=240,height=135")
        frame = sp.sample_to_frame(Gst.Sample.new(buf, caps, None, None))
        self.assertIsNotNone(frame)
        self.assertEqual(frame.shape, (135, 240, 3))
        self.assertEqual(int(frame[0, 0, 0]), 200)
        self.assertEqual(int(frame[0, 0, 1]), 0)


if __name__ == "__main__":
    unittest.main()
