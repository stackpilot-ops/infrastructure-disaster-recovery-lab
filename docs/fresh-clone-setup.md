# Fresh-clone setup

**Complete clean-clone rehearsal is NOT YET VERIFIED.** This procedure is
for a disposable lab after separate infrastructure approval. Use a host
without the live lab’s VirtualBox VM names and host-only addresses. The
verified lab used Ubuntu 22.04 guests, PostgreSQL 14, controller Python
3.12.16, and Ansible Core 2.21.6. The standalone monitor and retention
tool support Ubuntu’s system Python 3.10. The exact Vagrant box build,
VirtualBox version, and installed collection version were not recorded.
Record them in the next rehearsal.

## Boot and approve the controller identity

Run on Windows from the root of the reviewed clone. Boot the controller
first. Read the fingerprint through the trusted Vagrant console for that
controller. The remote command derives a public key and pipes it to the
fingerprint command. Its output contains no private key.

~~~powershell
Set-Location Vagrant
vagrant up ansible
if ($LASTEXITCODE -ne 0) { throw 'Controller provisioning failed' }

$controllerOutput = vagrant ssh ansible -c 'ssh-keygen -y -f /home/vagrant/.ssh/ansible_ed25519 </dev/null | ssh-keygen -l -E sha256 -f -'
if ($LASTEXITCODE -ne 0) { throw 'Cannot read the trusted controller fingerprint' }
$fingerprints = [regex]::Matches(($controllerOutput -join "`n"), '(?m)^256[ \t]+(SHA256:[A-Za-z0-9+/]{43})[ \t]+')
if ($fingerprints.Count -ne 1) { throw 'Expected one controller fingerprint' }
$env:DR_LAB_CONTROLLER_KEY_FINGERPRINT = $fingerprints[0].Groups[1].Value

try {
    vagrant up web1 web2 db1
    if ($LASTEXITCODE -ne 0) { throw 'Managed-node provisioning failed' }
} finally {
    Remove-Item Env:DR_LAB_CONTROLLER_KEY_FINGERPRINT
}
Set-Location ..
~~~

The prefix `SHA256:` is part of the approved value. The managed-node
provisioner reads `Vagrant/keys/controller-bootstrap.pub` and compares it
with the supplied fingerprint before creating the account or its sudoers
entry. It rejects missing, malformed, symlinked, or mismatched public keys.
Obtain the expected fingerprint from the controller console each time.
The shared exchange file is the public key being checked.

### Existing lab compatibility

Existing running guests use their installed credentials. A later approved
reprovision needs the new export and an explicitly approved fingerprint.
If the export is missing, reprovision the **controller only** first in
that approved session. The controller reuses its existing guest-local
Ed25519 private key and derives a fresh public export from it. It refuses
an orphaned public file in the guest’s identity path. A managed node
preserves matching SSH authorization and sudoers files after checking
ownership and modes. The `.ssh` directory must be mode `0700` and
`authorized_keys` must be mode `0600`. Both must be owned by the Ansible
account and its primary group. The file must contain only the approved
bare key. An alternate `authorized_keys2` also stops provisioning.
`/etc/sudoers.d/ansible` must be a regular `root:root` file with mode
`0440` and an exact match to the lab policy if it already exists. Review
custom permissions, identities, or sudo rules as a separate migration.
If the policy is absent, bootstrap validates the new rule and publishes it
only after SSH authorization is ready. If installation fails after account
creation, inspect the new account and authorization files before retrying.
The current bootstrap ignores the old tracked public key path. Earlier Git
commits can still contain that public key.

## Stage the reviewed Ansible tree

Use a reviewed commit that contains the complete Ansible tree. Run this
on Windows from the clone root. Git archives only the committed Ansible
subtree. An ignored Vault file or other untracked local file is outside
that archive.

~~~powershell
$archive = 'Vagrant/.local-stage/ansible-source.tar'
if (Test-Path -LiteralPath $archive) { throw 'Staged archive already exists' }
New-Item -ItemType Directory -Path 'Vagrant/.local-stage' -Force | Out-Null
git archive --format=tar "--output=$archive" HEAD:Ansible
if ($LASTEXITCODE -ne 0) { throw 'The reviewed commit must contain the Ansible tree' }
Get-FileHash -Algorithm SHA256 -LiteralPath $archive
Set-Location Vagrant
vagrant ssh ansible
~~~

In the controller shell, compare the digest below with the Windows
result before extracting. Run the staging block as `vagrant`.

~~~bash
sha256sum /vagrant/.local-stage/ansible-source.tar
~~~

~~~bash
(
  set -eu
  umask 077
  archive=/vagrant/.local-stage/ansible-source.tar
  dest="$HOME/dr-lab-ansible"
  test -f "$archive"
  test ! -L "$archive"
  mkdir -m 0700 -- "$dest"
  tar -xf "$archive" -C "$dest" --no-same-owner --no-same-permissions
  test -f "$dest/site.yml"
  test ! -e "$dest/group_vars/database/vault.yml"
)
~~~

The block refuses an existing destination. For maintenance, review the
phase-specific file lists in the backup and monitoring runbooks and
preserve guest-only changes. `Ansible/sync.sh` is retired because it
replaced a working directory recursively.

## Prepare the controller Python and Ansible environment

Provide a trusted Python 3.12 interpreter in the controller. The block
below is a proposed build path for the recorded 3.12.16 version on Jammy.
It checks the upstream archive digest and installs to a user-owned prefix.
The controller retains its Ubuntu system Python for the standalone tools.
[Upstream Python release and checksum](https://www.python.org/downloads/release/python-31216/) ·
[Ansible Core 2.21.6 release](https://pypi.org/project/ansible-core/2.21.6/)

~~~bash
(
  set -eu
  umask 077
  prefix="$HOME/.local/python-3.12.16"
  venv="$HOME/.venvs/dr-ansible"
  test ! -e "$prefix"
  test ! -L "$prefix"
  test ! -e "$venv"
  test ! -L "$venv"

  sudo apt-get update
  sudo apt-get install -y build-essential ca-certificates curl xz-utils \
    libssl-dev zlib1g-dev libffi-dev libbz2-dev libreadline-dev libsqlite3-dev \
    liblzma-dev libgdbm-dev libncurses-dev uuid-dev

  build_dir=$(mktemp -d "$HOME/.dr-python-build.XXXXXXXX")
  cd "$build_dir"
  curl --fail --silent --show-error --location \
    https://www.python.org/ftp/python/3.12.16/Python-3.12.16.tar.xz \
    -o Python-3.12.16.tar.xz
  printf '%s  %s\n' \
    b5796915dc45ff745cfb4e990a7e7c93d6f546328a102ce31448d69ebc37575c \
    Python-3.12.16.tar.xz | sha256sum --check -
  tar -xf Python-3.12.16.tar.xz
  cd Python-3.12.16
  ./configure --prefix="$prefix" --with-ensurepip=install
  make -j2
  make altinstall

  mkdir -p "$HOME/.venvs"
  "$prefix/bin/python3.12" -m venv "$venv"
  "$venv/bin/python" -m pip install 'ansible-core==2.21.6'
  "$venv/bin/ansible-galaxy" collection install -r "$HOME/dr-lab-ansible/requirements.yml"
  "$venv/bin/python" --version
  "$venv/bin/ansible" --version
  "$venv/bin/ansible-galaxy" collection list community.postgresql
)
~~~

Keep the venv, the private controller project, and the collections under
the control of the trusted lab administrator. The scheduled backup unit
uses them as root. The bootstrap package from Ubuntu is not the
interpreter or Ansible executable selected for that unit.

## Create the Vault and verify source

Create the encrypted Vault directly in the controller-private tree. Enter
the unique database password in the editor only. The repository example
contains the variable name `vault_dr_demo_password` with an empty value.
Keep the Vault file and its password outside the shared source tree.

~~~bash
cd "$HOME/dr-lab-ansible"
umask 077
source "$HOME/.venvs/dr-ansible/bin/activate"
ansible-vault create group_vars/database/vault.yml
~~~

Use the [Phase 5 credential procedure](phase-5-automated-backups.md#configure-and-check-controller-credentials)
to compare db1’s public host-key fingerprint through a trusted console
and install the pin and backup Vault password under `/etc/dr-demo` as
root-only files. The db1 host-key fingerprint is distinct from the
controller user-key fingerprint. Keep password input out of shell
history and screenshots.

Run these checks from the private Ansible tree. They do not contact
managed nodes. Ansible check mode on a fresh database can reach the
schema task before the predicted database creation has actually occurred.

~~~bash
(
  set -eu
  cd "$HOME/dr-lab-ansible"
  source "$HOME/.venvs/dr-ansible/bin/activate"
  /usr/bin/python3 -B -m unittest discover -s tests -v
  ansible-inventory --graph --ask-vault-pass
  for playbook in site.yml playbooks/backup.yml playbooks/restore.yml playbooks/drill-preflight.yml; do
    ansible-playbook --syntax-check --ask-vault-pass "$playbook"
  done
)
~~~

## Deploy and validate with separate approvals

1. Once approved to change the disposable lab, run
   `ansible-playbook site.yml --ask-vault-pass` from the private working
   copy with the venv active. It configures PostgreSQL and the APIs and
   installs the backup units dormant on a fresh controller. Check both API
   health endpoints. Any synthetic write requires approval.
2. After approval to run the backup service, follow the [one-shot backup
   and verification procedure](phase-5-automated-backups.md#install-dormant-units-and-test-one-service-run)
   with its timer inactive. Inspect its journal, manifest, ownership and
   checksum. Enable the 15-minute timer only after separate activation approval.
3. After approval to install monitoring, start with [staging the monitoring
   files](backup-retention-and-monitoring.md#stage-and-review-only-the-monitoring-files)
   as `vagrant` on the controller. Compare the printed digests with the
   reviewed source. In the **same controller shell**, where `$phase9_stage`
   is set, follow [installing the reviewed files](backup-retention-and-monitoring.md#install-the-reviewed-files).
   Obtain approval for the [manual service test](backup-retention-and-monitoring.md#test-the-installed-service-with-its-timer-disabled)
   with the monitoring timer disabled. Enable the independent five-minute
   timer only after separate activation approval. Verify the first scheduled
   result in the journal.
4. Obtain separate approval for an isolated restore and for the retention
   dry-run. Use a fresh restore target and keep synthetic evidence separate
   from production recovery metrics.
   [Recovery runbook](recovery-runbook.md) · [Retention dry-run](backup-retention-and-monitoring.md#selective-synchronization-and-first-dry-run)
