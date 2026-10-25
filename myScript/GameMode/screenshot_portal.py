#!/usr/bin/env python3
"""Ambilight daemon: due backend di cattura, stessa analisi/MQTT.

- portal (default): sessione ScreenCast XDG portal + GStreamer appsink.
  Pipeline PERSISTENTE: pipewiresrc -> videoconvert -> videoscale -> appsink
  gira in continuo (niente pngenc/filesink/magick per frame).
- kms: lettura diretta dello scanout-buffer via DRM/KMS con ffmpeg-kmsgrab
  (stile Sunshine, richiede cap_sys_admin sul binario): NESSUN dialogo
  "Condividi schermo", nemmeno con 2 monitor. Vedi kms_capture.py.

Un thread del backend aggiorna l'ultimo frame; il main loop GLib analizza al
massimo ogni INTERVAL, in modo event-driven (nuovo seq KMS oppure pull
dell'ultimo sample appsink), calcola il colore dominante (numpy vettorizzato)
e pubblica "h,s,b" su una connessione MQTT persistente.
Alla terminazione pubblica fedora/light/end e chiude la sessione.
Uso: screenshot_portal.py daemon [--immersive] [--verbose]
     [--backend portal|kms] [--connector NOME] [--crtc ID] [--no-follow]
(con --immersive pubblica lo stesso colore, attenuato, anche sulla luce
camera: fedora/light/cam/color — il soffitto fa da luce ambiente)
"""
import collections
import json
import os
import secrets
import signal
import sys
import threading
import time

import numpy as np

import mqtt_ambilight as mqttcfg

import gi
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

_gst = None


def gst():
    """Importa GStreamer solo sul backend portal (in KMS sono ~8 MB inutili)."""
    global _gst
    if _gst is None:
        gi.require_version("Gst", "1.0")
        gi.require_version("GstApp", "1.0")
        from gi.repository import Gst, GstApp
        Gst.init(None)
        _gst = (Gst, GstApp)
    return _gst

INTERVAL = 0.2        # secondi tra un'analisi colore e l'altra
FRAME_POLL = 0.05     # poll del main loop; l'analisi resta limitata a INTERVAL
CAPTURE_FPS = 10      # frame/s del backend KMS (era 5: -100 ms di latenza)
FOLLOW_CHECK = 2.0    # kms follow: controllo economico (stat) del monitor-file
FOLLOW_FULL_CHECK = 20.0  # ... e ri-enumerazione DRM completa ogni 20s
# Transizioni "cinematiche" a pochi step: il daemon pubblica il target solo
# quando la scena si e' allontanata abbastanza dall'ultimo colore inviato e
# solo ogni COOLDOWN secondi; sono i device a fare le transizioni fluide
# (fade nativo della luce camera, fade hardware della strip LED regolato da
# dp26=150, ~700°/s misurato: 180° in 200-300ms). Cooldown > durata fade di
# un passo (30° a ~700°/s = ~40ms): ogni cambio e' un passaggio lungo e
# continuo che arriva a destinazione, senza interruzioni a meta'. Rate e
# cooldown al limite del canale localtuya: 20/20 publish senza perdite fino
# a 200ms, perdite a 100ms; INTERVAL 0.2s = 5Hz e' il massimo sicuro.
PUB_HUE_DEG = 30.0    # soglia minima di spostamento hue per pubblicare
PUB_SAT_DELTA = 0.2   # soglia minima di variazione saturazione
COOLDOWN = 0.2        # intervallo minimo (s) tra due publish: pari al limite
                      # misurato del canale (20/20 ok a 200ms, perdite a 100ms)
LOCK_DEG = 25.0       # color lock: i tick di conferma richiesti devono stare
                      # dentro questa banda. Il numero di tick richiesti e'
                      # adattivo: 1 per salti >120°, 2 per >60°, 4 per il resto
                      # (a INTERVAL 0.2: 200/400/800ms di reazione)
DOMINANCE = 1.5       # soglia di dominanza: se un cluster hue lontano (>4 bin,
                      # ~80°) ha energia >= vincente/DOMINANCE la scena e'
                      # bimodale ambigua (es. personaggio caldo + sfondo
                      # freddo, tipico anime): il bin vincente e' bistabile e
                      # flippa tra frame. Il colore resta l'ultimo applicato,
                      # ma la bri continua a seguire la scena. 1.0 = disattiva.
PERSIST_DEG = 90.0    # salti hue > PERSIST_DEG richiedono conferma di
                      # persistenza direzionale prima del publish
PERSIST_TICKS = 1     # tick consecutivi (INTERVAL 0.2 = 200ms) con il colore
                      # lontano dall'ultimo pubblicato per accettare il salto:
                      # i battiti A-B-A non accumulano mai il lock (spread) e la
                      # soglia DOMINANCE li blocca; i cambi scena reali
                      # (energia 2.5-3.7x) passano in ~200ms. Ridotto da 2 a 1
                      # (test/latency 2026-10-01: -400ms sui salti grandi,
                      # nessun flap sul contenuto testato)
# --- LUMINOSITA' DINAMICA ---
# La bri segue la luce TOTALE del monitor (media del canale Value su tutto il
# frame, NON mascherata): stanza che scende nelle scene scure. Curva gamma per
# non far "gridare" le scene medie. La bri cambia con deadband PUB_BRI_DELTA e
# holdoff BRIGHT_HOLD; un cambio colore valido fa "cavalcare" la bri nello
# stesso publish (gratis per il controller).
BRIGHT_MIN = 25        # luminosita' pct minima (scena scurissima, stanza mai spenta)
BRIGHT_MAX = 95        # luminosita' pct massima (scena chiarissima)
BRIGHT_GAMMA = 1.5     # gamma: il buio percepito scende piu' veloce del valore
PUB_BRI_DELTA = 12.0  # variazione minima di bri (%) per il cambio di SOLA bri
BRIGHT_HOLD = 3.0     # attesa minima (s) tra due cambi di sola luminosita'
# Edge masking: il peso dell'analisi e' spostato dal centro verso i bordi del
# frame (effetto ambilight: le luci estendono la periferia dello schermo). Il
# centro mantiene EDGE_FLOOR di peso, la periferia ha il peso pieno quando c'e'
# colore uniforme, ma eventi iper-saturi al centro non svaniscono del tutto.
EDGE_WEIGHT = True    # True attiva la vignette spaziale sui bin hue
EDGE_FLOOR = 0.30     # peso al centro (0.30) vs bordi (1.0)
EDGE_POWER = 2.0      # curva quadratica: centro piu' isolato (1.0 = lineare)
# --- MODALITA' IMMERSIVA (--immersive) ---
# La strip LED e' la bias light (colore dominante pieno); la luce camera
# (soffitto) fa da luce ambiente: stesso hue ma intensita' fortemente
# attenuata (stato dell'arte: le accent lights non devono staccare dal
# contenuto ma nemmeno illuminare la stanza a pieno regime). La camera
# segue 1:1 con lo stesso rate: conferma DP a ~17ms e fade fluido fino a
# 200ms (piu' veloce della strip), quindi nessuna decimazione necessaria.
CAM_SAT_SCALE = 0.7   # saturazione del soffitto = sat della scena * 0.7
CAM_BRI_SCALE = 0.25  # luminosita' del soffitto = bri della scena * 0.25
# Stabilita' del colore: la tinta e' la media gaussiana pesata dei bin hue
# attorno al bin con piu' energia (sigma ~40°), quindi aree piccole ma sature
# (es. mani in movimento) non fanno cambiare colore alle luci.
# MQTT: host/porta/TLS e credenziali in mqtt_ambilight.py (TLS 8883).
STATE_DIR = os.path.expanduser("~/.local/state/ambilight")
STATE_FILE = os.path.join(STATE_DIR, "screencast.json")
LOG = os.path.join(STATE_DIR, "ambilight.log")
LOG_MAX_BYTES = 8 * 1024 * 1024

NBINS = 18
BIN_THETA = (np.arange(NBINS) + 0.5) / NBINS * 2.0 * np.pi
BIN_DIST_IDX = np.arange(NBINS)

bus = None
loop = GLib.MainLoop()


def session_bus():
    global bus
    if bus is None:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    return bus


s = {"session": None, "node": None, "fd": None, "restore_token": None,
     "cur_hsv": None, "last_pub": None, "last_pub_time": 0.0,
     "hhist": collections.deque(maxlen=4),
     "dir_hold": 0,
     "pipeline": None, "sink": None,
     "running": True, "edge_mask": None, "edge_mask_shape": (0, 0),
     "last_bri_time": 0.0, "last_analyze": 0.0, "analyzed_seq": -1,
     "shutting_down": False}


_dirs_ready = False


def log(msg, verbose=False):
    global _dirs_ready
    if verbose and not s.get("verbose"):
        return
    line = time.strftime("%H:%M:%S") + " " + str(msg)
    print(line, flush=True)
    try:
        if not _dirs_ready:
            os.makedirs(STATE_DIR, exist_ok=True)
            _dirs_ready = True
        with open(LOG, "a") as f:
            f.write(line + "\n")
    except OSError:
        pass


def rotate_log():
    """Ruota il log all'avvio (prima cresceva senza limite: 48 MB)."""
    try:
        if os.path.getsize(LOG) > LOG_MAX_BYTES:
            os.replace(LOG, LOG + ".1")
    except OSError:
        pass


# ---------- MQTT (paho, TLS 8883, credenziali least-privilege) ----------

_mqtt_warned = False
_mqtt_last_warn = 0.0
_conn_fail_last = 0.0
_disc_last = 0.0
_client = None
_client_lock = threading.Lock()
_client_error = None
_pubs = {}
_pending = []


def _on_connect(client, userdata, flags, reason_code, properties=None):
    if reason_code == 0:
        log("MQTT connesso (TLS 8883, ambilight-pub)")
    else:
        log(f"MQTT connessione rifiutata: {reason_code}")


def _on_connect_fail(client, userdata):
    global _conn_fail_last
    now = time.monotonic()
    if now - _conn_fail_last > 30:
        _conn_fail_last = now
        log("MQTT connessione fallita, riprovo")


def _on_disconnect(client, userdata, *args):
    global _disc_last
    if s.get("shutting_down"):
        return
    reason = args[1] if len(args) >= 2 else (args[0] if args else 0)
    if reason in (0, None):
        return
    now = time.monotonic()
    if now - _disc_last > 30:
        _disc_last = now
        log(f"MQTT disconnesso ({reason}), riconnessione")


def mqtt_client():
    """Client paho condiviso; creato al primo publish e auto-riconnect."""
    global _client, _client_error
    with _client_lock:
        if _client is not None:
            return _client
        try:
            client, host, port = mqttcfg.new_client(
                "pub", f"ambilight-pub-{os.getpid()}")
        except (mqttcfg.MissingCredentials, mqttcfg.MqttUnavailable,
                OSError, ValueError) as e:
            msg = str(e)
            if msg != _client_error:
                _client_error = msg
                log(f"MQTT non disponibile: {msg}")
            return None
        client.on_connect = _on_connect
        client.on_disconnect = _on_disconnect
        client.on_connect_fail = _on_connect_fail
        try:
            client.connect_async(host, port, keepalive=60)
            client.loop_start()
        except (OSError, ValueError) as e:
            log(f"MQTT connessione fallita: {e}")
            try:
                client.loop_stop()
            except Exception:
                pass
            return None
        _client = client
        _client_error = None
        return _client


class Publisher:
    """Wrapper su un topic del client paho condiviso.

    QoS 0 per i colori (latenza, nessuna coda se offline); QoS 1 per
    start/end, così paho li accoda durante la riconnessione e ``mqtt_close``
    può attenderne l'invio prima di uscire.
    """

    def __init__(self, topic, client=None, qos=0):
        self.topic = topic
        self.client = client if client is not None else mqtt_client()
        self.qos = qos
        self.last_info = None

    def publish(self, msg):
        if self.client is None:
            return False
        try:
            info = self.client.publish(self.topic, str(msg), qos=self.qos,
                                       retain=False)
        except (OSError, ValueError) as e:
            log(f"publish MQTT fallito su {self.topic}: {e}")
            return False
        self.last_info = info
        return getattr(info, "rc", 1) == 0

    def close(self):
        self.client = None


def mqtt_pub(topic, msg, qos=0):
    global _mqtt_warned, _mqtt_last_warn
    client = mqtt_client()
    if client is None:
        return
    pub = _pubs.get(topic)
    if pub is None or pub.qos != qos:
        if pub is not None:
            pub.close()
        pub = _pubs[topic] = Publisher(topic, client, qos)
    if pub.publish(msg):
        if qos > 0 and pub.last_info is not None:
            _pending.append(pub.last_info)
        return
    rc = getattr(pub.last_info, "rc", None)
    no_conn = getattr(mqttcfg.mqtt, "MQTT_ERR_NO_CONN", 4)
    if qos > 0 and rc == no_conn:
        # paho ha già messo il QoS1 nella sua coda: lo invierà al connect.
        if pub.last_info is not None:
            _pending.append(pub.last_info)
        log(f"MQTT non connesso: {topic} in coda (QoS1)")
        return
    now = time.monotonic()
    if not _mqtt_warned or now - _mqtt_last_warn > 10:
        _mqtt_warned = True
        _mqtt_last_warn = now
        log(f"publish fallito su {topic} (broker non connesso?)")


def mqtt_close_topic(topic):
    """Dimentica il wrapper di un topic usato una sola volta (start/end).

    Il client paho resta condiviso: non si apre/chiude una connessione per
    ogni topic.
    """
    pub = _pubs.pop(topic, None)
    if pub is not None:
        pub.close()


def mqtt_close():
    global _client
    for pub in _pubs.values():
        pub.close()
    _pubs.clear()
    for info in _pending:
        try:
            info.wait_for_publish(timeout=2.0)
        except Exception:
            pass
    _pending.clear()
    client, _client = _client, None
    if client is None:
        return
    try:
        client.disconnect()
    except Exception:
        pass
    try:
        client.loop_stop()
    except Exception:
        pass


def vdict(d):
    return GLib.Variant("a{sv}", {k: v for k, v in d.items()})


def call(path, iface, method, payload, cb):
    session_bus().call("org.freedesktop.portal.Desktop", path, iface, method,
             payload, None, Gio.DBusCallFlags.NONE, 15000, None, cb)


def req_path(token):
    sender = session_bus().get_unique_name().replace(".", "_")
    return f"/org/freedesktop/portal/desktop/request/{sender[1:]}/{token}"


def pre_subscribe(token, cb):
    path = req_path(token)
    session_bus().signal_subscribe(None, "org.freedesktop.portal.Request", "Response",
                         path, None, Gio.DBusSignalFlags.NONE, cb)
    return path


def session_path(token):
    sender = session_bus().get_unique_name().replace(".", "_")
    return f"/org/freedesktop/portal/desktop/session/{sender[1:]}/{token}"


# ---------- fase ScreenCast ----------

def setup_session():
    tok = "sh_" + secrets.token_hex(8)
    s["session"] = session_path(tok)
    payload = vdict({"session_handle_token": GLib.Variant("s", tok)})
    call("/org/freedesktop/portal/desktop", "org.freedesktop.portal.ScreenCast",
         "CreateSession", GLib.Variant.new_tuple(payload), on_session_created)


def on_session_created(conn, res):
    try:
        conn.call_finish(res)
    except GLib.Error as e:
        log(f"CreateSession err: {e}")
        loop.quit()
        return
    log(f"sessione: {s['session']}")
    try:
        state = json.load(open(STATE_FILE))
        s["restore_token"] = state.get("restore_token")
    except Exception:
        pass
    select_sources()


def on_response_log(label):
    def cb(sub, sender, obj, iface, sig, params):
        code = params[0]
        results = params[1].unpack() if isinstance(params[1], GLib.Variant) else params[1]
        log(f"{label} response code={code} results={results}")
        handle_code(label, code, results)
    return cb


def select_sources():
    tok = "pw_" + secrets.token_hex(8)
    pre_subscribe(tok, on_response_log("SelectSources"))
    opts = {"handle_token": GLib.Variant("s", tok),
            "types": GLib.Variant("u", 1),
            "persist_mode": GLib.Variant("u", 2)}
    if s["restore_token"]:
        opts["restore_token"] = GLib.Variant("s", s["restore_token"])
    payload = GLib.Variant.new_tuple(GLib.Variant("o", s["session"]), vdict(opts))
    call("/org/freedesktop/portal/desktop", "org.freedesktop.portal.ScreenCast",
         "SelectSources", payload, on_select_call)


def on_select_call(conn, res):
    try:
        conn.call_finish(res)
    except GLib.Error as e:
        log(f"SelectSources err: {e}")
        loop.quit()


def handle_code(label, code, results):
    if label == "SelectSources":
        if code != 0:
            log("SelectSources rifiutata, esco")
            loop.quit()
        else:
            start_stream()
    elif label == "Start":
        if code != 0:
            log("Start fallita, esco")
            loop.quit()
            return
        try:
            st = results["streams"][0]
            s["node"] = st[0]
            log(f"stream: node={s['node']} props={st[1]}")
        except Exception as e:
            log(f"parse streams err: {e}")
            loop.quit()
            return
        if results.get("restore_token"):
            s["restore_token"] = results["restore_token"]
            try:
                json.dump({"restore_token": s["restore_token"]}, open(STATE_FILE, "w"))
            except OSError as e:
                log(f"salvataggio token err: {e}")
        log(f"stream pronto: node={s['node']}")
        open_pipewire()


def start_stream():
    tok = "st_" + secrets.token_hex(8)
    pre_subscribe(tok, on_response_log("Start"))
    opts = {"handle_token": GLib.Variant("s", tok)}
    payload = GLib.Variant.new_tuple(GLib.Variant("o", s["session"]),
                                     GLib.Variant("s", ""), vdict(opts))
    call("/org/freedesktop/portal/desktop", "org.freedesktop.portal.ScreenCast",
         "Start", payload, on_start_call)


def on_start_call(conn, res):
    try:
        conn.call_finish(res)
    except GLib.Error as e:
        log(f"Start err: {e}")
        loop.quit()


def open_pipewire():
    def on_fd(conn, res):
        try:
            _, fd_list = conn.call_with_unix_fd_list_finish(res)
        except GLib.Error as e:
            log(f"OpenPipeWireRemote err: {e}")
            loop.quit()
            return
        try:
            fds = fd_list.steal_fds()
            s["fd"] = fds[0]
            log(f"fd PipeWire: {s['fd']}")
        except Exception as e:
            log(f"parse fd err: {e}")
            loop.quit()
            return
        loop_ready()

    payload = GLib.Variant.new_tuple(GLib.Variant("o", s["session"]), vdict({}))
    session_bus().call_with_unix_fd_list(
        "org.freedesktop.portal.Desktop",
        "/org/freedesktop/portal/desktop",
        "org.freedesktop.portal.ScreenCast", "OpenPipeWireRemote",
        payload, None, Gio.DBusCallFlags.NONE, 15000,
        Gio.UnixFDList(), None, on_fd)


# ---------- fase pipeline persistente ----------

def loop_ready():
    Gst, _ = gst()
    log("loop avviato")
    mqtt_pub("fedora/light/start", "1", qos=1)
    mqtt_close_topic("fedora/light/start")
    desc = (f"pipewiresrc fd={s['fd']} path={s['node']} "
            f"! videoconvert ! videoscale ! video/x-raw,width=240,format=RGB "
            f"! appsink name=sink max-buffers=1 drop=True")
    pipeline = Gst.parse_launch(desc)
    s["pipeline"] = pipeline
    bus_msg = pipeline.get_bus()
    bus_msg.add_signal_watch()

    def on_bus_msg(bus_obj, msg):
        if msg.type == Gst.MessageType.ERROR:
            err, dbg = msg.parse_error()
            log(f"gstreamer err: {err.message} ({dbg})")
        elif msg.type == Gst.MessageType.EOS:
            log("gstreamer EOS")

    bus_msg.connect("message", on_bus_msg)
    s["sink"] = pipeline.get_by_name("sink")
    pipeline.set_state(Gst.State.PLAYING)
    GLib.timeout_add(int(FRAME_POLL * 1000), analyze)
    analyze()


def sample_to_frame(sample):
    """Estrae un frame numpy RGB dall'ultimo sample appsink (pull, non push)."""
    Gst, _ = gst()
    buf = sample.get_buffer()
    caps = sample.get_caps()
    if buf is None or caps is None:
        return None
    info = caps.get_structure(0)
    ok_w, w = info.get_int("width")
    ok_h, h = info.get_int("height")
    if not (ok_w and ok_h):
        return None
    success, mapinfo = buf.map(Gst.MapFlags.READ)
    if not success:
        return None
    try:
        n = w * h * 3
        arr = np.frombuffer(mapinfo.data, dtype=np.uint8)
        if arr.size < n:
            return None
        return arr[:n].reshape(h, w, 3).copy()
    finally:
        buf.unmap(mapinfo)


def analyze():
    """Analizza al massimo ogni INTERVAL, sull'ultimo frame disponibile.

    KMS: event-driven sul seq del reader (niente thread pump e timer sfalsati).
    Portal: pull dell'ultimo sample (niente callback Python a 60-120 Hz).
    """
    now = time.monotonic()
    if now - s["last_analyze"] < INTERVAL:
        return True
    reader = s.get("kms_reader")
    if reader is not None:
        seq = reader.seq
        if seq == s["analyzed_seq"]:
            return True
        frame = reader.get_frame()
        frame_ts = reader.frame_time
        s["analyzed_seq"] = seq
    else:
        sink = s.get("sink")
        sample = sink.try_pull_sample(0) if sink is not None else None
        if sample is None:
            log("nessun frame ancora", verbose=True)
            return True
        frame = sample_to_frame(sample)
        frame_ts = now
    if frame is None:
        return True
    s["last_analyze"] = now
    t0 = time.perf_counter()
    publish_color(frame)
    dt = (time.perf_counter() - t0) * 1000
    log(f"analisi: {dt:.0f}ms frame_age: {(now - frame_ts) * 1000:.0f}ms",
        verbose=True)
    return True


def dominant_hsv(rgb):
    """Colore dominante: hue calcolato come media gaussiana pesata dei bin
    attorno al bin con piu' energia (sigma = 2 bin, ~40°).

I bin lontani dal vincente contribuiscono quasi zero: le aree piccole ma
    sature (mani, oggetti in movimento) non spostano il colore delle luci e
    non ci sono fluttuazioni tra colori quasi opposti. Sat/lum dalla media
    dei pixel del bin vincente (colore vivo). Ritorna (h, s, v) in [0,1),
    None se la scena e' quasi senza colore.

    Il gate "scena senza colore" usa l'energia NON mascherata (stessa soglia
    del comportamento originale); la maschera EDGE_WEIGHT pesa solo la scelta
    del bin vincente, spostando il colore verso i bordi dello schermo."""
    f = rgb.astype(np.float32)
    f *= np.float32(1.0 / 255.0)
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    d = mx - mn
    hue = np.zeros_like(r)
    sat = np.zeros_like(r)
    m = d > 0
    if m.any():
        dm = d[m]
        mxm = mx[m]
        rm, gm, bm = r[m], g[m], b[m]
        sat[m] = dm / np.where(mxm == 0, np.float32(1.0), mxm)
        hr = ((gm - bm) / dm) % 6
        hg = ((bm - rm) / dm + 2)
        hb = ((rm - gm) / dm + 4)
        # dove mx==r -> hr; mx==g -> hg; altrimenti hb
        hue[m] = np.where(mxm == rm, hr, np.where(mxm == gm, hg, hb)) / 6.0
    val = mx
    energy = sat * val
    scene_v = float(val.mean(dtype=np.float64))
    if energy.sum(dtype=np.float64) < 0.012 * r.size:
        # scena quasi senza colore: nessun publish, si mantiene l'ultimo
        # colore gia' applicato alle luci
        return None
    if EDGE_WEIGHT:
        h_frame, w_frame = r.shape
        if s["edge_mask_shape"] != (h_frame, w_frame):
            yy, xx = np.indices((h_frame, w_frame))
            dy = np.abs(yy - h_frame / 2.0) / (h_frame / 2.0)
            dx = np.abs(xx - w_frame / 2.0) / (w_frame / 2.0)
            dist = np.maximum(dx, dy)
            s["edge_mask"] = (EDGE_FLOOR + (1.0 - EDGE_FLOOR) *
                              (dist ** EDGE_POWER)).astype(np.float32)
            s["edge_mask_shape"] = (h_frame, w_frame)
        energy = energy * s["edge_mask"]
    # Un solo calcolo degli indici di bin (prima era fatto due volte in int64)
    bi = (hue * NBINS).astype(np.int16) % NBINS
    bsum = np.bincount(bi.ravel(), weights=energy.ravel(),
                       minlength=NBINS).astype(np.float64)
    best = int(np.argmax(bsum))
    dist = np.abs((BIN_DIST_IDX - best + NBINS // 2) % NBINS - NBINS // 2)
    # Soglia di dominanza: se il cluster hue lontano (>4 bin, ~80°) con piu'
    # energia rivaleggia col vincente, la scena e' bimodale ambigua (due poli
    # di energia paragonabile, es. soggetto caldo su sfondo freddo). In questo
    # caso il bin vincente e' bistabile e flipperebbe tra i due poli a ogni
    # frame: il colore resta l'ultimo applicato alle luci (il publish del
    # colore e' soppresso), ma la bri continua a seguire la scena (sentinella
    # (None, scene_v)). Il gate usa l'energia mascherata.
    if DOMINANCE > 1.0:
        rival = bsum[dist >= 4]
        if rival.size and rival.max() > bsum[best] / DOMINANCE:
            return None, scene_v
    # peso gaussiano circolare attorno al bin vincente
    w = np.exp(-(dist ** 2) / (2 * 2.0 ** 2))
    sin_s = float(np.sum(bsum * w * np.sin(BIN_THETA)))
    cos_s = float(np.sum(bsum * w * np.cos(BIN_THETA)))
    th = (np.arctan2(sin_s, cos_s) % (2.0 * np.pi)) / (2.0 * np.pi)
    # sat/lum dalla media dei pixel del bin vincente
    mbin = bi == best
    r_m = float(r[mbin].mean())
    g_m = float(g[mbin].mean())
    b_m = float(b[mbin].mean())
    mx_m = max(r_m, g_m, b_m)
    ts = 0.0 if mx_m <= 0 else (mx_m - min(r_m, g_m, b_m)) / mx_m
    return th, ts, scene_v, f"h{int(th * 360)}"


def send_pub(th, ts, b_pct, hue_label):
    h_deg = round(th * 360, 1)
    s_pct = round(ts * 100, 1)
    payload = f"{h_deg},{s_pct},{b_pct}"
    mqtt_pub("fedora/light/led/color", payload)
    log(f"pubblicato: {payload} [{hue_label}]")
    if s.get("immersive"):
        cam_s = round(ts * CAM_SAT_SCALE * 100, 1)
        cam_b = round(b_pct * CAM_BRI_SCALE, 1)
        cam_payload = f"{h_deg},{cam_s},{cam_b}"
        mqtt_pub("fedora/light/cam/color", cam_payload)
        log(f"camera (immersive): {cam_payload}")


def publish_color(frame):
    res = dominant_hsv(frame)
    if res is None:
        log("scena senza colore: nessun publish (ultimo colore mantenuto)", verbose=True)
        return
    now = time.monotonic()
    lp = s["last_pub"]
    if res[0] is None:
        # Scena bimodale ambigua: il colore e' bistabile, si tiene l'ultimo
        # applicato, ma la bri continua a seguire la scena (deadband +
        # holdoff come per i cambi di sola luminosita').
        _, scene_v = res
        gamma_v = scene_v ** BRIGHT_GAMMA
        b_pct = int(BRIGHT_MIN + (BRIGHT_MAX - BRIGHT_MIN) * gamma_v)
        b_pct = max(BRIGHT_MIN, min(BRIGHT_MAX, b_pct))
        s["dir_hold"] = 0
        if lp is None:
            return
        db = abs(b_pct - lp[2])
        if db >= PUB_BRI_DELTA and now - s["last_bri_time"] >= BRIGHT_HOLD \
                and now - s["last_pub_time"] >= COOLDOWN:
            s["last_pub"] = (lp[0], lp[1], b_pct)
            s["last_pub_time"] = now
            s["last_bri_time"] = now
            send_pub(lp[0], lp[1], b_pct, f"bri su scena ambigua ({db:.0f}%)")
        else:
            log(f"scena ambigua: colore fermo, bri invariata ({b_pct}%)", verbose=True)
        return
    th, ts, scene_v, hue_label = res
    ts = max(ts, 0.45)
    # Luminosita' dinamica: la bri segue la luce TOTALE del monitor (media di
    # val sull'intero frame) con curva gamma; floor BRIGHT_MIN per non spegnere
    # la stanza, tetto BRIGHT_MAX. Deadband PUB_BRI_DELTA + holdoff BRIGHT_HOLD
    # per non far "respirare" la luce su variazioni rapide della scena.
    gamma_v = scene_v ** BRIGHT_GAMMA
    b_pct = int(BRIGHT_MIN + (BRIGHT_MAX - BRIGHT_MIN) * gamma_v)
    b_pct = max(BRIGHT_MIN, min(BRIGHT_MAX, b_pct))
    s["hhist"].append(th)
    if lp is not None:
        dh = abs((th * 360 - lp[0] * 360 + 180) % 360 - 180)
        # Persistenza direzionale: un salto grande (dh > PERSIST_DEG) deve
        # restare lontano dall'ultimo colore pubblicato per PERSIST_TICKS tick
        # consecutivi (a INTERVAL 0.2: 400ms) prima di essere accettato. Le
        # scene bimodali fanno battere il colore tra due poli quasi opposti
        # (A-B-A): il contatore si resetta a ogni ritorno entro PERSIST_DEG,
        # quindi i battiti non superano mai la soglia. Un vero cambio scena e'
        # unidirezionale e arriva alla conferma in ~400ms (2.5-3.7x di energia
        # a favore, la soglia DOMINANCE non lo blocca).
        if dh > PERSIST_DEG:
            s["dir_hold"] += 1
            if s["dir_hold"] < PERSIST_TICKS:
                log(f"salto {dh:.0f}°: conferma {s['dir_hold']}/{PERSIST_TICKS}", verbose=True)
                return
        else:
            s["dir_hold"] = 0
    else:
        dh = 0.0
    # Cooldown: tra un publish e il successivo passa almeno COOLDOWN secondi,
    # cosi' il fade hardware arriva a destinazione prima del prossimo cambio.
    if now - s["last_pub_time"] < COOLDOWN:
        log(f"cooldown: prossimo publish tra {COOLDOWN - (now - s['last_pub_time']):.1f}s", verbose=True)
        return
    # Color lock adattivo: la stabilita' richiesta dipende da quanto il colore
    # attuale e' lontano dall'ultimo pubblicato. Cambi spettacolari (>120°)
    # richiedono solo 1 tick di conferma (200ms), cambi medi 2 tick, cambi
    # piccoli 4 tick: i flash brevi restano bloccati, i salti di scena grandi
    # arrivano subito. Un flash breve non fa cambiare le luci.
    if lp is not None:
        need = 1 if dh >= 120.0 else (2 if dh >= 60.0 else 4)
    else:
        need = 4
    hh = list(s["hhist"])[-need:]
    if len(hh) >= 2:
        spread = 0.0
        for i in range(len(hh)):
            for j in range(i + 1, len(hh)):
                d = abs((hh[i] - hh[j] + 0.5) % 1.0 - 0.5)
                if d > spread:
                    spread = d
        if spread > LOCK_DEG / 360.0:
            log(f"colore instabile (spread {spread * 360:.0f}°, need {need}): nessun publish", verbose=True)
            return
    # Gate di pubblicazione: cambio colore (deadband hue/sat) oppure cambio di
    # SOLA luminosita' (deadband PUB_BRI_DELTA + holdoff BRIGHT_HOLD). Un cambio
    # colore valido fa 'cavalcare' la bri nello stesso publish senza attese.
    if lp is not None:
        ds = abs(ts - lp[1])
        db = abs(b_pct - lp[2])
        color_changed = (dh >= PUB_HUE_DEG) or (ds >= PUB_SAT_DELTA)
        bri_changed = (db >= PUB_BRI_DELTA) and \
            (now - s["last_bri_time"] >= BRIGHT_HOLD)
        if not (color_changed or bri_changed):
            log(f"invariato ({hue_label} bri:{b_pct}%): nessun publish", verbose=True)
            return
    s["last_pub"] = (th, ts, b_pct)
    s["last_pub_time"] = now
    s["last_bri_time"] = now
    s["dir_hold"] = 0
    send_pub(th, ts, b_pct, hue_label)


# ---------- backend KMS (senza prompt, stile Sunshine) ----------

def _opt(name, default=None):
    """Accetta sia ``--opzione=valore`` sia ``--opzione valore``."""
    args = sys.argv[2:]
    for i, a in enumerate(args):
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
        if a == name and i + 1 < len(args):
            return args[i + 1]
    return default


def kms_follow():
    """Segue il monitor fullscreen riavviando il reader se cambia CRTC.

    Il monitor-file scritto dall'estensione viene controllato con uno stat
    (economico) ogni FOLLOW_CHECK; la ri-enumerazione DRM completa (2 spawn
    di modetest, 11 ms) parte solo se il file cambia o ogni FOLLOW_FULL_CHECK.
    Prima avveniva ogni 2 s = ~43.000 spawn/giorno anche con un solo monitor.
    """
    import kms_capture
    last_sig = None
    next_full = 0.0
    while s["running"]:
        time.sleep(FOLLOW_CHECK)
        if not s["running"] or s.get("kms_reader") is None:
            return
        try:
            st = os.stat(kms_capture.MONITOR_FILE)
            sig = (st.st_mtime_ns, st.st_ino)
        except OSError:
            sig = None
        now = time.monotonic()
        if sig == last_sig and now < next_full:
            continue
        last_sig = sig
        next_full = now + FOLLOW_FULL_CHECK
        try:
            target = kms_capture.pick_target(
                connector=s.get("kms_connector"),
                crtc=s.get("kms_crtc"), log=log)
        except Exception as e:
            log(f"kms follow: pick fallito: {e}")
            continue
        cur = s.get("kms_crtc_id")
        if target["crtc_id"] != cur:
            log(f"kms follow: switch {cur} -> {target['crtc_id']} "
                f"({target['name']})")
            try:
                s["kms_reader"].stop()
                reader = kms_capture.KMSReader(
                    target["crtc_id"], fps=CAPTURE_FPS, log=log)
                reader.start()
                s["kms_reader"] = reader
                s["kms_crtc_id"] = target["crtc_id"]
                s["analyzed_seq"] = -1
            except Exception as e:
                log(f"kms follow: riavvio fallito: {e}")


def loop_ready_kms():
    import kms_capture
    ok, msg = kms_capture.check_capable()
    if not ok:
        log(f"kms non utilizzabile: {msg}")
        loop.quit()
        return
    try:
        target = kms_capture.pick_target(
            connector=s.get("kms_connector"), crtc=s.get("kms_crtc"),
            log=log)
    except RuntimeError as e:
        log(f"kms: {e}")
        loop.quit()
        return
    n_out = len(kms_capture.active_outputs())
    if n_out > 1 and not s.get("kms_connector") and not s.get("kms_crtc"):
        log(f"kms: {n_out} output attivi, uso "
            f"{target['name']} (CRTC {target['crtc_id']}); per fissarlo: "
            f"--connector {target['name']}")
    log(f"kms loop avviato su {target['name']} (CRTC {target['crtc_id']})")
    mqtt_pub("fedora/light/start", "1", qos=1)
    mqtt_close_topic("fedora/light/start")
    reader = kms_capture.KMSReader(
        target["crtc_id"], fps=CAPTURE_FPS, log=log)
    reader.start()
    s["kms_reader"] = reader
    s["kms_crtc_id"] = target["crtc_id"]
    if "--no-follow" not in sys.argv[2:]:
        threading.Thread(target=kms_follow, daemon=True).start()
    GLib.timeout_add(int(FRAME_POLL * 1000), analyze)
    analyze()


# ---------- fine ----------

def shutdown(*_):
    if s.get("shutting_down"):
        return
    s["shutting_down"] = True
    log("terminazione: fine sessione ambilight")
    s["running"] = False
    mqtt_pub("fedora/light/end", "1", qos=1)
    reader = s.get("kms_reader")
    if reader is not None:
        try:
            reader.stop()
        except Exception:
            pass
        s["kms_reader"] = None
    if s["pipeline"] is not None:
        Gst, _ = gst()
        s["pipeline"].set_state(Gst.State.NULL)
    if s["session"]:
        try:
            session_bus().call("org.freedesktop.portal.Desktop", s["session"],
                     "org.freedesktop.portal.Session", "Close",
                     GLib.Variant.new_tuple(), None,
                     Gio.DBusCallFlags.NONE, 3000, None, None)
        except GLib.Error:
            pass
    mqtt_close()
    loop.quit()


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] != "daemon":
        print("uso: screenshot_portal.py daemon [--immersive] [--verbose] "
              "[--backend portal|kms] [--connector NOME] [--crtc ID] "
              "[--no-follow]", file=sys.stderr)
        sys.exit(1)
    s["immersive"] = "--immersive" in sys.argv[2:]
    s["verbose"] = "--verbose" in sys.argv[2:]
    backend = _opt("--backend", "portal")
    if backend not in ("portal", "kms"):
        print(f"backend sconosciuto: {backend} (portal|kms)", file=sys.stderr)
        sys.exit(1)
    s["kms_connector"] = _opt("--connector")
    s["kms_crtc"] = _opt("--crtc")
    s["kms_reader"] = None
    s["kms_crtc_id"] = None
    os.makedirs(STATE_DIR, exist_ok=True)
    PID_FILE = "/tmp/ambilight_daemon.pid"
    if os.path.isfile(PID_FILE):
        try:
            old = int(open(PID_FILE).read().strip())
            if old != os.getpid() and os.path.exists(f"/proc/{old}"):
                log(f"un altro daemon ambilight e' gia' attivo (pid {old}): esco")
                sys.exit(0)
        except (ValueError, OSError):
            pass
    try:
        with open(PID_FILE, "w") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass
    rotate_log()
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    if backend == "kms":
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        GLib.timeout_add(100, loop_ready_kms)
    else:
        setup_session()
    loop.run()
