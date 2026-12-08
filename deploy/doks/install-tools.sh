#!/bin/sh
# Install only into the explicit writable destination.
set -eu
out=${1:?usage: install-tools.sh <directory> helm|kubectl}
tool=${2:?usage: install-tools.sh <directory> helm|kubectl}
case $(uname -m) in
    x86_64) arch=amd64 ;;
    aarch64|arm64) arch=arm64 ;;
    *) echo 'Unsupported architecture' >&2; exit 1 ;;
esac
mkdir -p "$out"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
case "$tool" in
    helm)
        url=https://get.helm.sh/helm-v3.19.5-linux-$arch.tar.gz
        curl -fsSL --retry 3 "$url" -o "$tmp/helm.tar.gz"
        curl -fsSL --retry 3 "$url.sha256sum" -o "$tmp/sha256"
        (cd "$tmp" && printf '%s  helm.tar.gz\n' "$(cut -d' ' -f1 sha256)" | sha256sum -c)
        tar -xzf "$tmp/helm.tar.gz" -C "$tmp" "linux-$arch/helm"
        install -m 0755 "$tmp/linux-$arch/helm" "$out/helm"
        ;;
    kubectl)
        url=https://dl.k8s.io/release/v1.36.6/bin/linux/$arch/kubectl
        curl -fsSL --retry 3 "$url" -o "$tmp/kubectl"
        curl -fsSL --retry 3 "$url.sha256" -o "$tmp/sha256"
        (cd "$tmp" && printf '%s  kubectl\n' "$(cat sha256)" | sha256sum -c)
        install -m 0755 "$tmp/kubectl" "$out/kubectl"
        ;;
    *) echo "Unknown tool $tool" >&2; exit 1 ;;
esac
