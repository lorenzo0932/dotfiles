# Test GameMode

Suite standard library (`unittest`), senza dipendenze aggiuntive.

## Test software (sempre)

Dalla cartella `GameMode/`:

```bash
python3 -m unittest discover -s tests -v
```

Coprono:

- `test_color.py`: regressione numerica di `dominant_hsv` (float32 nuova vs
  float64 precedente) su colori solidi, grigio, scena bimodale, gradienti,
  frame casuali e bordo colorato (maschera edge). Non richiede hardware.
- `test_core.py`: parser argomenti (`--x=v` e `--x v`) e publisher MQTT
  persistente con un `mosquitto_pub` finto (una connessione per topic, ordine,
  riavvio dopo morte, binario mancante).
- `test_gst.py`: GStreamer resta lazy nel backend KMS; `sample_to_frame`
  converte un sample RGB in array numpy.
- `test_keyboard.py`: protocollo `kbd_apply_one.py --stdin` (OK/ERR), timeout
  con kill, ripartenza, watchdog che chiude l'helper inattivo, alba/tramonto.
  Usa uno stub di `dtv2`: nessuna scrittura reale.

I test che richiedono `gi`/GStreamer vengono saltati se le typelib mancano.

## Test hardware (opt-in)

```bash
AMBILLIGHT_HW_TESTS=1 python3 -m unittest discover -s tests -v
```

Aggiungono `test_kms_hw.py`:

- reader KMS reale (frame 320x180, immutabilità, timestamp, stop);
- daemon completo con publisher finto: start/end, una connessione per topic,
  `frame_age` mediano < 200 ms;
- follow monitor: al massimo 8 invocazioni di `modetest` in 8 s (startup),
  invece del polling ogni 2 s.

Aprono una finestra **ffplay fullscreen** con un pattern animato: serve perché
`kmsgrab` emette frame solo sui page flip (schermo fermo = nessun frame).
Non pubblicano nulla di reale, ma il daemon scrive nel log reale
`~/.local/state/ambilight/ambilight.log` (può ruotarlo a 8 MB).

La scrittura reale sulla Drevo richiede un doppio opt-in:

```bash
AMBILLIGHT_HW_TESTS=1 AMBILLIGHT_KBD_HW=1 \
  python3 -m unittest discover -s tests -p 'test_keyboard.py' -v
```

## Cosa non è coperto

- Backend **portal** end-to-end: richiede il dialogo ScreenCast.
- Broker MQTT reale e strip/camera: i test usano un publisher finto.
- Caduta di rete del broker e riconnessione.
- Soak test lunghi (la suite hardware dura ~30 s).
