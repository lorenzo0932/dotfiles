"""Configurazione MQTT condivisa per ambilight.

Un solo punto per host/porta/TLS e per le credenziali least-privilege:

- ``ambilight-pub``: solo scrittura sui topic ambilight (publisher).
- ``ambilight-kbd``: solo lettura sui topic ambilight (tastiera).

Le credenziali non passano mai da argv o environment: in produzione systemd
le espone come file tramite ``LoadCredential=ambilight-mqtt:...`` e il codice
legge ``$CREDENTIALS_DIRECTORY/ambilight-mqtt``. Per esecuzioni manuali e test
c'è il fallback ``~/.config/ambilight-mqtt-secrets`` (o ``MQTT_SECRETS_FILE``).

TLS è obbligatorio per default (8883, CA di sistema, verifica hostname).
"""
import os
import ssl

try:
    import paho.mqtt.client as mqtt
except ImportError:  # il servizio logga l'errore e riprova senza crash
    mqtt = None

Client = mqtt.Client if mqtt is not None else None

DEFAULT_HOST = "mqtt.lorenzo0932.duckdns.org"
DEFAULT_PORT = 8883
CREDENTIAL_NAME = "ambilight-mqtt"
ROLE_PREFIX = {"pub": "MQTT_PUB_", "kbd": "MQTT_KBD_"}


class MissingCredentials(RuntimeError):
    """Il file credenziali esiste ma manca la coppia user/password."""


class MqttUnavailable(RuntimeError):
    """paho-mqtt non è installato nell'interprete corrente."""


def settings():
    """Host, porta e TLS da environment non segreto (default: TLS 8883)."""
    host = (os.environ.get("MQTT_HOST") or DEFAULT_HOST).strip() or DEFAULT_HOST
    try:
        port = int((os.environ.get("MQTT_PORT") or str(DEFAULT_PORT)).strip())
    except ValueError:
        port = DEFAULT_PORT
    raw_tls = (os.environ.get("MQTT_TLS") or "1").strip().lower()
    tls = raw_tls not in ("0", "false", "no", "off")
    return host, port, tls


def credentials_path():
    """Percorso del file credenziali (systemd credential, poi fallback utente)."""
    override = os.environ.get("MQTT_SECRETS_FILE")
    if override:
        return os.path.expanduser(override)
    cred_dir = os.environ.get("CREDENTIALS_DIRECTORY")
    if cred_dir:
        return os.path.join(cred_dir, CREDENTIAL_NAME)
    return os.path.expanduser("~/.config/ambilight-mqtt-secrets")


def read_credentials():
    values = {}
    try:
        with open(credentials_path()) as fh:
            for row in fh:
                row = row.strip()
                if not row or row.startswith("#") or "=" not in row:
                    continue
                key, _, value = row.partition("=")
                values[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    return values


def load_credentials(role):
    """Restituisce (user, password) per ``pub`` o ``kbd``."""
    prefix = ROLE_PREFIX.get(role)
    if prefix is None:
        raise ValueError(f"ruolo MQTT sconosciuto: {role}")
    values = read_credentials()
    return values.get(prefix + "USER", ""), values.get(prefix + "PASS", "")


def new_client(role, client_id):
    """Crea un client paho configurato (credenziali + TLS + reconnect).

    Ritorna ``(client, host, port)``. Non connette: il chiamante usa
    ``connect_async`` + ``loop_start`` per non bloccare il proprio loop.
    """
    if mqtt is None or Client is None:
        raise MqttUnavailable("paho-mqtt non installato")
    user, password = load_credentials(role)
    if not user or not password:
        raise MissingCredentials(
            f"credenziali MQTT {role} mancanti in {credentials_path()}")
    client = Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id,
                    protocol=mqtt.MQTTv311)
    client.username_pw_set(user, password)
    host, port, tls = settings()
    if tls:
        # CA di sistema + hostname verification (nessun --insecure).
        client.tls_set(cert_reqs=ssl.CERT_REQUIRED)
        client.tls_insecure_set(False)
    client.reconnect_delay_set(1, 30)
    return client, host, port
