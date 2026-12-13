#!/usr/bin/env bash
# Microsoft Copilot Insights - installer for Linux servers with Docker.
#
# Run from the extracted package folder:   sudo ./install.sh
#   sudo ./install.sh            install, or update an existing installation
#   sudo ./install.sh uninstall  remove it (asks before deleting any data)
#
# Connecting Microsoft 365 and Azure OpenAI is done afterwards, either with
# CopilotInsights.cmd on a Windows PC or in the dashboard's Settings page.
set -euo pipefail

PACKAGE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="${COWORK_INSIGHTS_DIR:-/opt/copilot-insights}"
APP_NAME="Microsoft Copilot Insights"

bold() { printf '\033[1m%s\033[0m\n' "$*"; }
step() { printf '\n\033[36m== %s\033[0m\n' "$*"; }
ok() { printf '   \033[32mOK\033[0m  %s\n' "$*"; }
info() { printf '       %s\n' "$*"; }
warn() { printf '   \033[33m!\033[0m   %s\n' "$*"; }
fail() { printf '\n   \033[31mX\033[0m   %s\n\n' "$*"; exit 1; }
ask() { local q="$1" d="${2:-}" a; if [ -n "$d" ]; then read -r -p "   $q [$d] " a; else read -r -p "   $q " a; fi; echo "${a:-$d}"; }
confirm() { local q="$1" d="${2:-y}" a; while true; do read -r -p "   $q ($([ "$d" = y ] && echo Y/n || echo y/N)) " a; a="${a:-$d}"; case "${a,,}" in y|yes) return 0;; n|no) return 1;; esac; done; }

# release.json is simple enough to read with grep, so neither python nor jq is needed.
release_value() { grep -o "\"$1\": *\"[^\"]*\"" "$PACKAGE_ROOT/release.json" | head -1 | sed 's/.*: *"\(.*\)"/\1/'; }
image_field() { # image_field <api|worker|postgres> <file|ref>
  tr -d '\n' < "$PACKAGE_ROOT/release.json" | grep -o "\"$1\": *{[^}]*}" | grep -o "\"$2\": *\"[^\"]*\"" | sed 's/.*: *"\(.*\)"/\1/'
}

random_string() { # random_string <length> - letters and digits without look-alikes
  # head closes its input after enough random bytes; tr then receives SIGPIPE.
  # Ignore only that expected pipeline result, not failures in callers.
  [[ "$1" =~ ^[1-9][0-9]*$ ]] && [ "$1" -le 4096 ] || return 1
  local result status=0
  result=$(LC_ALL=C tr -dc 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789' < /dev/urandom | head -c "$1") || status=$?
  [ "$status" = 0 ] || [ "$status" = 141 ] || return "$status"
  [ "${#result}" = "$1" ] || return 1
  printf '%s' "$result"
}
strong_password() { local p; while true; do p="$(random_string "${1:-32}")"; [[ "$p" =~ [A-Z] && "$p" =~ [a-z] && "$p" =~ [0-9] ]] && { echo "$p"; return; }; done; }
admin_password() { local p; while true; do p="$(random_string 5)-$(random_string 5)-$(random_string 5)-$(random_string 5)"; [[ "$p" =~ [A-Z] && "$p" =~ [a-z] && "$p" =~ [0-9] ]] && { echo "$p"; return; }; done; }
fernet_key() { head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '\n'; }

compose() { docker compose --project-directory "$INSTALL_DIR" "$@"; }
wait_healthy() { local _ cid; for _ in $(seq 1 60); do cid=$(compose ps -q api); [ -n "$cid" ] && [ "$(docker inspect -f '{{.State.Health.Status}}' "$cid" 2>/dev/null)" = healthy ] && return 0; sleep 5; done; return 1; }
port_free() { ! (ss -ltnH 2>/dev/null || netstat -ltn 2>/dev/null) | awk '{print $4}' | grep -Eq "[:.]$1\$"; }

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    if command -v sudo >/dev/null; then exec sudo -E bash "$0" "$@"; fi
    fail "Run this as root (for example: sudo ./install.sh)."
  fi
}

check_docker() {
  step "Checking Docker"
  if ! command -v docker >/dev/null; then
    warn "Docker isn't installed on this server."
    if confirm "Install Docker Engine now from docker.com (needs internet access)?" y; then
      curl -fsSL https://get.docker.com | sh || fail "Installing Docker failed. Ask your IT team to install Docker Engine, then run this again."
      systemctl enable --now docker >/dev/null 2>&1 || true
    else
      fail "Install Docker Engine (https://docs.docker.com/engine/install/), then run this again."
    fi
  fi
  docker info >/dev/null 2>&1 || { systemctl start docker >/dev/null 2>&1 || true; sleep 3; docker info >/dev/null 2>&1 || fail "Docker is installed but not running. Start it (sudo systemctl start docker) and run this again."; }
  docker compose version >/dev/null 2>&1 || fail "Docker Compose is missing. Install the docker-compose-plugin package, then run this again."
  [ "$(uname -m)" = x86_64 ] || fail "This server is $(uname -m). Copilot Insights needs a 64-bit Intel or AMD (x86_64) server."
  ok "Docker is running."
}

check_package() {
  step "Checking the package"
  [ -s "$PACKAGE_ROOT/SHA256SUMS.txt" ] || fail "The package checksum list is missing."
  ( cd "$PACKAGE_ROOT" && sha256sum --strict -c SHA256SUMS.txt >/dev/null ) \
    || fail "Some package files are missing or damaged. Download the package again and extract all of it."
  ok "Package files are complete and unchanged."
}

write_env() { # write_env <file> ; reads the ENV_* variables
  umask 077
  {
    echo "# Microsoft Copilot Insights settings and secrets."
    echo "# Keep this file private: anyone who can read it can read the data. Do not email or copy it."
    for k in "${ENV_KEYS[@]}"; do echo "$k=${ENV[$k]}"; done
  } > "$1"
  chmod 600 "$1"; chown root:root "$1"
}
read_env() {
  declare -gA ENV; ENV_KEYS=()
  local line k v
  # Split only the first equals sign: read with IFS='=' can strip key padding.
  while IFS= read -r line || [ -n "$line" ]; do
    [[ "$line" == *=* ]] || continue
    k="${line%%=*}"; v="${line#*=}"
    [[ "$k" =~ ^[A-Z0-9_]+$ ]] || continue
    ENV[$k]="$v"; ENV_KEYS+=("$k")
  done < "$1"
}
set_env() { [[ -v "ENV[$1]" ]] || ENV_KEYS+=("$1"); ENV[$1]="$2"; }
unset_env() { unset "ENV[$1]"; local n=(); for k in "${ENV_KEYS[@]}"; do [ "$k" != "$1" ] && n+=("$k"); done; ENV_KEYS=("${n[@]}"); }

# Only an HTTPS origin is accepted: public routing and certificates belong to IT.
valid_public_url() {
  [[ "$1" =~ ^https://([a-zA-Z0-9]([a-zA-Z0-9.-]*[a-zA-Z0-9])?)(:([0-9]{1,5}))?$ ]] || return 1
  local port="${BASH_REMATCH[4]:-443}"
  (( 10#$port >= 1 && 10#$port <= 65535 ))
}
valid_bind_address() {
  local a b c d part
  [[ "$1" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || return 1
  IFS=. read -r a b c d <<< "$1"
  for part in "$a" "$b" "$c" "$d"; do [[ "$part" =~ ^(0|[1-9][0-9]{0,2})$ ]] && (( 10#$part <= 255 )) || return 1; done
  (( 10#$a == 127 || 10#$a == 10 || (10#$a == 172 && 10#$b >= 16 && 10#$b <= 31) || (10#$a == 192 && 10#$b == 168) ))
}
validate_proxy_settings() {
  valid_public_url "${ENV[PUBLIC_BASE_URL]:-}" || fail "PUBLIC_BASE_URL must be an HTTPS origin, for example https://insights.strantheavy.example (no path, query or user information)."
  valid_bind_address "${ENV[API_BIND_ADDRESS]:-}" || fail "API_BIND_ADDRESS must be a loopback or private IPv4 address, never 0.0.0.0 or a public address."
  local port="${ENV[API_PORT]:-}" hops="${ENV[TRUSTED_PROXY_HOPS]:-}"
  [[ "$port" =~ ^[1-9][0-9]{0,4}$ ]] && (( port <= 65535 )) || fail "API_PORT must be between 1 and 65535."
  [[ "$hops" =~ ^[0-5]$ ]] || fail "TRUSTED_PROXY_HOPS must be between 0 and 5."
}
refuse_legacy_proxy() {
  if [[ -v 'ENV[CADDY_IMAGE]' ]] || { [ -f "$INSTALL_DIR/compose.yaml" ] && grep -Eq '^  (proxy|caddy):' "$INSTALL_DIR/compose.yaml"; }; then
    fail "This installation uses a legacy bundled proxy. Nothing has been changed. Arrange your own HTTPS reverse proxy and follow docs/install/02-install-with-docker.md before updating. Keep database data and encryption keys."
  fi
}

write_manage_script() {
  cat > "$INSTALL_DIR/copilot-insights" <<'SH'
#!/usr/bin/env bash
# Manage Microsoft Copilot Insights:  sudo ./copilot-insights start|stop|status|logs|backup|size
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
c() { docker compose --project-directory "$DIR" "$@"; }
case "${1:-status}" in
  start)  c up -d ;;
  stop)   c stop ;;
  status) c ps ;;
  logs)   c logs --tail 200 "${2:-api}" ;;
  backup) umask 077; mkdir -p "$DIR/backups"; f="$DIR/backups/copilot-insights-$(date +%Y%m%d-%H%M).dump"
          c exec -T db pg_dump -U cowork -Fc copilotinsights > "$f" && chmod 600 "$f" && echo "Backup saved to $f" ;;
  size)   # What the collected data is actually taking up, so disk can be added before it runs out.
          echo -n "Collected data: "
          c exec -T db psql -U cowork -d copilotinsights -tAc \
            "SELECT pg_size_pretty(pg_database_size(current_database()))"
          echo "Free space on this server:"
          df -h "$DIR" ;;
  *)      echo "Usage: $0 start|stop|status|logs [service]|backup|size"; exit 1 ;;
esac
SH
  chmod 750 "$INSTALL_DIR/copilot-insights"
}

install_or_update() {
  require_root "$@"
  bold ""; bold "  $APP_NAME - version $(release_value version)"
  local version; version="$(release_value version)"
  INSTALL_DIR="$(ask "Folder for Copilot Insights" "$INSTALL_DIR")"
  local env_file="$INSTALL_DIR/.env" update=false admin_pw=""
  if [ -f "$env_file" ]; then
    read_env "$env_file"
    refuse_legacy_proxy
    confirm "Copilot Insights ${ENV[APP_VERSION]:-} is installed here. Update it to $version? Data and settings are kept." y || exit 0
    update=true
  fi
  if ! $update; then
    declare -gA ENV; ENV_KEYS=()
    refuse_legacy_proxy
  fi

  if $update; then
    set_env APP_VERSION "$version"
    set_env POSTGRES_IMAGE "$(image_field postgres ref)"
  else
    declare -gA ENV; ENV_KEYS=()
    step "Choosing the reverse-proxy connection"
    info "Your IT team must configure the HTTPS reverse proxy and certificate separately."
    local url; url="$(ask "Public HTTPS address (for example https://insights.strantheavy.example)")"; url="${url%/}"
    set_env PUBLIC_BASE_URL "$url"
    set_env API_BIND_ADDRESS "$(ask "Private API bind address (restrict access to your proxy)" "127.0.0.1")"
    set_env API_PORT "$(ask "API port" "8005")"
    set_env TRUSTED_PROXY_HOPS "$(ask "Trusted forwarding proxies (0-5)" "1")"

    step "Creating passwords and keys"
    admin_pw="$(admin_password)"
    set_env APP_VERSION "$version"
    set_env POSTGRES_IMAGE "$(image_field postgres ref)"
    set_env POSTGRES_PASSWORD "$(strong_password 32)"
    set_env SECRET_KEY "$(random_string 64)"
    set_env FERNET_KEY "$(fernet_key)"
    set_env ADMIN_USERNAME admin
    set_env ADMIN_PASSWORD "$admin_pw"
    set_env ACCESS_TOKEN_EXPIRE_MINUTES 720
    set_env LOG_LEVEL INFO
    ok "Created strong random passwords and keys."
  fi
  validate_proxy_settings
  check_package
  check_docker
  mkdir -p "$INSTALL_DIR"
  step "Loading the software into Docker (this can take a few minutes)"
  for n in api worker postgres; do docker load -i "$PACKAGE_ROOT/$(image_field "$n" file)" >/dev/null; ok "Loaded $(image_field "$n" ref)"; done
  cp "$PACKAGE_ROOT/install/docker/compose.yaml" "$INSTALL_DIR/compose.yaml"
  write_env "$env_file"
  chmod 700 "$INSTALL_DIR"
  ok "Settings saved; only root can read them."

  step "Starting Copilot Insights"
  compose up -d --remove-orphans >/dev/null 2>&1 || { compose up -d; fail "Docker couldn't start Copilot Insights (see the messages above)."; }
  wait_healthy || fail "Copilot Insights didn't start within 5 minutes. Run 'sudo $INSTALL_DIR/copilot-insights logs' and send the output to your support contact."
  if [ -n "$admin_pw" ]; then
    # The first administrator now exists; don't leave its password on disk.
    unset_env ADMIN_PASSWORD
    write_env "$env_file"
    compose up -d >/dev/null 2>&1
    wait_healthy || fail "Copilot Insights did not recover after removing the bootstrap password. Check container logs."
  fi
  write_manage_script
  local url="${ENV[PUBLIC_BASE_URL]}"
  if curl -fsS --max-time 10 "$url/health" >/dev/null 2>&1; then ok "Copilot Insights is running at $url"
  else warn "Copilot Insights is running, but $url didn't answer from this server. Configure your HTTPS reverse proxy, certificate and DNS before signing in. The API is not a public HTTP endpoint."; fi

  if [ -n "$admin_pw" ]; then
    printf '\n   \033[32m------------------------------------------------------------\033[0m\n'
    printf '   \033[32mDashboard:  %s\033[0m\n   \033[32mUsername:   admin\033[0m\n   \033[32mPassword:   %s\033[0m\n' "$url" "$admin_pw"
    printf '   \033[32m------------------------------------------------------------\033[0m\n'
    info "Save this password in your organisation's password manager now."
    info "It is shown only once and is not saved anywhere on this server."
    read -r -p "   Press Enter once you have saved the password " _
    clear || true
  fi
  step "Done"
  info "Manage it with: sudo $INSTALL_DIR/copilot-insights start|stop|status|logs|backup"
  info "Next: connect Microsoft 365 - run CopilotInsights.cmd on a Windows PC (option 3), or use the"
  info "dashboard's Settings page. A Global Administrator must sign in."
}

uninstall() {
  require_root "$@"
  INSTALL_DIR="$(ask "Folder Copilot Insights is installed in" "$INSTALL_DIR")"
  [ -f "$INSTALL_DIR/compose.yaml" ] || fail "Copilot Insights isn't installed in $INSTALL_DIR."
  warn "You can keep the collected data (to reinstall later) or delete it permanently."
  local a; read -r -p "   Type DELETE to delete all data permanently, or press Enter to keep it: " a
  if [ "$a" = DELETE ]; then compose down -v --remove-orphans; rm -rf "$INSTALL_DIR"; ok "Deleted Copilot Insights and its data."
  else compose down --remove-orphans; ok "Removed the containers. Data and settings are kept in Docker and $INSTALL_DIR."; fi
}

if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then return 0; fi

case "${1:-install}" in
  install|update) install_or_update "$@" ;;
  uninstall) uninstall "$@" ;;
  *) echo "Usage: sudo ./install.sh [install|uninstall]"; exit 1 ;;
esac
