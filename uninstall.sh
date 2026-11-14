#!/usr/bin/env bash
# Removes what install.sh set up. Your speed test data is kept unless you pass --purge-data.
#
#   ./uninstall.sh               # remove the app; keep the DB volume and ~/speedtest-backups
#   ./uninstall.sh --purge-data  # also delete the DB volume, backups and cron log (asks first)
#
# Run it as the same user that ran install.sh (not root); it uses sudo for Apache.
set -euo pipefail

PURGE=0
ASSUME_YES=0
REMOVE_PROXY_MODS=0

usage() {
  cat <<EOF
Usage: ./uninstall.sh [options]
  --purge-data         Also delete the database volume, ~/speedtest-backups and the cron log
  --disable-proxy-mods Also disable Apache's proxy and proxy_http modules
  --yes, -y            Don't ask for confirmation
  -h, --help           Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --purge-data) PURGE=1; shift ;;
    --disable-proxy-mods) REMOVE_PROXY_MODS=1; shift ;;
    --yes|-y) ASSUME_YES=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
done

step() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
info() { printf '    %s\n' "$*"; }
warn() { printf '\033[1;33mWarning:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

confirm() {  # confirm "Question" -> 0 if yes
  local reply
  if [[ $ASSUME_YES -eq 1 ]]; then return 0; fi
  [[ -t 0 ]] || die "Not running interactively; pass --yes to confirm."
  read -r -p "$1 [y/N]: " reply
  [[ "$reply" =~ ^[Yy] ]]
}

[[ $EUID -ne 0 ]] || die "Run this as the user that ran install.sh, not root or sudo."

USER_ID="$(id -u)"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$USER_ID}"
QUADLET_DIR="$HOME/.config/containers/systemd"
UNIT_DIR="$HOME/.config/systemd/user"
BACKUP_DIR="$HOME/speedtest-backups"
APACHE_SITE="/etc/apache2/sites-available/speedtest.conf"
BEGIN_MARK="# >>> speedtest-app (managed by install.sh) >>>"
END_MARK="# <<< speedtest-app <<<"

echo "This removes the speed test app, its cron lines and its Apache site."
if [[ $PURGE -eq 1 ]]; then
  echo "It will also DELETE all speed test history (volume speedtest-data and $BACKUP_DIR)."
else
  echo "Your data is kept: volume speedtest-data and $BACKUP_DIR."
fi
confirm "Continue?" || { echo "Nothing changed."; exit 0; }

have_podman=0
command -v podman >/dev/null && have_podman=1

# ---------------------------------------------------------------- final backup
if [[ $have_podman -eq 1 ]] && podman container exists speedtest 2>/dev/null \
   && [[ "$(podman inspect -f '{{.State.Running}}' speedtest 2>/dev/null)" == "true" ]]; then
  step "Taking a final backup to $BACKUP_DIR"
  if path="$(podman exec speedtest python -m speedtest_app.cli backup)"; then
    info "Saved $(basename "$path")"
  else
    warn "Backup failed."
    [[ $PURGE -eq 1 ]] || confirm "Continue without a fresh backup?" || exit 1
  fi
fi

# ---------------------------------------------------------------- service
step "Stopping and removing the systemd service"
for svc in speedtest.service container-speedtest.service; do
  systemctl --user disable --now "$svc" >/dev/null 2>&1 || systemctl --user stop "$svc" >/dev/null 2>&1 || true
done
rm -f "$QUADLET_DIR/speedtest.container" "$QUADLET_DIR/speedtest.container.bak" \
      "$QUADLET_DIR/speedtest.container.new" "$UNIT_DIR/container-speedtest.service"
systemctl --user daemon-reload 2>/dev/null || true
systemctl --user reset-failed speedtest.service container-speedtest.service >/dev/null 2>&1 || true
info "Done."

# ---------------------------------------------------------------- container + image
if [[ $have_podman -eq 1 ]]; then
  step "Removing the container and image"
  podman rm -f speedtest >/dev/null 2>&1 || true
  if podman rmi localhost/speedtest:latest >/dev/null 2>&1; then
    info "Image removed."
  else
    info "No image to remove."
  fi
  podman image prune -f >/dev/null 2>&1 || true
fi

# ---------------------------------------------------------------- cron
step "Removing the cron lines"
if existing="$(crontab -l 2>/dev/null)"; then
  cleaned="$(printf '%s\n' "$existing" | awk -v b="$BEGIN_MARK" -v e="$END_MARK" '
    $0 == b {skip=1; next}  $0 == e {skip=0; next}  !skip')"
  if [[ -z "${cleaned//[[:space:]]/}" ]]; then
    crontab -r 2>/dev/null || true
  else
    printf '%s\n' "$cleaned" | crontab -
  fi
fi
info "Done. Your other cron jobs were left alone."

# ---------------------------------------------------------------- apache
if [[ -e "$APACHE_SITE" || -e /etc/apache2/sites-enabled/speedtest.conf ]]; then
  step "Removing the Apache site"
  sudo a2dissite -q speedtest >/dev/null 2>&1 || true
  sudo rm -f "$APACHE_SITE"
  if [[ -e /etc/apache2/sites-available/000-default.conf && ! -e /etc/apache2/sites-enabled/000-default.conf ]]; then
    sudo a2ensite -q 000-default >/dev/null
    info "Re-enabled Apache's default site."
  fi
  if [[ $REMOVE_PROXY_MODS -eq 1 ]]; then
    sudo a2dismod -q -f proxy_http proxy >/dev/null 2>&1 || true
    info "Disabled proxy modules."
  else
    info "Left the proxy modules enabled (use --disable-proxy-mods if nothing else needs them)."
  fi
  if sudo apachectl configtest >/dev/null 2>&1; then
    sudo systemctl reload apache2 2>/dev/null || true
  else
    warn "apachectl configtest failed after the change. Check: sudo apachectl configtest"
  fi
fi

# ---------------------------------------------------------------- data
if [[ $PURGE -eq 1 ]]; then
  step "Deleting speed test data"
  if confirm "Really delete the database volume and $BACKUP_DIR? This can't be undone."; then
    [[ $have_podman -eq 1 ]] && { podman volume rm -f speedtest-data >/dev/null 2>&1 || true; }
    rm -rf "$BACKUP_DIR"
    rm -f "$HOME/speedtest-cron.log"
    info "Data deleted."
  else
    info "Kept the data."
  fi
fi

# ---------------------------------------------------------------- done
step "Done"
if [[ $PURGE -eq 0 ]]; then
  info "Kept: podman volume speedtest-data, $BACKUP_DIR, ~/speedtest-cron.log"
  info "To move the data to another Pi: copy the newest file from $BACKUP_DIR,"
  info "run install.sh there, then follow README > Backups > Restore."
fi
info "Left installed: podman, apache2 and user linger. Remove them only if nothing else needs them:"
info "  sudo apt remove podman apache2 && sudo loginctl disable-linger $USER"
