#!/usr/bin/env python3
"""Helper per drevo_keyboard_sync.py: applica un colore alla Drevo.

Due modalita':

- argv:    kbd_apply_one.py R G B BRI_PCT   (una scrittura ed esce)
- --stdin: legge righe "R G B BRI_PCT" da stdin e risponde "OK" / "ERR ...",
  restando vivo. Il daemon lo usa come processo persistente: niente spawn di
  un interprete per ogni cambio colore (~70 ms e ~28 MB transitori in meno).

Il subprocess con timeout resta la barriera di sicurezza: se un transfer
libusb si blocca per sempre, il daemon uccide il figlio e lo riavvia.
"""
import sys

from dtv2 import dtv2


def parse(line):
    args = line.split()
    if len(args) != 4:
        raise ValueError("attesi 4 valori: R G B BRI_PCT")
    r, g, b, bri = (int(x) for x in args)
    return (r, g, b), bri


def apply(values):
    rgb, bri = values
    dtv2().static(rgb, brightness=bri)


def main():
    if "--stdin" in sys.argv[1:]:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                apply(parse(line))
                print("OK", flush=True)
            except Exception as e:  # il daemon decide se uccidere/riprovare
                print(f"ERR {e}", flush=True)
        return 0
    try:
        apply(parse(" ".join(sys.argv[1:])))
    except Exception as e:
        sys.stderr.write(f"{e}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
