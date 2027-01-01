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
| `--trash-days DAYS` | Cleans up the trash: what has been in it for more than this many days is deleted for good. Without it, keepbest never empties the trash |
| `--recycle-bin` | Moves files to the NAS's own recycle bin instead of a trash folder ([how](#the-nass-recycle-bin)) |

`--listen` can't be combined with `--auto`, `--groups`, the D-Bus options or the app menu options.

## media-optimizer

media-optimizer runs as a server too when you start it from keepbest, on a port of its own.

1. Put it in the same container ([how](#in-a-container)).
2. Let your proxy lead a second address to its port, and give that address with `--optimizer-host`. Without this option, keepbest doesn't offer media-optimizer.
3. Give it a login of its own: `MEDIA_OPTIMIZER_PROXY_KEY_FILE` or `MEDIA_OPTIMIZER_PASSWORD_FILE`.

## What's different on the page

- Every device sees the same run. Closing the tab stops nothing, and another device can answer the open question.
- The page is in the language of the first browser that opens it after a start, and then the same on every device. `language` in the [config file](CONFIGURATION.md#the-language) sets one for good.
- There is no **Quit**: keepbest keeps running, and **Back to settings** after a run leads to the next one.
- **Stop run**, at the top while a run is going, ends it at the next safe point and leads back to the settings. Groups already found are saved, as with *Quit* on your own computer.
- There is no **Show in folder**, no setting **Viewer** and no update check: apps would open on the server. Use **Show pictures** to compare.
- **Notification** is chosen on each device and needs HTTPS. Browsers on phones may not offer it.

**Trash**: a NAS's own recycle bin doesn't show what a container moved to the trash. **Trash** on the page lists what keepbest and media-optimizer removed inside `--root`.

- **Restore** puts a file back where it was, but never over a file that is there again.
- **Delete for good** can't be undone.
- Both work on the start screen, the end screen and the folder question, not during a run.

**Automatic clean-up** is off unless you start keepbest with `--trash-days`, for example `--trash-days 30`. The Trash view and the lines keepbest prints at its start say whether it is on.

- It runs when keepbest starts and then once a day, also during a run.
- It deletes what **Trash** lists, whichever of the two programs moved it there. A file without a readable date stays.
- A media-optimizer started from keepbest gets the same number of days. That needs a media-optimizer that knows `--trash-days`.

## The NAS's recycle bin

A UGREEN NAS has a folder `#recycle` at the top of a share. With `--recycle-bin`, keepbest moves files there as the NAS does: under their path in the share, with the time of the deletion.

- keepbest looks for `#recycle` in the folders above each file. If a container has only single folders of a share, mount `#recycle` beside them, as it lies in the share:

  ```yaml
  - /volume1/share/Photos:/share/Photos
  - /volume1/share/#recycle:/share/#recycle
  ```

- keepbest says at its start which recycle bins it found. Files without one above them go to the trash folder as usual.
- **Trash** lists the files keepbest moved there, and **Restore** works for them too. It doesn't list what was deleted in other ways.
- The NAS empties its recycle bin itself. `--trash-days` doesn't touch it.
- A media-optimizer started from keepbest uses the recycle bin too. That needs a media-optimizer that knows `--recycle-bin`.

## In a container

The repository has a `Dockerfile`. Build the image with podman or docker (`docker build` takes the same options):

```bash
git clone https://github.com/sobakah/keepbest.git
cd keepbest
podman build -t keepbest .
```

To start media-optimizer from keepbest, both have to be in one image. Build media-optimizer's first and keepbest's on top of it:

```bash
git clone https://github.com/sobakah/media-optimizer.git ../media-optimizer
podman build -t media-optimizer ../media-optimizer
podman build -t keepbest --build-arg BASE=localhost/media-optimizer .     # docker: BASE=media-optimizer
```

It also needs the options and the login under [media-optimizer](#media-optimizer), and port 8082.

Then start it, here with a `compose.yaml` and keepbest's own password:

```yaml
services:
  keepbest:
    image: keepbest
    user: "1000:1000"                 # who the pictures belong to
    command: ["--listen", "0.0.0.0:8081", "--root", "/photos", "--allow-host", "nas.local:8081"]
    environment:
      KEEPBEST_PASSWORD_FILE: /run/secrets/password
    secrets: [password]
    volumes:
      - /path/to/photos:/photos
      - config:/config                # settings, progress and the file journal
    ports: ["8081:8081"]
    init: true
    stop_grace_period: 5m
    restart: unless-stopped

volumes:
  config:

secrets:
  password:
    file: ./password                  # readable for the user above
```

- With podman as a normal user, add `userns_mode: keep-id` to the service, so that it is you in the container too.
- Let it restart by itself (`restart: unless-stopped`). If keepbest stops on an error, the page shows it and offers **Start again**, which ends keepbest so that the container starts a new one.
- `podman stop` and `docker stop` save the progress. In an image of your own, set `STOPSIGNAL SIGINT`.
- Update keepbest with a new image: `git pull`, then build it again.
- Keep `/config` on a volume, as above. In an image of your own these are `~/.config/keepbest` and `~/.local/state/keepbest`.
- keepbest reads the config file only at its start: restart the container after changing it.
- Don't run keepbest on the same folder on the server and on your computer at the same time. They don't see each other.
