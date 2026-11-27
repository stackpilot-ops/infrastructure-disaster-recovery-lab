#!/usr/bin/env bash

set -euo pipefail

ANSIBLE_USER=ansible
ANSIBLE_HOME="/home/$ANSIBLE_USER"
PUBLIC_KEY_SOURCE=/vagrant/keys/controller-bootstrap.pub
SUDOERS_FILE="/etc/sudoers.d/$ANSIBLE_USER"

approved_public_key() {
  local path=$1 expected=$2 key_type key_blob fingerprint
  local -a lines

  if [[ ! "$expected" =~ ^SHA256:[A-Za-z0-9+/]{43}$ ]]; then
    echo "Set DR_LAB_CONTROLLER_KEY_FINGERPRINT from the trusted controller before provisioning." >&2
    return 1
  fi
  if [[ ! -f "$path" || -L "$path" ]]; then
    echo "Controller bootstrap public key is unavailable. Provision the controller first." >&2
    return 1
  fi
  if ! mapfile -t lines < "$path" || (( ${#lines[@]} != 1 )); then
    echo "Expected exactly one controller bootstrap public key." >&2
    return 1
  fi
  read -r key_type key_blob _ <<< "${lines[0]}"
  if [[ "$key_type" != ssh-ed25519 || ! "$key_blob" =~ ^[A-Za-z0-9+/]{68}$ ]]; then
    echo "Expected a bare Ed25519 controller public key." >&2
    return 1
  fi
  if ! fingerprint=$(printf '%s %s\n' "$key_type" "$key_blob" |
      ssh-keygen -l -E sha256 -f - | awk '{print $2}') || [[ "$fingerprint" != "$expected" ]]; then
    echo "Controller public key does not match the approved fingerprint." >&2
    return 1
  fi

  printf '%s %s\n' "$key_type" "$key_blob"
}

check_home() {
  local owner mode

  if [[ ! -d "$ANSIBLE_HOME" || -L "$ANSIBLE_HOME" ]] ||
      ! read -r owner mode < <(stat -c '%u %a' -- "$ANSIBLE_HOME") ||
      [[ "$owner" != "$1" || ! "$mode" =~ ^[0-7]{3,4}$ ]] ||
      (( (8#$mode & 8#022) != 0 )); then
    echo "Existing Ansible home must be a real directory owned by the Ansible account and writable only by its owner." >&2
    return 1
  fi
}

main() (
  expected=${DR_LAB_CONTROLLER_KEY_FINGERPRINT:-}
  ssh_dir="$ANSIBLE_HOME/.ssh"
  authorized_keys="$ssh_dir/authorized_keys"
  sudoers_dir=${SUDOERS_FILE%/*}
  sudo_rule="$ANSIBLE_USER ALL=(ALL) NOPASSWD:ALL"
  controller_key=$(approved_public_key "$PUBLIC_KEY_SOURCE" "$expected") || return 1

  account_exists=false
  if account=$(getent passwd "$ANSIBLE_USER"); then
    IFS=: read -r account_name _ uid gid _ home _ <<< "$account"
    if [[ "$account_name" != "$ANSIBLE_USER" || "$home" != "$ANSIBLE_HOME" ||
        ! "$uid" =~ ^[1-9][0-9]*$ || ! "$gid" =~ ^[1-9][0-9]*$ ]]; then
      echo "Existing Ansible account has an unexpected home, UID, or primary GID. Review the account before reprovisioning." >&2
      return 1
    fi
    account_exists=true
    check_home "$uid" || return 1
  elif [[ $? -ne 2 || -e "$ANSIBLE_HOME" || -L "$ANSIBLE_HOME" ]]; then
    echo "Cannot establish that both the Ansible account and its home are absent. Review them before provisioning." >&2
    return 1
  fi

  ssh_dir_exists=false
  if [[ -e "$ssh_dir" || -L "$ssh_dir" ]]; then
    if [[ ! -d "$ssh_dir" || -L "$ssh_dir" ||
        "$(stat -c '%u:%g:%a' -- "$ssh_dir")" != "$uid:$gid:700" ]]; then
      echo "Existing Ansible .ssh must be a real directory owned by the Ansible user and primary group with mode 0700." >&2
      return 1
    fi
    ssh_dir_exists=true
  fi

  if [[ -e "$ssh_dir/authorized_keys2" || -L "$ssh_dir/authorized_keys2" ]]; then
    echo "An alternate Ansible authorized_keys2 exists. Review all authorized identities before reprovisioning." >&2
    return 1
  fi
  key_exists=false
  if [[ -e "$authorized_keys" || -L "$authorized_keys" ]]; then
    if [[ ! -f "$authorized_keys" || -L "$authorized_keys" ||
        "$(stat -c '%u:%g:%a' -- "$authorized_keys")" != "$uid:$gid:600" ]]; then
      echo "Existing Ansible authorized_keys must be a regular file owned by the Ansible user and primary group with mode 0600." >&2
      return 1
    fi
    if ! approved_public_key "$authorized_keys" "$expected" >/dev/null 2>&1; then
      echo "Existing Ansible authorized_keys must contain only the approved bare public key. Review it before reprovisioning." >&2
      return 1
    fi
    key_exists=true
  fi

  if [[ ! -d "$sudoers_dir" || -L "$sudoers_dir" ]] ||
      ! read -r owner group mode < <(stat -c '%u %g %a' -- "$sudoers_dir") ||
      [[ "$owner" != 0 || "$group" != 0 || ! "$mode" =~ ^[0-7]{3,4}$ ]] ||
      (( (8#$mode & 8#022) != 0 )); then
    echo "The sudoers directory must be a real root:root directory writable only by root." >&2
    return 1
  fi

  sudoers_exists=false
  if [[ -e "$SUDOERS_FILE" || -L "$SUDOERS_FILE" ]]; then
    if [[ ! -f "$SUDOERS_FILE" || -L "$SUDOERS_FILE" ||
        "$(stat -c '%u:%g:%a' -- "$SUDOERS_FILE")" != '0:0:440' ]]; then
      echo "Existing Ansible sudoers policy must be a regular root:root file with mode 0440. Review it with visudo." >&2
      return 1
    fi
    if ! cmp -s -- "$SUDOERS_FILE" <(printf '%s\n' "$sudo_rule"); then
      echo "Existing Ansible sudoers policy differs from the lab policy. Review it with visudo before reprovisioning." >&2
      return 1
    fi
    sudoers_exists=true
  fi

  key_temp=
  sudoers_temp=
  trap '
    if [[ -n "$key_temp" ]]; then rm -f -- "$key_temp"; fi
    if [[ -n "$sudoers_temp" ]]; then rm -f -- "$sudoers_temp"; fi
  ' EXIT
  if ! "$sudoers_exists"; then
    # sudo ignores dot-prefixed names in its included directory.
    sudoers_temp=$(mktemp "$sudoers_dir/.ansible-bootstrap.XXXXXXXX") || return 1
    printf '%s\n' "$sudo_rule" > "$sudoers_temp" || return 1
    chown 0:0 -- "$sudoers_temp" || return 1
    chmod 0440 -- "$sudoers_temp" || return 1
    if ! visudo -qcf "$sudoers_temp"; then
      echo "The new Ansible sudoers policy failed validation. No policy was installed." >&2
      return 1
    fi
  fi

  if ! "$account_exists"; then
    useradd --create-home --home-dir "$ANSIBLE_HOME" --shell /bin/bash "$ANSIBLE_USER" || return 1
    uid=$(id -u "$ANSIBLE_USER") || return 1
    gid=$(id -g "$ANSIBLE_USER") || return 1
    check_home "$uid" || return 1
  fi
  if ! "$ssh_dir_exists"; then
    mkdir -m 0700 -- "$ssh_dir" || return 1
    chown "$uid:$gid" -- "$ssh_dir" || return 1
  fi
  if ! "$key_exists"; then
    key_temp=$(mktemp "$ssh_dir/.authorized-keys.XXXXXXXX") || return 1
    printf '%s\n' "$controller_key" > "$key_temp" || return 1
    chown "$uid:$gid" -- "$key_temp" || return 1
    chmod 0600 -- "$key_temp" || return 1
    if ! ln -T -- "$key_temp" "$authorized_keys"; then
      echo "Could not publish Ansible authorized_keys without replacing an existing path. Review the .ssh directory." >&2
      return 1
    fi
  fi
  if ! "$sudoers_exists" && ! ln -T -- "$sudoers_temp" "$SUDOERS_FILE"; then
    echo "Could not publish the Ansible sudoers policy without replacing an existing path. Review it with visudo." >&2
    return 1
  fi
  echo "Managed node configured for the explicitly approved controller identity."
)

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main
fi
