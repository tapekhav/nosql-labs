#!/usr/bin/env bash
set -euo pipefail
set +x
umask 077
[[ $EUID -eq 0 ]] || { echo 'Run with sudo inside the Ubuntu 24.04 arm64 VM.' >&2; exit 1; }
[[ $(dpkg --print-architecture) == arm64 ]] || { echo 'Expected Ubuntu arm64.' >&2; exit 1; }
. /etc/os-release
[[ $ID == ubuntu && $VERSION_CODENAME == noble ]] || { echo 'Expected Ubuntu 24.04 noble.' >&2; exit 1; }
HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
RUNTIME=/var/lib/mongodb-lab
install -d -m 0700 "$RUNTIME" "$RUNTIME/backups" "$RUNTIME/gnupg"
bash "$HERE/install-packages.sh"
# Повторный provision также закрывает лишний listener от старой установки.
if dpkg-query -W -f='${Status}' prometheus-node-exporter 2>/dev/null | grep -q 'install ok installed'; then
  systemctl disable --now prometheus-node-exporter.service
fi
python3 - "$RUNTIME" <<'PY'
import json, os, secrets, sys
from pathlib import Path
root = Path(sys.argv[1])
path = root / 'credentials.json'
if not path.exists():
    data = {name: secrets.token_hex(32) for name in ('admin', 'reader', 'writer', 'temporary', 'monitor', 'grafana')}
    with open(path, 'x', opener=lambda p, f: os.open(p, f, 0o600)) as output:
        json.dump(data, output)
    path.chmod(0o600)
if not (path.stat().st_uid == 0 and path.stat().st_mode & 0o777 == 0o600):
    raise ValueError('Unsafe credentials permissions')
data = json.loads(path.read_text())
if not (all(isinstance(data[k], str) and len(data[k]) == 64 and all(c in '0123456789abcdef' for c in data[k]) for k in ('admin', 'reader', 'writer', 'temporary', 'monitor', 'grafana'))):
    raise ValueError('Unexpected credentials format')
(root / 'exporter.conf').write_text('MONGODB_URI=mongodb://lab_monitor:' + data['monitor'] + '@127.0.0.1:27017/admin?authSource=admin\n')
(root / 'grafana.conf').write_text('GF_SECURITY_ADMIN_PASSWORD=' + data['grafana'] + '\n')
for name in ('exporter.conf', 'grafana.conf'):
    (root / name).chmod(0o600)
PY
cat > /etc/mongod.conf <<'YAML'
storage:
  dbPath: /var/lib/mongodb
systemLog:
  destination: file
  logAppend: true
  path: /var/log/mongodb/mongod.log
net:
  port: 27017
  bindIp: 127.0.0.1
security:
  authorization: enabled
YAML
chmod 0644 /etc/mongod.conf
systemctl enable mongod
systemctl restart mongod
ready=false
for ((attempt=0; attempt<30; attempt++)); do
  if LAB_ACTION=bootstrap mongosh --quiet --host 127.0.0.1 --port 27017 --file "$HERE/mongo.js"; then ready=true; break; fi
  sleep 1
done
[[ $ready == true ]] || { echo 'Authenticated MongoDB bootstrap failed.' >&2; exit 1; }
exporter_binary=/usr/local/bin/mongodb_exporter
exporter_sha256=9282dca80bbb2d29f8a97903bf80ae35f60af81cd9071bc5f83905273bfd72dc
if [[ ! -x $exporter_binary ]] || ! sha256sum --check --status <<< "$exporter_sha256  $exporter_binary"; then
  archive=$(mktemp "$RUNTIME/exporter.XXXXXX.tar.gz")
  extract=$(mktemp -d "$RUNTIME/exporter.XXXXXX")
  trap 'rm -f -- "$archive"; rm -rf -- "$extract"' EXIT
  curl --connect-timeout 15 --max-time 600 --fail --silent --show-error --location https://github.com/percona/mongodb_exporter/releases/download/v0.54.0/mongodb_exporter-0.54.0.linux-arm64.tar.gz --output "$archive"
  printf '79cb0d5137cc439d9ad385fe23667273d4f9c5a960c33141ed99b85e28172552  %s\n' "$archive" | sha256sum --check --status
  # Архив доверяется только после проверки фиксированного SHA256.
  tar -xzf "$archive" -C "$extract" --no-same-owner
  binary=$(find "$extract" -type f -name mongodb_exporter -print -quit)
  [[ -n $binary ]] || { echo 'Exporter binary missing from archive.' >&2; exit 1; }
  install -m 0755 "$binary" "$exporter_binary"
  rm -f -- "$archive"
  rm -rf -- "$extract"
  trap - EXIT
fi
if ! id mongodb-exporter >/dev/null 2>&1; then useradd --system --no-create-home --shell /usr/sbin/nologin mongodb-exporter; fi
cat > /etc/systemd/system/mongodb-exporter.service <<'UNIT'
[Unit]
Description=Local MongoDB lab exporter
After=network.target mongod.service
[Service]
User=mongodb-exporter
Group=mongodb-exporter
EnvironmentFile=/var/lib/mongodb-lab/exporter.conf
ExecStart=/usr/local/bin/mongodb_exporter --web.listen-address=127.0.0.1:9216 --collector.diagnosticdata
Restart=on-failure
NoNewPrivileges=true
ProtectHome=true
ProtectSystem=strict
PrivateTmp=true
[Install]
WantedBy=multi-user.target
UNIT
install -m 0644 "$HERE/prometheus.yml" /etc/prometheus/prometheus.yml
install -d -m 0755 /etc/systemd/system/prometheus.service.d /etc/systemd/system/grafana-server.service.d
cat > /etc/systemd/system/prometheus.service.d/lab.conf <<'UNIT'
[Service]
ExecStart=
ExecStart=/usr/bin/prometheus --config.file=/etc/prometheus/prometheus.yml --storage.tsdb.path=/var/lib/prometheus/metrics2 --web.listen-address=127.0.0.1:9090 --storage.tsdb.retention.time=3d
UNIT
cat > /etc/systemd/system/grafana-server.service.d/lab.conf <<'UNIT'
[Service]
EnvironmentFile=/var/lib/mongodb-lab/grafana.conf
UNIT
cat > /etc/grafana/grafana.ini <<'INI'
[server]
http_addr = 127.0.0.1
http_port = 3000
[analytics]
reporting_enabled = false
check_for_updates = false
[security]
admin_user = lab_admin
[auth.anonymous]
enabled = true
org_role = Viewer
[users]
allow_sign_up = false
INI
chmod 0644 /etc/grafana/grafana.ini
install -d -m 0755 /etc/grafana/provisioning/datasources /etc/grafana/provisioning/dashboards /var/lib/grafana/dashboards
install -m 0644 "$HERE/grafana/datasource.yml" /etc/grafana/provisioning/datasources/lab.yml
install -m 0644 "$HERE/grafana/provider.yml" /etc/grafana/provisioning/dashboards/lab.yml
install -m 0644 "$HERE/grafana/dashboard.json" /var/lib/grafana/dashboards/lab.json
systemctl daemon-reload
systemctl enable mongodb-exporter prometheus grafana-server
systemctl restart mongodb-exporter prometheus grafana-server
bash "$HERE/lab.sh" seed
printf '%s\n' 'Provisioning complete; run sudo bash lab1/lab.sh verify after several scrape intervals.'
