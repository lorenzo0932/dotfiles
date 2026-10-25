# Ambilight Mosquitto: TLS 8883, ACL e persistenza

Configurazione versionata del broker Mosquitto dell'add-on Home Assistant usata
dai client ambilight (`ambilight-pub` in scrittura, `ambilight-kbd` in lettura).

## File

- `accesscontrollist`: ACL effettive (utenti/topic). Non contiene password.
- `acl.conf`: include del file ACL nel broker (`acl_file ...`).
- `ambilight-watch.sh`: watcher idempotente che, dopo ogni avvio del container
  Mosquitto, reinserisce il blocco di opzioni del plugin `go-auth` in
  `/etc/mosquitto/mosquitto.conf` e riavvia il servizio.
- `ambilight-watch-start.sh`: avvia il watcher in una sessione `tmux` staccata.

## Perché serve il watcher

L'add-on Mosquitto rigenera `/etc/mosquitto/mosquitto.conf` a ogni avvio. Le
opzioni `auth_opt_*` non possono stare nell'include `/share/mosquitto/*.conf`
perché l'include viene letto prima di `auth_plugin` / `auth_opt_http_aclcheck_uri`
e il broker rifiuta l'avvio. Il watcher inserisce le opzioni **dopo** il plugin:

```
auth_opt_files_acl_path /share/mosquitto/accesscontrollist
auth_opt_files_register user,acl
auth_opt_http_register user
auth_opt_acl_cache_seconds 0
auth_opt_auth_cache_seconds 0
auth_opt_log_level error
```

Senza `auth_opt_http_register user` l'HTTP backend di HA concede ACL/superuser e
`acl_file` da solo non basta. `lorenzo` deve restare in `pw` (login Mosquitto)
per la compatibilità; gli utenti HA `homeassistant` e `addons` sono già locali.

## Installazione (server HA)

1. Copiare i quattro file in `/share/mosquitto/` (root, `accesscontrollist`
   mode `0600`; gli script `0755`).
2. Add-on **Mosquitto broker**:
   - `customize.active: true`, `customize.folder: mosquitto`.
   - `logins`: `ambilight-pub` e `ambilight-kbd` con hash PBKDF2 e
     `password_pre_hashed: true`; `lorenzo` legacy con l'hash della password HA
     (non inserire password in chiaro). `homeassistant` e `addons` sono gestiti
     dall'add-on.
3. Add-on **Advanced SSH & Web Terminal**: `init_commands` con
   `sh /share/mosquitto/ambilight-watch-start.sh`.
4. AdGuard Home: rewrite split-horizon
   `lorenzo0932.duckdns.org -> 192.168.1.39`; il DNS pubblico resta invariato.
5. TLS 8883: certificato valido per `lorenzo0932.duckdns.org` (CA di sistema,
   hostname verification lato client; niente `--insecure`).

## Verifica

```sh
tail -n 20 /share/mosquitto/ambilight-watch.log
docker exec app_core_mosquitto sh -c \
  'grep -nE "BEGIN ambilight|auth_opt_files_acl_path|auth_opt_files_register|auth_opt_http_register" /etc/mosquitto/mosquitto.conf'
```

Il client deve collegarsi a `lorenzo0932.duckdns.org:8883` con TLS. I segreti
stanno in `~/.config/ambilight-mqtt-secrets` (0600) e vengono esposti alle unit
con `LoadCredential=ambilight-mqtt:...`; non passano da argv o environment.

## Rollback

- Le unit ambilight possono tornare a `1883` + `EnvironmentFile=%h/.config/mqtt.env`.
- I backup di `AdGuardHome.yaml` e delle opzioni Mosquitto restano sul server.
- Il watcher è innocuo se il blocco non viene applicato; per disattivarlo
  togliere il comando da `init_commands` e terminare la sessione `tmux`
  `ambilight-watch`.
