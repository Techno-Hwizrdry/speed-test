#!/usr/bin/env bash
# Sets up (or updates) the speed test app on a Raspberry Pi.
#
# Run it from the repo folder as your normal user (not root); it uses sudo when needed:
#   ./install.sh                         # detects your LAN subnet and asks you to confirm
#   ./install.sh --subnet 192.168.1.0/24 # set the subnet yourself
#   ./install.sh --yes                   # no questions; accept detected values
#
# It is safe to run again: re-running rebuilds the image, restarts the app and
# rewrites the config files, which is also how you apply an update after `git pull`.
set -euo pipefail

TZ_NAME="America/New_York"
SUBNET=""
ASSUME_YES=0
RUN_TEST=1
HTTP_PORT=8080   # gunicorn on 127.0.0.1 only; Apache listens on 80

usage() {
  cat <<EOF
Usage: ./install.sh [options]
  --subnet CIDR   LAN subnet allowed to open the app (default: detected, e.g. 192.168.1.0/24)
  --tz ZONE       Timezone for the Pi and the app (default: $TZ_NAME)
  --yes, -y       Don't ask questions; use detected values
  --skip-test     Don't run a speed test at the end
  -h, --help      Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --subnet) SUBNET="${2:?--subnet needs a value}"; shift 2 ;;
    --tz) TZ_NAME="${2:?--tz needs a value}"; shift 2 ;;
    --yes|-y) ASSUME_YES=1; shift ;;
    --skip-test) RUN_TEST=0; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
done

step() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
info() { printf '    %s\n' "$*"; }
warn() { printf '\033[1;33mWarning:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

ask() {  # ask "Question" default -> echoes answer
  local reply
  if [[ $ASSUME_YES -eq 1 || ! -t 0 ]]; then echo "$2"; return; fi
  read -r -p "$1 [$2]: " reply
  echo "${reply:-$2}"
}

# ---------------------------------------------------------------- checks
[[ $EUID -ne 0 ]] || die "Run this as your normal user, not root or sudo. The container is rootless and belongs to your user."
command -v sudo >/dev/null || die "sudo is required."

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[[ -f "$REPO_DIR/Containerfile" && -f "$REPO_DIR/deploy/speedtest.container" ]] \
  || die "Run this from the speed-test repo folder (Containerfile not found next to the script)."

ARCH="$(uname -m)"
[[ "$ARCH" == "aarch64" ]] || warn "Expected a 64-bit Pi (aarch64) but this is $ARCH. Continuing anyway."

USER_ID="$(id -u)"
QUADLET_DIR="$HOME/.config/containers/systemd"
BACKUP_DIR="$HOME/speedtest-backups"
APACHE_SITE="/etc/apache2/sites-available/speedtest.conf"

info "Repo:     $REPO_DIR"
info "User:     $USER (uid $USER_ID)"
info "Timezone: $TZ_NAME"

# ---------------------------------------------------------------- packages
step "Installing packages (podman, apache2, curl)"
missing=()
for pkg in podman apache2 curl; do
  dpkg -s "$pkg" >/dev/null 2>&1 || missing+=("$pkg")
done
if [[ ${#missing[@]} -gt 0 ]]; then
  sudo apt-get update
  sudo apt-get install -y "${missing[@]}"
else
  info "Already installed."
fi
command -v crontab >/dev/null || sudo apt-get install -y cron

# ---------------------------------------------------------------- timezone
step "Setting the Pi's timezone to $TZ_NAME"
[[ -e "/usr/share/zoneinfo/$TZ_NAME" ]] || die "Unknown timezone: $TZ_NAME"
if [[ "$(timedatectl show -p Timezone --value 2>/dev/null)" != "$TZ_NAME" ]]; then
  sudo timedatectl set-timezone "$TZ_NAME"
  # cron reads the timezone at startup
  sudo systemctl restart cron 2>/dev/null || true
fi
info "$(timedatectl show -p Timezone --value)"

# ---------------------------------------------------------------- LAN subnet
step "Working out your LAN subnet"
if [[ -z "$SUBNET" ]]; then
  iface="$(ip -4 route show default 2>/dev/null | awk '{for (i=1;i<NF;i++) if ($i=="dev") {print $(i+1); exit}}')"
  detected=""
  if [[ -n "$iface" ]]; then
    detected="$(ip -4 route show dev "$iface" proto kernel scope link 2>/dev/null | awk '{print $1; exit}')"
  fi
  [[ -n "$detected" ]] || detected="192.168.1.0/24"
  info "Detected ${detected} on interface ${iface:-unknown}."
  SUBNET="$(ask "LAN subnet allowed to open the app" "$detected")"
fi
[[ "$SUBNET" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}/[0-9]{1,2}$ ]] || die "That doesn't look like a subnet in CIDR form (e.g. 192.168.1.0/24): $SUBNET"
info "Allowing $SUBNET plus local IPv6 (fe80::/10, fd00::/8)"

# ---------------------------------------------------------------- start at boot
step "Letting your user services start at boot (linger)"
if [[ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != "yes" ]]; then
  sudo loginctl enable-linger "$USER"
fi
info "Linger enabled."
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$USER_ID}"

# ---------------------------------------------------------------- image
step "Building the container image (takes a few minutes the first time)"
podman build -t localhost/speedtest:latest -f "$REPO_DIR/Containerfile" "$REPO_DIR"

# ---------------------------------------------------------------- service
step "Installing the systemd service"
mkdir -p "$BACKUP_DIR"

podman_version="$(podman version --format '{{.Client.Version}}' 2>/dev/null || podman --version | awk '{print $3}')"
version_ge() { [[ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | head -n1)" == "$2" ]]; }

if version_ge "$podman_version" "4.4"; then
  info "Podman $podman_version: using Quadlet."
  SERVICE="speedtest.service"
  mkdir -p "$QUADLET_DIR"
  sed -e "s|^Environment=TZ=.*|Environment=TZ=$TZ_NAME|" \
      -e "s|^PublishPort=.*|PublishPort=127.0.0.1:$HTTP_PORT:8000|" \
      "$REPO_DIR/deploy/speedtest.container" > "$QUADLET_DIR/speedtest.container.new"
  if [[ -f "$QUADLET_DIR/speedtest.container" ]] && ! cmp -s "$QUADLET_DIR/speedtest.container" "$QUADLET_DIR/speedtest.container.new"; then
    cp "$QUADLET_DIR/speedtest.container" "$QUADLET_DIR/speedtest.container.bak"
    info "Your previous unit was saved as speedtest.container.bak."
  fi
  mv "$QUADLET_DIR/speedtest.container.new" "$QUADLET_DIR/speedtest.container"
  systemctl --user daemon-reload
  # Quadlet units are generated, so they can't be "enabled"; [Install] handles boot.
  systemctl --user restart "$SERVICE"
else
  warn "Podman $podman_version is older than 4.4 (no Quadlet). Using a generated systemd unit instead."
  SERVICE="container-speedtest.service"
  unit_dir="$HOME/.config/systemd/user"
  mkdir -p "$unit_dir"
  systemctl --user stop "$SERVICE" 2>/dev/null || true
  podman rm -f speedtest >/dev/null 2>&1 || true
  podman create --name speedtest -p "127.0.0.1:$HTTP_PORT:8000" \
    -v speedtest-data:/data -v "$BACKUP_DIR:/backups" \
    -e "TZ=$TZ_NAME" -e RETENTION_DAYS=730 -e BACKUP_KEEP=14 \
    localhost/speedtest:latest >/dev/null
  (cd "$unit_dir" && podman generate systemd --new --name speedtest --files >/dev/null)
  podman rm -f speedtest >/dev/null
  systemctl --user daemon-reload
  systemctl --user enable "$SERVICE" >/dev/null
  systemctl --user restart "$SERVICE"
fi

info "Waiting for the app to answer on 127.0.0.1:$HTTP_PORT ..."
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:$HTTP_PORT/healthz" >/dev/null 2>&1; then
    info "App is up."
    break
  fi
  sleep 2
done
curl -fsS "http://127.0.0.1:$HTTP_PORT/healthz" >/dev/null 2>&1 \
  || die "The app didn't start. See: journalctl --user -u $SERVICE -n 50"

# ---------------------------------------------------------------- cron
step "Scheduling the hourly test and nightly backup (your crontab)"
BEGIN_MARK="# >>> speedtest-app (managed by install.sh) >>>"
END_MARK="# <<< speedtest-app <<<"
log="$HOME/speedtest-cron.log"
env_prefix="XDG_RUNTIME_DIR=/run/user/$USER_ID PATH=/usr/local/bin:/usr/bin:/bin"
cron_block="$BEGIN_MARK
7 * * * * $env_prefix podman exec speedtest python -m speedtest_app.cli run >> $log 2>&1
30 3 * * * $env_prefix podman exec speedtest python -m speedtest_app.cli backup >> $log 2>&1
$END_MARK"
existing="$(crontab -l 2>/dev/null || true)"
# Drop any earlier copy of our block, then append the current one.
cleaned="$(printf '%s\n' "$existing" | awk -v b="$BEGIN_MARK" -v e="$END_MARK" '
  $0 == b {skip=1; next}  $0 == e {skip=0; next}  !skip')"
printf '%s\n%s\n' "$cleaned" "$cron_block" | sed '/./,$!d' | crontab -
info "Test hourly at :07, backup daily at 3:30 AM. Log: $log"

# ---------------------------------------------------------------- apache
step "Configuring Apache (LAN only)"
sed -e "s|Require ip 192\.168\.1\.0/24|Require ip $SUBNET|" \
    -e "s|http://127\.0\.0\.1:8080/|http://127.0.0.1:$HTTP_PORT/|g" \
    "$REPO_DIR/deploy/apache-speedtest.conf" | sudo tee "$APACHE_SITE" >/dev/null
sudo a2enmod -q proxy proxy_http >/dev/null
if [[ -e /etc/apache2/sites-enabled/000-default.conf ]]; then
  answer="$(ask "Disable Apache's default site so the app is served at http://<pi>/ ? (y/n)" "y")"
  if [[ "$answer" =~ ^[Yy] ]]; then
    sudo a2dissite -q 000-default >/dev/null
  else
    warn "Apache's default site is still on and may answer instead of the app. See README."
  fi
fi
sudo a2ensite -q speedtest >/dev/null
sudo apachectl configtest
sudo systemctl enable --now apache2 >/dev/null 2>&1
sudo systemctl reload apache2

# ---------------------------------------------------------------- first test
if [[ $RUN_TEST -eq 1 ]]; then
  step "Running a first speed test (about 30 seconds; also accepts Ookla's license)"
  podman exec speedtest python -m speedtest_app.cli run \
    || warn "The first test failed. It will try again at the next hourly run."
fi

# ---------------------------------------------------------------- done
ip_addr="$(hostname -I 2>/dev/null | awk '{print $1}')"
step "Done"
info "Open http://${ip_addr:-<pi-address>}/ from a device on $SUBNET"
info "Service status:  systemctl --user status $SERVICE"
info "Cron log:        $log"
info "Backups:         $BACKUP_DIR (copy them off the SD card; see README)"
info "To update later: git pull && ./install.sh"
