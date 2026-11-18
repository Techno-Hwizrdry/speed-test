# Home Speed Test

A small web app that runs an internet speed test every hour on a Raspberry Pi and
graphs download and upload speeds by day, week, month and year. It is meant for the
home network only.

- **Backend:** Flask + SQLite, served by gunicorn
- **Frontend:** htmx + Chart.js, no build step (both are bundled in `speedtest_app/static/vendor`, so the page works without a CDN)
- **Speed test:** the official [Ookla Speedtest CLI](https://www.speedtest.net/apps/cli). It is a standalone binary, not a Python library, so the app runs it with `subprocess` and reads its JSON output.
- **Scheduling:** cron on the Pi runs a test hourly and a DB backup daily
- **Deploy:** rootless Podman container, started at boot by a Quadlet systemd unit, behind Apache restricted to the LAN

## What it records and shows

Each run stores the time (UTC), download and upload in Mbps, ping, jitter, packet loss,
the server and a link to the result on speedtest.net. Failed runs are stored too, with
the error, and show as gaps in the graph and red rows in the "Recent runs" table.

| View  | What one point is |
|-------|-------------------|
| Day   | one hourly run |
| Week  | daily average over the last 7 days, with a shaded min to max band |
| Month | highest result of each day over the last 30 days, with a shaded min to max band |
| Year  | monthly average over the last 12 months, with a shaded min to max band |

The table under the chart follows the view. Day lists every run, newest first.
Week has one row per day for the last 7 days, Month one row per day for the last 30
days, and Year one row per month for the last 12 months, leaving out any day or month
with no runs. Each of those
rows shows that day's or month's highest download and upload and its lowest ping.

Every view has a **Compare with a year earlier** toggle that overlays the same period
from the year before as dashed lines. Data older than two years (730 days) is deleted
after each run, so there is always a full previous year to compare against.
Times are shown in `America/New_York`.

## Project layout

```
speedtest_app/        Flask app
  runner.py           runs the Ookla CLI, parses JSON, stores result, purges old data
  stats.py            time windows and hourly/daily/monthly rollups
  backup.py           SQLite online backup with rotation
  cli.py              `run`, `backup`, `seed-demo` commands (used by cron)
  templates/, static/ htmx + Chart.js UI
deploy/
  speedtest.container Quadlet unit (rootless Podman)
  apache-speedtest.conf
  crontab.txt
Containerfile
install.sh            one-step setup/update script for the Pi
uninstall.sh          removes the app (keeps data unless --purge-data)
tests/                pytest tests
dev/fake_speedtest.py stand-in for the Ookla CLI when developing
```

## Set up on the Raspberry Pi (64-bit Raspberry Pi OS)

### Quick setup with the install script

SSH into the Pi as your normal user (not root) and run:

```bash
sudo apt update && sudo apt install -y git
git clone https://github.com/Techno-Hwizrdry/speed-test ~/speedtest-app
cd ~/speedtest-app
./install.sh
```

The script does every step in the manual setup below. It asks for `sudo` when it needs it, and it asks you two questions:

1. **Your LAN subnet.** It detects it (for example `192.168.1.0/24`); press Enter to accept it.
2. **Whether to turn off Apache's default site,** so the app is what you see at `http://<pi-address>/`. Press Enter for yes.

At the end it runs a first speed test and prints the address to open. The first image build takes a few minutes.

Options:

| Option | What it does |
|--------|--------------|
| `--subnet 192.168.1.0/24` | Use this subnet instead of the detected one |
| `--tz America/New_York` | Timezone for the Pi and the app (this is the default) |
| `--yes` | Don't ask anything; accept the detected values |
| `--skip-test` | Don't run a speed test at the end |

It is safe to run again. Each run rebuilds the image, restarts the app and rewrites the
Quadlet unit, cron lines and Apache site. If you've edited the installed Quadlet unit, the
previous copy is kept as `speedtest.container.bak`. The script's cron lines sit between
`# >>> speedtest-app` markers in your crontab and are replaced on each run, so your other
cron jobs are left alone. On Podman older than 4.4 it uses the fallback described in
[No Quadlet on older Podman](#no-quadlet-on-older-podman) automatically.

### Manual setup (what the script does)

Run everything as your normal user (for example `pi`) unless it says `sudo`.

#### 1. Timezone and packages

```bash
sudo timedatectl set-timezone America/New_York
timedatectl            # check "Time zone: America/New_York"

sudo apt update
sudo apt install -y podman apache2 git
podman --version
```

Quadlet needs **Podman 4.4 or newer**. Raspberry Pi OS based on Debian 13 (Trixie) ships
Podman 5.x, which is fine. If you are on the older Bookworm release (Podman 4.3), see
[No Quadlet on older Podman](#no-quadlet-on-older-podman) below.

Let your user's services run at boot without you being logged in:

```bash
sudo loginctl enable-linger "$USER"
```

#### 2. Get the code and build the image

```bash
git clone https://github.com/Techno-Hwizrdry/speed-test ~/speedtest-app
cd ~/speedtest-app
podman build -t localhost/speedtest:latest -f Containerfile .
```

The build downloads the arm64 (`aarch64`) Ookla CLI from install.speedtest.net.

#### 3. Install the Quadlet unit and start it

```bash
mkdir -p ~/speedtest-backups ~/.config/containers/systemd
cp deploy/speedtest.container ~/.config/containers/systemd/
systemctl --user daemon-reload
systemctl --user start speedtest
systemctl --user status speedtest
curl http://127.0.0.1:8080/healthz          # prints "ok"
```

The unit has `WantedBy=default.target`, so with lingering enabled it starts on boot.
The database lives in the Podman volume `speedtest-data` (`podman volume inspect speedtest-data`).

Run one test by hand to accept the Ookla license and check that it works:

```bash
podman exec speedtest python -m speedtest_app.cli run
```

#### 4. Schedule the hourly test and daily backup with cron

```bash
id -u                     # usually 1000; put it in XDG_RUNTIME_DIR below if not
crontab -e                # paste the lines from deploy/crontab.txt
```

Output goes to `~/speedtest-cron.log`. Use your own crontab, not root's: rootless
containers belong to your user.

#### 5. Apache reverse proxy, LAN only

Find your LAN subnet (for example `192.168.1.0/24`):

```bash
ip -4 addr show | grep inet
```

Edit the IPv4 `Require ip` line in `deploy/apache-speedtest.conf` to match, then:

```bash
sudo cp deploy/apache-speedtest.conf /etc/apache2/sites-available/speedtest.conf
sudo a2enmod proxy proxy_http
sudo a2dissite 000-default
sudo a2ensite speedtest
sudo apachectl configtest && sudo systemctl reload apache2
```

Open `http://<pi-ip-address>/` from a computer on your network. Requests from outside
the subnet get `403 Forbidden`. The container uses host networking (rootless Podman's
default network capped speed tests at about 100 Mbps on a Pi), and gunicorn only listens on `127.0.0.1:8080`, so
nothing can reach gunicorn without going through Apache. Don't forward port 80 on your router.

## Backups

SD cards fail, so the database is backed up every night by cron with SQLite's online
backup API (safe while the app is writing). Copies go to `~/speedtest-backups` as
`speedtest-YYYYMMDD-HHMMSS.db`; the newest 14 are kept (`BACKUP_KEEP`).

A backup on the same SD card won't survive the card dying, so get the copies off it.
Either:

- **Mount a USB stick or NAS share at `~/speedtest-backups`** (add it to `/etc/fstab`), or
  change the `Volume=%h/speedtest-backups:/backups` line in the Quadlet unit to its mount point; or
- **Copy them elsewhere** with another cron line, for example
  `45 3 * * * rsync -a ~/speedtest-backups/ nas:/backups/speedtest/`

Two years of hourly data is about 17,500 rows, only a few MB, so each backup is small.

**Restore** from a backup:

```bash
systemctl --user stop speedtest
VOL=$(podman volume inspect speedtest-data --format '{{.Mountpoint}}')
podman unshare rm -f "$VOL/speedtest.db-wal" "$VOL/speedtest.db-shm"
podman unshare cp ~/speedtest-backups/speedtest-YYYYMMDD-HHMMSS.db "$VOL/speedtest.db"
systemctl --user start speedtest
```

## Settings

Set these as `Environment=` lines in the Quadlet unit, then `systemctl --user daemon-reload && systemctl --user restart speedtest`.

| Variable | Default | Meaning |
|----------|---------|---------|
| `TZ` | `America/New_York` | Timezone for graphs and day boundaries |
| `RETENTION_DAYS` | `730` | Delete results older than this |
| `BACKUP_KEEP` | `14` | Number of backup files to keep |
| `SPEEDTEST_SERVER_ID` | (auto) | Always test against one Ookla server; list them with `podman exec speedtest speedtest -L` |
| `SPEEDTEST_TIMEOUT` | `120` | Seconds before a run counts as failed |

Pinning a server makes results more comparable over time, since the auto-picked server can change.

## Updating

```bash
cd ~/speedtest-app && git pull && ./install.sh
```

The database is in the volume, so it survives rebuilds. If you set things up by hand
instead, run `podman build -t localhost/speedtest:latest -f Containerfile .` and then
`systemctl --user restart speedtest`.

## Uninstalling

```bash
cd ~/speedtest-app && ./uninstall.sh
```

This takes a final backup, then removes the service, container, image, cron lines and
Apache site, and turns Apache's default site back on. Your data is kept: the
`speedtest-data` volume and `~/speedtest-backups`. To move the app to another Pi, copy
the newest backup over, run `install.sh` there, and follow the Restore steps above.

| Option | What it does |
|--------|--------------|
| `--purge-data` | Also delete the database volume, `~/speedtest-backups` and the cron log (asks first) |
| `--disable-proxy-mods` | Also disable Apache's `proxy` and `proxy_http` modules |
| `--yes` | Don't ask for confirmation |

Podman, Apache and user linger stay installed, since other things may use them.

## Troubleshooting

- **`systemctl --user` can't find the unit:** run `/usr/libexec/podman/quadlet -dryrun -user` to see Quadlet's errors.
- **Cron runs but nothing happens:** check `~/speedtest-cron.log`. "cannot find runtime dir" means `XDG_RUNTIME_DIR` in the crontab is wrong.
- **Every run fails:** run `podman exec -it speedtest speedtest` to see the CLI's own error.
- **403 in the browser from inside your home:** your device's IP isn't in the `Require ip` subnet. Local IPv6 (`fe80::/10`, `fd00::/8`) is allowed too, but if your router hands out public IPv6 addresses, a `.local` name can still resolve to one; use the Pi's IPv4 address, or add your IPv6 prefix to the Apache site.

### No Quadlet on older Podman

On Podman 4.3, create the container once and let Podman write a systemd unit:

```bash
podman run -d --name speedtest --network host \
  -v speedtest-data:/data -v ~/speedtest-backups:/backups \
  -e TZ=America/New_York localhost/speedtest:latest
mkdir -p ~/.config/systemd/user
podman generate systemd --new --name speedtest --files
mv container-speedtest.service ~/.config/systemd/user/
podman rm -f speedtest
systemctl --user daemon-reload
systemctl --user enable --now container-speedtest.service
```

## Developing on a laptop

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt pytest
export SPEEDTEST_DB=./dev.db BACKUP_DIR=./dev-backups TZ=America/New_York
export SPEEDTEST_BIN=$PWD/dev/fake_speedtest.py    # or the real `speedtest` if installed
python -m speedtest_app.cli seed-demo               # two years of fake data
flask --app speedtest_app:create_app run --debug    # http://127.0.0.1:5000
pytest
```

Before committing, install the git hooks (gitleaks, ruff, mypy, Biome):

```bash
pip install pre-commit
pre-commit install
pre-commit run --all-files   # check everything once
```

The Biome hook needs Node, but you don't have to install it: pre-commit
downloads its own copy the first time the hook runs.

The same checks run on GitHub for every push and pull request to `dev` or
`main` (see `.github/workflows/ci.yml`): gitleaks scans the whole history for
secrets, ruff and mypy check the Python code, Biome lints and format-checks
`app.js` and `style.css`, and pytest runs the tests. Results show on each pull
request and under the repo's **Actions** tab. Ruff and mypy settings live in
`pyproject.toml`; Biome's live in `biome.json` (it skips `static/vendor/`).
