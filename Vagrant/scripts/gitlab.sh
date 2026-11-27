#!/usr/bin/env bash

set -euo pipefail

GITLAB_IP="192.168.56.20"
GITLAB_URL="http://${GITLAB_IP}"

echo "GitLab prerequisites telepitese..."

apt-get update

DEBIAN_FRONTEND=noninteractive apt-get install -y \
  curl \
  openssh-server \
  ca-certificates \
  tzdata \
  perl

systemctl enable --now ssh

if ! command -v gitlab-ctl >/dev/null 2>&1; then
  echo "GitLab repository hozzaadasa..."

  curl --fail --location \
    "https://packages.gitlab.com/install/repositories/gitlab/gitlab-ce/script.deb.sh" \
    --output /tmp/gitlab_repository.sh

  bash /tmp/gitlab_repository.sh

  echo "GitLab CE telepitese..."

  EXTERNAL_URL="${GITLAB_URL}" \
    DEBIAN_FRONTEND=noninteractive \
    apt-get install -y gitlab-ce
else
  echo "GitLab mar telepitve van."
fi

echo "GitLab konfiguracio alkalmazasa..."

gitlab-ctl reconfigure

echo "GitLab allapot:"
gitlab-ctl status