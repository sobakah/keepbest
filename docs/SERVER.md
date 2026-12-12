# Server mode

With `--listen`, keepbest answers the other devices at home instead of only your own computer, for example from a container on the NAS that holds your pictures.

```bash
KEEPBEST_PROXY_KEY_FILE=/run/secrets/proxy_key \
  keepbest --listen 0.0.0.0:8081 --root /photos --allow-host nas.local:8444
```

**Don't forward the port from your router.** Server mode is made for your home network.

## The login

keepbest starts only with exactly one of these two:

- **A reverse proxy logs in** (Caddy with `basic_auth`, say). The proxy adds a secret key to every request, in the header `X-Proxy-Key`. Set `KEEPBEST_PROXY_KEY_FILE` to a file that holds the key. Requests without it are refused, so nobody gets in around the proxy.
- **keepbest asks for a password.** Set `KEEPBEST_PASSWORD_FILE` to a file that holds it. After five wrong tries in a minute, an address has to wait.

A line break at the end of the file doesn't count.

## Options

| Option | Meaning |
|---|---|
| `--listen ADDRESS:PORT` | Where keepbest answers |
| `--root FOLDER` | The only folder the page may open. Paths and links that lead out of it are refused |
| `--allow-host NAME[:PORT]` | A name your browsers use for the server. Other names are refused, except `localhost`. Can be given more than once |
| `--behind-https` | With the password: a proxy in front speaks HTTPS |
| `--optimizer-host NAME:PORT` | The address your browsers use for media-optimizer's page |
| `--optimizer-listen ADDRESS:PORT` | Where media-optimizer answers (default `0.0.0.0:8082`) |

`--listen` can't be combined with `--auto`, `--groups`, the D-Bus options or the app menu options.

## media-optimizer

media-optimizer runs as a server too when you start it from keepbest, on a port of its own.

1. Install it in the same container.
2. Let your proxy lead a second address to its port, and give that address with `--optimizer-host`. Without this option, keepbest doesn't offer media-optimizer.
3. Give it a login of its own: `MEDIA_OPTIMIZER_PROXY_KEY_FILE` or `MEDIA_OPTIMIZER_PASSWORD_FILE`.

## What's different on the page

- Every device sees the same run. Closing the tab stops nothing, and another device can answer the open question.
- When a run is over, **Start again** or **Quit** ends keepbest. The container starts a new one, and the page loads it by itself.
- There is no **Show in folder** and no update check. The viewer apps can't open on your device either: use **Show pictures**.

**Trash**: a NAS's own recycle bin doesn't show what a container moved to the trash. **Trash** on the page lists what keepbest and media-optimizer removed inside `--root`.

- **Restore** puts a file back where it was, but never over a file that is there again.
- **Delete for good** can't be undone.
- Both work on the start screen, the end screen and the folder question, not during a run.

## In a container

- Let it restart by itself (`restart: unless-stopped` in compose), or **Start again** has nothing to start.
- Stop it with SIGINT (`STOPSIGNAL SIGINT`). Progress is saved.
- Update keepbest with a new image.
- Keep the config folder (`~/.config/keepbest`) and the state folder (`~/.local/state/keepbest`) on a volume.
- Don't run keepbest on the same folder on the server and on your computer at the same time. They don't see each other.
