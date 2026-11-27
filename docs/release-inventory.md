# Proposed GitHub release inventory

The release requires separate approval. Use an explicit source list and
review the staged file names and diffs before committing or pushing.

## Proposed public source

| Path | Scope |
|---|---|
| `.gitattributes`, `.gitignore`, `README.md` | Repository metadata and portfolio overview. |
| `Vagrant/Vagrantfile`, `Vagrant/scripts/*.sh`, `Vagrant/tests/test-ssh-bootstrap.sh` | VM definitions, provisioning scripts, and synthetic bootstrap checks. |
| `Ansible/ansible.cfg`, `Ansible/inventory.ini`, `Ansible/requirements.yml`, `Ansible/site.yml`, `Ansible/sync.sh` | Configuration, topology, dependency declaration, entry point, and legacy helper retirement notice. |
| `Ansible/examples/vault.example.yml` | Empty placeholder for the live Vault variable. |
| `Ansible/group_vars/all.yml`, `Ansible/group_vars/database/vars.yml`, `Ansible/group_vars/web.yml`, `Ansible/host_vars/web1.yml`, `Ansible/host_vars/web2.yml` | Reviewed nonsecret variables. |
| `Ansible/playbooks/`, `Ansible/roles/`, `Ansible/systemd/`, `Ansible/tools/`, `Ansible/tests/` | Reviewed playbooks, roles, monitor units, utilities, and tests. Inspect individual files before staging. |
| `docs/*.md` | Reviewed architecture, runbooks, audit and evidence summaries. Phase 6 reported results are distinct from original raw output. |

### Retired bootstrap key

`Vagrant/keys/ansible_ed25519.pub` is absent from both portfolio snapshots.
References to the retired key concern earlier development history.
Managed-node provisioning uses a runtime public-key export and a
separately approved fingerprint.

### Private runtime inventory

Exclude `Vagrant/.vagrant/`, `Vagrant/keys/`, `.local-stage/`,
`.local-secrets/`, `.ssh/`, `.aws/`, Vault files and backups, private identity
files, host-specific Ansible state, dumps and manifests, raw journals,
and `private-evidence/` or `diagnostics-private/` exports. Python bytecode
and test caches are generated artifacts. Keep production data and local
runtime artifacts outside the reviewed source.

### Evidence for possible public use

Publish the topology diagram and reviewed Markdown summaries. Publish
actual screenshots or terminal excerpts only after redaction review.
Suggested captures are the two timers with the successful monitor
summary, the isolated restore recap and read-only validation, and the
retention summary with `19/19`, the protected pair, and the expected
minimum shortfall. Keep credentials, key material, archive contents,
raw logs, personal device details, and unrelated data out of captures.
Avoid claiming measured production RTO or RPO.

## Controlled release sequence

First obtain approval to prepare a private candidate revision containing
the reviewed sources. Inspect the working tree and Git history for
secrets, verify the retired key is absent, and confirm generated files
are ignored. Review the exact staged paths and diff before an approved
candidate commit. Then obtain infrastructure approval to rehearse a clone
of that private revision and record the results. After review, obtain
separate approval for any release commit, push, or visibility change.
Decide on licensing before describing the project as open source.
