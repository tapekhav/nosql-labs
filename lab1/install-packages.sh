#!/usr/bin/env bash
set -euo pipefail

installed() {
  [[ $(dpkg-query -W -f='${Status}' "$1" 2>/dev/null) == 'install ok installed' ]]
}

if ! installed grafana; then
  echo 'Install the Grafana OSS package as described in lab1/README.md before setup.' >&2
  exit 1
fi

required=(ca-certificates curl gnupg jq python3 mongodb-org prometheus)
all_present=true
for package in "${required[@]}"; do
  if ! installed "$package"; then
    all_present=false
    break
  fi
done
if [[ $all_present == true ]]; then
  echo 'MongoDB, Grafana and all package prerequisites are already installed.'
  exit 0
fi

[[ $EUID -eq 0 ]] || { echo 'Run the installation with sudo inside the Ubuntu VM.' >&2; exit 1; }
RUNTIME=/var/lib/mongodb-lab
install -d -m 0700 "$RUNTIME" "$RUNTIME/gnupg"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install --no-install-recommends -y ca-certificates curl gnupg jq python3
curl --connect-timeout 15 --max-time 120 --fail --silent --show-error --location https://pgp.mongodb.com/server-8.0.asc | gpg --no-options --homedir "$RUNTIME/gnupg" --batch --yes --dearmor -o /usr/share/keyrings/mongodb-server-8.0.gpg
chmod 0644 /usr/share/keyrings/mongodb-server-8.0.gpg
printf '%s\n' 'deb [arch=arm64 signed-by=/usr/share/keyrings/mongodb-server-8.0.gpg] https://repo.mongodb.org/apt/ubuntu noble/mongodb-org/8.0 multiverse' > /etc/apt/sources.list.d/mongodb-org-8.0.list
chmod 0644 /etc/apt/sources.list.d/mongodb-org-8.0.list
apt-get update
# Пакеты не должны запускать MongoDB с исходной конфигурацией без авторизации.
[[ ! -e /usr/sbin/policy-rc.d ]] || { echo 'Existing policy-rc.d: inspect VM before provisioning.' >&2; exit 1; }
printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d
chmod 0755 /usr/sbin/policy-rc.d
trap 'rm -f /usr/sbin/policy-rc.d' EXIT
apt-get install --no-install-recommends -y mongodb-org prometheus
rm -f /usr/sbin/policy-rc.d
trap - EXIT
