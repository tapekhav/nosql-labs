#!/bin/sh
set -eu
umask 077

pki_dir=$1
hot_ip=$2
warm_ip=$3
mkdir -p "$pki_dir"
cd "$pki_dir"

if [ ! -e root-ca.pem ] && [ ! -e root-ca-key.pem ]; then
    openssl req -new -x509 -newkey rsa:3072 -nodes -days 3650 -sha256 \
        -subj /CN=lab2-root-ca -keyout root-ca-key.pem -out root-ca.pem
    echo changed
fi
openssl x509 -in root-ca.pem -noout -checkend 2592000
test -s root-ca-key.pem

issue() {
    name=$1
    usage=$2
    address=${3-}
    if openssl x509 -in "$name.pem" -checkend 2592000 -noout >/dev/null 2>&1 \
        && [ -s "$name-key.pem" ] \
        && { [ -z "$address" ] || openssl x509 -in "$name.pem" -noout -checkip "$address" | grep -q 'does match'; }; then
        return
    fi

    work=$(mktemp -d "$PWD/.issue.XXXXXX")
    trap 'rm -rf "$work"' EXIT
    openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$work/key.pem"
    openssl req -new -key "$work/key.pem" -subj "/CN=$name" -out "$work/request.csr"
    {
        printf 'basicConstraints = critical,CA:FALSE\nkeyUsage = critical,digitalSignature,keyEncipherment\nextendedKeyUsage = %s\n' "$usage"
        if [ -n "$address" ]; then
            printf 'subjectAltName = DNS:%s,DNS:localhost,IP:127.0.0.1,IP:%s\n' "$name" "$address"
        fi
    } > "$work/extensions"
    openssl x509 -req -in "$work/request.csr" -CA root-ca.pem -CAkey root-ca-key.pem \
        -set_serial "0x$(openssl rand -hex 16)" -days 365 -sha256 \
        -extfile "$work/extensions" -out "$work/cert.pem"
    openssl verify -CAfile root-ca.pem "$work/cert.pem"
    mv "$work/key.pem" "$name-key.pem"
    mv "$work/cert.pem" "$name.pem"
    rm -rf "$work"
    trap - EXIT
    echo changed
}

issue os-hot serverAuth,clientAuth "$hot_ip"
issue os-warm serverAuth,clientAuth "$warm_ip"
issue admin clientAuth
issue dashboards serverAuth "$hot_ip"
