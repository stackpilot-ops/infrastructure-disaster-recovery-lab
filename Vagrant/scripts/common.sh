#!/bin/bash
set -e

apt update

apt install -y \
  curl \
  wget \
  vim \
  htop