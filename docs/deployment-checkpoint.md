# Disaster Recovery Lab deployment checkpoint

This is a historical checkpoint from before the DR database was deployed.
At that point the operator reported PostgreSQL 14/main on port 5432,
listening on localhost. The existing devops database was owned by devops_user
and dr_demo did not yet exist. For the latest live results, see the
[README evidence table](../README.md#evidence). For a new lab, follow the
[fresh-clone setup](fresh-clone-setup.md).

## Validation completed

- The control VM has Python 3.12.16 and Ansible Core 2.21.6 in
  `/home/vagrant/.venvs/dr-ansible`. The private working copy is
  `/home/vagrant/dr-lab-ansible`. The config loaded and the inventory graph passed.
- The operator reported that syntax checks passed for `site.yml`,
  `playbooks/backup.yml`, `playbooks/restore.yml`, and
  `playbooks/drill-preflight.yml` before the Windows source fixes below.
- A later check-mode run reached the schema task and failed because `dr_demo`
  did not exist. The role orders database creation before the schema task.
  Check mode predicts the create without creating the database, so the schema
  task cannot connect on a fresh cluster.
- The operator's follow-up read-only query listed `devops`, `postgres`,
  `template0`, and `template1`.

## Windows source fixes

The backup service uses the dedicated Ansible executable and resolves its
working directory, config, inventory, and backup playbook from the private
Linux copy. The config makes the control user's collection directory available
to the root-run service. The service requires a nonempty Vault password file
at `/etc/dr-demo/backup-vault-password`, expected to be owned by `root:root`
with mode `0600`.

The site play excludes GitLab. The backup playbook fixes the archive timestamp
for the duration of a run. The restore playbook restores under the application
role in a single transaction. The [historical selective sync below](#selective-source-sync-and-syntax-validation)
records the maintenance procedure from this checkpoint. Its standalone
post-fix syntax results were unconfirmed at the time. Later live backup,
restore, monitoring, and dry-run results appear in the README.

## PostgreSQL safety fix

The DR database and its objects are owned by the dedicated login
`dr_demo_app`. The API uses its SCRAM password. Backup and restore connect
locally as the PostgreSQL administrator and use `SET ROLE` through the
client tools' `--role` option for the dump and object restore.
Deployment and restore explicitly grant `USAGE` and `CREATE` on
`dr_demo.public` to `dr_demo_app`. This covers a hardened `template1`
that revoked those privileges from `PUBLIC`. The grant is confined to
`dr_demo`; the schema owner and template database are unchanged.

The database role checks for an active interface with `192.168.56.11`,
a running PostgreSQL 14/main cluster on port 5432, and the active
`/etc/postgresql/14/main/postgresql.conf` and
`/etc/postgresql/14/main/pg_hba.conf` paths. The listener keeps `localhost`.
The first HBA rules allow SCRAM for the DR pair from `192.168.56.9/32` and
`192.168.56.10/32`. They reject other TCP use of the DR database or login.
Unrelated database and login pairs follow the existing HBA rules. Review
those rules for broad non-loopback grants before enabling the private
listener because those grants may become reachable on the new address.

The first listener change requires a restart of `postgresql@14-main`.
Every database on that cluster, including `devops`, will briefly lose
connections. Schedule that restart with the existing database users.
An HBA-only change triggers a reload. Ansible saves a copy of each edited
configuration file alongside the original before writing it.

## Selective source sync and syntax validation

Run these commands as `vagrant` on the control VM when ready to transfer the
reviewed source. This list assumes the preceding PostgreSQL changes were
already synced. Review guest-only differences first. The script saves guest
originals in a private directory and moves the obsolete example out of
`group_vars`.

~~~bash
(
  set -eu
  umask 077
  cd /home/vagrant/dr-lab-ansible
  shared=/home/vagrant/ansible
  files=(
    examples/vault.example.yml
    playbooks/restore.yml
    roles/db/tasks/main.yml
    roles/web/filter_plugins/systemd_env.py
    roles/web/tasks/main.yml
    roles/web/templates/dr-demo.env.j2
    tests/test_systemd_env.py
  )
  old_example=group_vars/database/vault.example.yml
  for file in "${files[@]}"; do
    test ! -L "$file" && test -f "$shared/$file" || exit 1
    if [ -e "$file" ]; then test -f "$file" || exit 1; fi
  done
  test ! -L "$old_example"
  if [ -e "$old_example" ]; then test -f "$old_example"; fi
  previous=$(mktemp -d "$HOME/dr-lab-source.XXXXXXXX")
  for file in "${files[@]}"; do
    if [ -f "$file" ]; then cp --parents -p -- "$file" "$previous/"; fi
  done
  for file in "${files[@]}"; do
    install -D -m 0600 -- "$shared/$file" "$file"
  done
  if [ -f "$old_example" ]; then
    mkdir -p -- "$previous/group_vars/database"
    mv -- "$old_example" "$previous/$old_example"
  fi
  printf 'Previous copies saved in %s\n' "$previous"
)
~~~

For an existing private copy, update `vault_dr_demo_password` in the encrypted
file only when needed. Use a unique password for the PostgreSQL login
`dr_demo_app`. Open the encrypted file interactively and preserve every
existing entry and value. Enter the new value only in the Vault editor.

~~~bash
cd /home/vagrant/dr-lab-ansible
source /home/vagrant/.venvs/dr-ansible/bin/activate
ansible-vault edit group_vars/database/vault.yml
~~~

For a private copy without an existing Vault file, use
`ansible-vault create group_vars/database/vault.yml` and add the same key.
The example at `examples/vault.example.yml` lists the key with an empty
value outside Ansible's auto-loaded variable directories. The sync excludes
`vault.yml` and password files. An existing Vault with the key already
present needs no edit.

From the private working copy with the same virtual environment active,
run syntax checks. These commands contact no managed hosts.

~~~bash
(
  set -eu
  python -B tests/test_systemd_env.py
  ansible-inventory --graph --ask-vault-pass
  for playbook in site.yml playbooks/backup.yml playbooks/restore.yml playbooks/drill-preflight.yml; do
    ansible-playbook --syntax-check --ask-vault-pass "$playbook"
  done
)
~~~
