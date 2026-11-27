# Phase 5 automated backups

Run these commands on the Ansible controller only after approving the
infrastructure work. The role installs the service and timer without
activating either unit on a fresh installation.

## Selective source sync

Review any guest-only changes first. This copies five Ansible files and
saves the previous versions in a private directory.

~~~bash
(
  set -eu
  umask 077
  cd /home/vagrant/dr-lab-ansible
  shared=/home/vagrant/ansible
  files=(
    group_vars/all.yml
    playbooks/backup.yml
    roles/backup_controller/tasks/main.yml
    roles/backup_controller/templates/dr-demo-backup.service.j2
    roles/backup_controller/templates/dr-demo-backup.timer.j2
  )
  for file in "${files[@]}"; do
    test -f "$file" && test ! -L "$file" && test -f "$shared/$file" || exit 1
  done
  previous=$(mktemp -d "$HOME/dr-lab-backup-source.XXXXXXXX")
  cp --parents -p -- "${files[@]}" "$previous/"
  for file in "${files[@]}"; do
    install -m 0600 -- "$shared/$file" "$file"
  done
  printf 'Previous copies saved in %s\n' "$previous"
)
~~~

## Configure and check controller credentials

From a trusted db1 console, obtain the public host key and its fingerprint
with the commands below. Transfer only the public key to the controller as
$HOME/db1-host-ed25519.pub. It must contain one OpenSSH public key.

~~~bash
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
cat /etc/ssh/ssh_host_ed25519_key.pub
~~~

On the controller, compare the displayed fingerprint to the one from db1
before installing the pinned key. The two private files under /etc/dr-demo
are created without replacing existing copies. Enter the Vault password only
at the hidden terminal prompt.

~~~bash
(
  set -eu
  ssh-keygen -lf "$HOME/db1-host-ed25519.pub"
  read -r -p 'Does the fingerprint match the trusted db1 console? Type yes: ' confirmed
  test "$confirmed" = yes
  sudo install -d -o root -g root -m 0700 /etc/dr-demo
  pinned_key=$(awk 'NR == 1 && $1 == "ssh-ed25519" && NF >= 2 {
         print "192.168.56.11", $1, $2
         valid = 1
       }
       END { if (NR != 1 || !valid) exit 1 }' "$HOME/db1-host-ed25519.pub")
  printf '%s\n' "$pinned_key" |
    sudo bash -c 'set -euC; umask 077; cat > /etc/dr-demo/backup-known-hosts'

  sudo bash -c '
    set +x
    set -eu
    umask 077
    tmp=$(mktemp /etc/dr-demo/.backup-vault-password.XXXXXXXX)
    trap "rm -f -- \"$tmp\"" EXIT
    IFS= read -r -s -p "Ansible Vault password: " password </dev/tty
    printf "\n" >/dev/tty
    test -n "$password"
    printf "%s\n" "$password" >"$tmp"
    unset password
    chown root:root "$tmp"
    chmod 0600 "$tmp"
    ln -T -- "$tmp" /etc/dr-demo/backup-vault-password
  '
  sudo stat -c '%U:%G %a %n' /etc/dr-demo/{backup-vault-password,backup-known-hosts}
)
~~~

Verify the service identity, SSH key and effective root-run Ansible config.
The trusted lab administrator must control the working copy, virtualenv,
and collection directories because the unit executes Ansible as root.

~~~bash
(
  set -eu
  cd /home/vagrant/dr-lab-ansible
  sudo -H env ANSIBLE_CONFIG="$PWD/ansible.cfg" ANSIBLE_HOST_KEY_CHECKING=True \
    /home/vagrant/.venvs/dr-ansible/bin/ansible --version
  sudo -H env ANSIBLE_CONFIG="$PWD/ansible.cfg" ANSIBLE_HOST_KEY_CHECKING=True \
    /home/vagrant/.venvs/dr-ansible/bin/ansible-config dump --only-changed
  sudo -H ssh -F /dev/null -o BatchMode=yes -o IdentitiesOnly=yes \
    -o IdentityAgent=none -o PreferredAuthentications=publickey \
    -o ControlMaster=no -o StrictHostKeyChecking=yes -o UpdateHostKeys=no \
    -o UserKnownHostsFile=/etc/dr-demo/backup-known-hosts \
    -o GlobalKnownHostsFile=/dev/null -o HostKeyAlgorithms=ssh-ed25519 \
    -i /home/vagrant/.ssh/ansible_ed25519 ansible@192.168.56.11 true
)
~~~

## Install dormant units and test one service run

Use the localhost limit. The controller role also ensures that the
db1 staging directory exists through its delegated task.

~~~bash
(
  set -eu
  cd /home/vagrant/dr-lab-ansible
  source /home/vagrant/.venvs/dr-ansible/bin/activate
  ansible-playbook site.yml --syntax-check --ask-vault-pass
  ansible-playbook playbooks/backup.yml --syntax-check --ask-vault-pass
  ansible-playbook site.yml --limit localhost --ask-vault-pass
  sudo systemd-analyze verify /etc/systemd/system/dr-demo-backup.{service,timer}
)
~~~

The test requires one new archive, a matching manifest and checksum, and
private ownership and modes. The existing manual backup cannot satisfy it.

~~~bash
(
  set -eu
  test "$(systemctl is-enabled dr-demo-backup.timer || true)" = disabled
  if systemctl is-active --quiet dr-demo-backup.timer; then exit 1; fi
  started=$(date --iso-8601=ns)
  sudo systemctl start dr-demo-backup.service || {
    sudo journalctl -u dr-demo-backup.service --since "$started" --no-pager
    exit 1
  }
  sudo journalctl -u dr-demo-backup.service --since "$started" --no-pager
  test "$(systemctl show -p Result --value dr-demo-backup.service)" = success

  cd /var/lib/dr-demo/backups/db1
  mapfile -t archives < <(
    find . -maxdepth 1 -type f -name 'dr_demo-db1-*.dump' -newermt "$started"
  )
  test "${#archives[@]}" -eq 1
  archive=${archives[0]#./}
  manifest=$archive.manifest
  test -s "$archive" && test -s "$manifest" || exit 1
  grep -Fxq "archive=$archive" "$manifest"
  expected=$(sed -n 's/^sha256=//p' "$manifest")
  [[ "$expected" =~ ^[0-9a-f]{64}$ ]]
  printf '%s  %s\n' "$expected" "$archive" | sha256sum --check -
  for file in "$archive" "$manifest"; do
    test "$(stat -c '%U:%G %a' "$file")" = 'vagrant:vagrant 600'
    stat -c '%U:%G %a %s %n' "$file"
  done
)
~~~

## Enable recurrence after the test passes

Confirm the journal shows failed=0 and unreachable=0 before enabling.

~~~bash
sudo systemctl enable --now dr-demo-backup.timer
systemctl list-timers --all dr-demo-backup.timer
sudo journalctl -u dr-demo-backup.service -n 50 --no-pager
~~~

After the first scheduled run, verify its new archive and manifest with the
same checksum check. Use the systemd service for future on-demand runs so
systemd can serialize them with scheduled activations. Monitor disk space.
A controller crash, timeout, or loss of SSH can leave a private work
directory or a published archive without a manifest. Investigate those
artifacts before removing them. No retention deletion is configured.
