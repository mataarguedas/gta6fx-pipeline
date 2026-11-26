#!/usr/bin/env bash
# One-time (and re-runnable) VPS setup for GTA 6 Effect Tracker. See docs/deploy.md.
#
# Run as root on a fresh Ubuntu 24.04 / Debian 12 server, from a copy of the repo's infra/:
#   sudo bash infra/scripts/bootstrap.sh --pubkey /root/deploy_key.pub
#
# Idempotent: every step checks before it changes anything, so re-running it after editing
# infra/ (new systemd units, new env keys) is safe. It never prints secrets.
#
#   - deploy user (SSH key only), password and root-password SSH logins disabled
#   - ufw: deny incoming except 22, 80, 443
#   - unattended-upgrades for security updates
#   - Docker Engine + compose plugin from Docker's apt repository
#   - /srv/gta6fx/{app,publish/v1,raw,backups} and /srv/gta6fx/.env (mode 600) from the
#     template, with POSTGRES_PASSWORD and REVALIDATE_SECRET generated if empty
#   - systemd timers: nightly run 09:00 UTC, backup 08:30 UTC
set -euo pipefail

DEPLOY_USER="deploy"
PUBKEY_FILE=""
BASE="/srv/gta6fx"
SRC_INFRA="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

usage() {
  echo "usage: bootstrap.sh [--user NAME] [--pubkey FILE]" >&2
  exit 2
}
while [[ $# -gt 0 ]]; do
  case "$1" in
    --user) DEPLOY_USER="${2:?}"; shift 2 ;;
    --pubkey) PUBKEY_FILE="${2:?}"; shift 2 ;;
    -h | --help) usage ;;
    *) usage ;;
  esac
done

log() { printf '\n==> %s\n' "$*"; }
[[ $EUID -eq 0 ]] || { echo "run as root (sudo)" >&2; exit 1; }
[[ "$DEPLOY_USER" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || { echo "bad user name" >&2; exit 2; }
# shellcheck source=/dev/null
. /etc/os-release
case "${ID:-}" in ubuntu | debian) ;; *) echo "unsupported OS: ${ID:-unknown}" >&2; exit 1 ;; esac

export DEBIAN_FRONTEND=noninteractive

log "Base packages"
apt-get update -qq
apt-get install -y -qq ca-certificates curl gnupg ufw unattended-upgrades openssl rsync >/dev/null

log "Deploy user: $DEPLOY_USER"
if ! id "$DEPLOY_USER" >/dev/null 2>&1; then
  useradd --create-home --shell /bin/bash "$DEPLOY_USER"
fi
passwd -l "$DEPLOY_USER" >/dev/null # key-only: no password login, ever
install -d -m 700 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "/home/$DEPLOY_USER/.ssh"
AUTH="/home/$DEPLOY_USER/.ssh/authorized_keys"
touch "$AUTH"
if [[ -n "$PUBKEY_FILE" ]]; then
  key="$(head -n1 "$PUBKEY_FILE")"
  [[ "$key" =~ ^(ssh-ed25519|ecdsa-sha2-|ssh-rsa)\  ]] || { echo "not an SSH public key: $PUBKEY_FILE" >&2; exit 2; }
  grep -qxF "$key" "$AUTH" || echo "$key" >>"$AUTH"
elif [[ ! -s "$AUTH" && -s /root/.ssh/authorized_keys ]]; then
  cp /root/.ssh/authorized_keys "$AUTH"
fi
chown "$DEPLOY_USER:$DEPLOY_USER" "$AUTH"
chmod 600 "$AUTH"
[[ -s "$AUTH" ]] || { echo "no SSH key for $DEPLOY_USER: pass --pubkey FILE" >&2; exit 1; }

log "SSH: keys only"
cat >/etc/ssh/sshd_config.d/99-gta6fx.conf <<'SSHD'
# Managed by infra/scripts/bootstrap.sh
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin prohibit-password
PubkeyAuthentication yes
SSHD
sshd -t
systemctl reload ssh 2>/dev/null || systemctl reload sshd

log "Firewall: 22, 80, 443"
ufw default deny incoming >/dev/null
ufw default allow outgoing >/dev/null
ufw allow 22/tcp >/dev/null
ufw allow 80/tcp >/dev/null
ufw allow 443/tcp >/dev/null
ufw allow 443/udp >/dev/null # HTTP/3
ufw --force enable >/dev/null
# Note: Docker writes its own iptables rules for published ports. Only caddy publishes any
# (80/443); Postgres is on an internal network and is never published.

log "Automatic security updates"
cat >/etc/apt/apt.conf.d/20auto-upgrades <<'APT'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT::Periodic::AutocleanInterval "7";
APT
systemctl enable --now unattended-upgrades >/dev/null 2>&1 || true

log "Docker Engine"
if ! command -v docker >/dev/null 2>&1; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL "https://download.docker.com/linux/${ID}/gpg" -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/${ID} ${VERSION_CODENAME} stable" \
    >/etc/apt/sources.list.d/docker.list
  apt-get update -qq
  apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >/dev/null
fi
systemctl enable --now docker >/dev/null
# Membership in the docker group is root-equivalent; acceptable on this single-purpose host.
usermod -aG docker "$DEPLOY_USER"
# Keep container logs bounded.
if [[ ! -f /etc/docker/daemon.json ]]; then
  echo '{"log-driver":"json-file","log-opts":{"max-size":"10m","max-file":"3"}}' >/etc/docker/daemon.json
  systemctl restart docker
fi

log "Directories under $BASE"
install -d -m 755 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$BASE" "$BASE/app" "$BASE/publish" "$BASE/publish/v1"
install -d -m 750 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$BASE/raw" "$BASE/backups"
# The pipeline container runs as uid 10001; it writes the publish tree and raw archive.
chown -R 10001:"$DEPLOY_USER" "$BASE/publish" "$BASE/raw"
chmod -R g+rwX "$BASE/publish" "$BASE/raw"

log "App files (infra/) -> $BASE/app/infra"
if [[ "$SRC_INFRA" != "$BASE/app/infra" ]]; then
  rsync -a --delete --exclude 'tests/' "$SRC_INFRA/" "$BASE/app/infra/"
  chown -R "$DEPLOY_USER:$DEPLOY_USER" "$BASE/app"
fi

log "Environment file $BASE/.env"
ENV_FILE="$BASE/.env"
if [[ ! -f "$ENV_FILE" ]]; then
  install -m 600 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$SRC_INFRA/prod.env.example" "$ENV_FILE"
  echo "created $ENV_FILE from the template: edit it before the first run"
fi
chmod 600 "$ENV_FILE"
chown "$DEPLOY_USER:$DEPLOY_USER" "$ENV_FILE"
# Add any keys the template gained since the file was created (values left empty).
while IFS= read -r line; do
  [[ "$line" =~ ^([A-Z0-9_]+)= ]] || continue
  grep -q "^${BASH_REMATCH[1]}=" "$ENV_FILE" || echo "${BASH_REMATCH[1]}=" >>"$ENV_FILE"
done <"$SRC_INFRA/prod.env.example"
# Generate secrets that are still empty (hex: safe inside a database URL).
for key in POSTGRES_PASSWORD REVALIDATE_SECRET; do
  if grep -q "^${key}=$" "$ENV_FILE"; then
    sed -i "s/^${key}=$/${key}=$(openssl rand -hex 32)/" "$ENV_FILE"
    echo "generated $key (stored in $ENV_FILE, not printed)"
  fi
done

log "systemd timers"
for unit in gta6fx-nightly.service gta6fx-nightly.timer gta6fx-backup.service gta6fx-backup.timer; do
  sed "s/^User=deploy$/User=$DEPLOY_USER/; s/^Group=deploy$/Group=$DEPLOY_USER/" \
    "$SRC_INFRA/systemd/$unit" >"/etc/systemd/system/$unit"
done
systemctl daemon-reload
systemctl enable --now gta6fx-nightly.timer gta6fx-backup.timer >/dev/null

log "Done"
cat <<NEXT
Next steps (docs/deploy.md):
  1. Edit $ENV_FILE (DATA_DOMAIN, CORS_ORIGIN_REGEX, PIPELINE_IMAGE, API keys).
  2. Point DNS for the data domain at this server.
  3. Deploy an image: sudo -u $DEPLOY_USER $BASE/app/infra/scripts/deploy.sh <tag>
  4. First run:      sudo -u $DEPLOY_USER $BASE/app/infra/scripts/nightly.sh
NEXT
