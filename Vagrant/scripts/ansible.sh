#!/usr/bin/env bash

set -euo pipefail

identity=/home/vagrant/.ssh/ansible_ed25519
exchange_dir=/vagrant/keys

echo "Installing Ansible..."
apt-get update
apt-get install -y ansible

install -d -m 0700 -o vagrant -g vagrant /home/vagrant/.ssh
if [[ -L "$identity" || -L "$identity.pub" ]]; then
  echo "Controller SSH identity paths must be regular files." >&2
  exit 1
fi
if [[ ! -e "$identity" && ! -e "$identity.pub" ]]; then
  sudo -u vagrant ssh-keygen -q -t ed25519 -N '' -C ansible-control-node -f "$identity"
elif [[ ! -f "$identity" ]]; then
  echo "Controller SSH private identity is unavailable. Review the existing files before provisioning." >&2
  exit 1
fi

if [[ -L "$exchange_dir" ]]; then
  echo "Controller bootstrap exchange directory must not be a symbolic link." >&2
  exit 1
fi
install -d -m 0755 -- "$exchange_dir"
public_export=$(mktemp "$exchange_dir/.controller-bootstrap.XXXXXXXX")
trap 'rm -f -- "$public_export"' EXIT

# Derive the public key from the guest-local identity. Never export the private key.
sudo -u vagrant ssh-keygen -y -P '' -f "$identity" > "$public_export"
if ! grep -Eq '^ssh-ed25519 [A-Za-z0-9+/]+([ =]|$)' "$public_export"; then
  echo "The controller identity must be an Ed25519 key." >&2
  exit 1
fi
chmod 0644 -- "$public_export"
mv -fT -- "$public_export" "$exchange_dir/controller-bootstrap.pub"

echo "Controller bootstrap public key is ready for explicit fingerprint approval."
