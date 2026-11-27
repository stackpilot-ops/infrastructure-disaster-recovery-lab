#!/usr/bin/env bash

set -euo pipefail

tests_dir=$(cd -- "$(dirname -- "$0")" && pwd)
source "$tests_dir/../scripts/ansible-managed.sh"

work=$(mktemp -d)
cleanup() {
  local test_dir path
  for test_dir in "$work"/case.*; do
    [[ -d "$test_dir" ]] || continue
    for path in "$test_dir/sudoers/ansible" "$test_dir/home/.ssh/authorized_keys"; do
      if [[ -d "$path" && ! -L "$path" ]]; then rmdir -- "$path"; else rm -f -- "$path"; fi
    done
    rm -f -- "$test_dir/changes" "$test_dir/sudoers/target" \
      "$test_dir/home/.ssh/"{target,authorized_keys2} \
      "$test_dir/sudoers"/.ansible-bootstrap.* "$test_dir/home/.ssh"/.authorized-keys.*
    for path in "$test_dir/home/.ssh" "$test_dir/home" "$test_dir/sudoers" "$test_dir"; do
      if [[ -d "$path" ]]; then rmdir -- "$path"; fi
    done
  done
  rm -f -- "$work"/{controller,other,options,multiple,malformed}.pub
  rmdir -- "$work"
}
trap cleanup EXIT

make_public_fixture() {
  # An SSH public wire-format fixture with 32 synthetic bytes. No private key.
  printf 'ssh-ed25519 '
  {
    printf '\000\000\000\013ssh-ed25519\000\000\000\040'
    printf '%032d' "$1"
  } | base64 -w 0
  printf ' fixture\n'
}

key="$work/controller.pub"
other="$work/other.pub"
make_public_fixture 0 > "$key"
make_public_fixture 1 > "$other"
approved=$(ssh-keygen -lf "$key" -E sha256 | awk '{print $2}')

expect_rejection() {
  local scenario=$1 output
  shift
  if output=$(approved_public_key "$@" 2>/dev/null) || [[ -n "$output" ]]; then
    printf 'Unexpected acceptance: %s\n' "$scenario" >&2
    exit 1
  fi
  printf 'PASS %s\n' "$scenario"
}

expected_public=$(awk '{print $1, $2}' "$key")
test "$(approved_public_key "$key" "$approved")" = "$expected_public"
printf 'PASS explicitly approved public key and canonical output\n'

expect_rejection 'missing explicit fingerprint' "$key" ''
expect_rejection 'malformed fingerprint' "$key" 'SHA256:bogus'
expect_rejection 'missing runtime key' "$work/missing.pub" "$approved"
expect_rejection 'unapproved controller key' "$other" "$approved"

printf 'command="echo unsafe" %s\n' "$expected_public" > "$work/options.pub"
cat "$key" "$other" > "$work/multiple.pub"
printf 'ssh-ed25519 broken\n' > "$work/malformed.pub"
expect_rejection 'authorized_keys options' "$work/options.pub" "$approved"
expect_rejection 'multiple keys' "$work/multiple.pub" "$approved"
expect_rejection 'malformed key' "$work/malformed.pub" "$approved"

sudo_rule='ansible ALL=(ALL) NOPASSWD:ALL'
restrictive_rule='ansible ALL=(root) /usr/bin/true'

# Exercise main with real fixture contents and stubbed guest metadata and
# privilege operations. Windows does not provide the guest's Linux UID/mode model.
setup_case() {
  case_dir=$(mktemp -d "$work/case.XXXXXXXX")
  ANSIBLE_HOME="$case_dir/home"
  SUDOERS_FILE="$case_dir/sudoers/ansible"
  PUBLIC_KEY_SOURCE=$key
  DR_LAB_CONTROLLER_KEY_FINGERPRINT=$approved
  ssh="$ANSIBLE_HOME/.ssh"
  auth="$ssh/authorized_keys"
  changes="$case_dir/changes"
  home_info='1001 750'
  ssh_info='1001:1001:700'
  auth_info='1001:1001:600'
  policy_info='0:0:440'
  user_present=false
  visudo_valid=true
  key_publication_ok=true
  command mkdir -- "$case_dir/sudoers"
  : > "$changes"
}

existing_ssh() {
  user_present=true
  command mkdir -p -- "$ssh"
  printf '%s fixture-comment\n' "$expected_public" > "$auth"
}

getent() {
  "$user_present" || return 2
  printf 'ansible:x:1001:1001::%s:/bin/bash\n' "$ANSIBLE_HOME"
}

stat() {
  case "$4" in
    "$ANSIBLE_HOME") printf '%s\n' "$home_info" ;;
    "$ssh") printf '%s\n' "$ssh_info" ;;
    "$auth") printf '%s\n' "$auth_info" ;;
    "$SUDOERS_FILE") printf '%s\n' "$policy_info" ;;
    "$case_dir/sudoers") printf '%s\n' '0 0 755' ;;
    *) return 1 ;;
  esac
}

record_change() {
  printf '%s\n' "$1" >> "$changes"
}

useradd() {
  record_change useradd
  command mkdir -- "$ANSIBLE_HOME"
}

id() {
  printf '1001\n'
}

chown() {
  record_change "chown $1"
}

chmod() {
  record_change "chmod $1"
}

mkdir() {
  if [[ "$#" == 4 && "$1" == -m && "$2" == 0700 && "$3" == -- && "$4" == "$ssh" ]]; then
    record_change 'mkdir 0700'
    command mkdir -- "$4"
  else
    return 1
  fi
}

visudo() {
  record_change visudo
  [[ "$1" == -qcf ]] && grep -Fxq -- "$sudo_rule" "$2" && "$visudo_valid"
}

ln() {
  case "$4" in
    "$auth") record_change publish-key; "$key_publication_ok" || return 1 ;;
    "$SUDOERS_FILE") record_change publish-sudoers ;;
    *) return 1 ;;
  esac
  command ln "$@"
}

expect_main_failure() {
  local scenario=$1 diagnostic=$2 output
  if output=$(main 2>&1) || [[ "$output" != *"$diagnostic"* ]]; then
    printf 'Unexpected bootstrap result: %s\n' "$scenario" >&2
    exit 1
  fi
}

expect_preflight_failure() {
  expect_main_failure "$@"
  test ! -s "$changes"
  printf 'PASS %s\n' "$1"
}

setup_case
main >/dev/null
test "$(cat "$auth")" = "$expected_public"
test "$(cat "$SUDOERS_FILE")" = "$sudo_rule"
test "$(cat "$changes")" = "$(printf '%s\n' \
  'chown 0:0' 'chmod 0440' visudo useradd 'mkdir 0700' 'chown 1001:1001' \
  'chown 1001:1001' 'chmod 0600' publish-key publish-sudoers)"
printf 'PASS fresh installation validates policy and publishes sudoers last\n'

setup_case
existing_ssh
printf '%s\n' "$sudo_rule" > "$SUDOERS_FILE"
main >/dev/null
test ! -s "$changes"
test "$(cat "$auth")" = "$expected_public fixture-comment"
test "$(cat "$SUDOERS_FILE")" = "$sudo_rule"
printf 'PASS existing matching authorized_keys and sudoers policy are preserved\n'

setup_case
existing_ssh
main >/dev/null
test "$(cat "$auth")" = "$expected_public fixture-comment"
test "$(cat "$SUDOERS_FILE")" = "$sudo_rule"
if grep -Eq 'useradd|publish-key|chown 1001' "$changes"; then exit 1; fi
printf 'PASS missing policy is installed after matching SSH authorization\n'

setup_case
existing_ssh
printf '%s\n' "$restrictive_rule" > "$SUDOERS_FILE"
expect_preflight_failure 'restrictive sudoers policy preserved' 'policy differs'
test "$(cat "$SUDOERS_FILE")" = "$restrictive_rule"

for policy_info_fixture in '0:0:664' '1001:0:440' '0:1001:440'; do
  setup_case
  existing_ssh
  printf '%s\n' "$sudo_rule" > "$SUDOERS_FILE"
  policy_info=$policy_info_fixture
  expect_preflight_failure "sudoers metadata rejected ($policy_info_fixture)" 'regular root:root file with mode 0440'
  test "$(cat "$SUDOERS_FILE")" = "$sudo_rule"
done

setup_case
existing_ssh
command mkdir -- "$SUDOERS_FILE"
expect_preflight_failure 'sudoers directory in place of a policy file rejected' 'regular root:root file'

setup_case
existing_ssh
printf '%s\n' "$sudo_rule" > "$case_dir/sudoers/target"
if MSYS=winsymlinks:nativestrict command ln -s target "$SUDOERS_FILE" 2>/dev/null && [[ -L "$SUDOERS_FILE" ]]; then
  expect_preflight_failure 'symlinked sudoers policy rejected' 'regular root:root file'
else
  printf 'SKIP native sudoers symlink unavailable on this host\n'
fi

for auth_info_fixture in '1001:1001:644' '0:1001:600' '1001:0:600'; do
  setup_case
  existing_ssh
  auth_info=$auth_info_fixture
  expect_preflight_failure "authorized_keys metadata rejected ($auth_info_fixture)" 'mode 0600'
  test "$(cat "$auth")" = "$expected_public fixture-comment"
  test ! -e "$SUDOERS_FILE"
done

for ssh_info_fixture in '1001:1001:770' '0:1001:700' '1001:0:700'; do
  setup_case
  existing_ssh
  ssh_info=$ssh_info_fixture
  expect_preflight_failure ".ssh metadata rejected ($ssh_info_fixture)" 'mode 0700'
done

setup_case
existing_ssh
command mv -- "$auth" "$ssh/target"
if MSYS=winsymlinks:nativestrict command ln -s target "$auth" 2>/dev/null && [[ -L "$auth" ]]; then
  expect_preflight_failure 'symlinked authorized_keys rejected' 'mode 0600'
else
  printf 'SKIP native authorized_keys symlink unavailable on this host\n'
fi

setup_case
existing_ssh
command rm -- "$auth"
command mkdir -- "$auth"
expect_preflight_failure 'non-regular authorized_keys rejected' 'mode 0600'

setup_case
existing_ssh
cat "$other" >> "$auth"
expect_preflight_failure 'additional authorized_keys identity rejected' 'only the approved bare public key'

setup_case
existing_ssh
cat "$other" > "$auth"
expect_preflight_failure 'different authorized_keys identity rejected' 'only the approved bare public key'

setup_case
existing_ssh
cat "$other" > "$ssh/authorized_keys2"
expect_preflight_failure 'alternate authorization file rejected' 'authorized_keys2 exists'

setup_case
DR_LAB_CONTROLLER_KEY_FINGERPRINT=
expect_preflight_failure 'missing fingerprint causes no account or policy changes' 'Set DR_LAB_CONTROLLER_KEY_FINGERPRINT'
test ! -e "$ANSIBLE_HOME"
test ! -e "$SUDOERS_FILE"

setup_case
PUBLIC_KEY_SOURCE=$other
expect_preflight_failure 'mismatched bootstrap key causes no account or policy changes' 'does not match'
test ! -e "$ANSIBLE_HOME"
test ! -e "$SUDOERS_FILE"

setup_case
visudo_valid=false
expect_main_failure 'visudo rejection' 'failed validation'
test ! -e "$ANSIBLE_HOME"
test ! -e "$SUDOERS_FILE"
printf 'PASS failed visudo validation creates no user or policy\n'

setup_case
key_publication_ok=false
expect_main_failure 'authorization publication failure' 'Could not publish Ansible authorized_keys'
test ! -e "$auth"
test ! -e "$SUDOERS_FILE"
printf 'PASS authorization publication failure cannot install sudoers\n'
