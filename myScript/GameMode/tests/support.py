"""Supporto comune ai test di GameMode.

I test "software" girano sempre e non toccano hardware. Quelli che aprono una
finestra fullscreen, leggono KMS o scrivono sulla tastiera sono opt-in:

    AMBILLIGHT_HW_TESTS=1 python3 -m unittest discover -s tests -v

La scrittura reale sulla Drevo richiede anche AMBILLIGHT_KBD_HW=1.
"""
import os
import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

HW = os.environ.get("AMBILLIGHT_HW_TESTS") == "1"
KBD_HW = HW and os.environ.get("AMBILLIGHT_KBD_HW") == "1"


def import_portal():
    """Importa screenshot_portal, o salta il test se mancano gi/GStreamer."""
    try:
        import screenshot_portal as sp
    except (ImportError, ValueError) as exc:  # gi assente o typelib mancante
        raise unittest.SkipTest(f"gi/GStreamer non disponibili: {exc}")
    return sp


def require_hw():
    if not HW:
        raise unittest.SkipTest("test hardware: richiede AMBILLIGHT_HW_TESTS=1")


def daemon_running():
    """True se un ambilight daemon vivo detiene il pidfile."""
    try:
        with open("/tmp/ambilight_daemon.pid") as f:
            pid = int(f.read().strip())
    except (OSError, ValueError):
        return False
    return os.path.exists(f"/proc/{pid}")
