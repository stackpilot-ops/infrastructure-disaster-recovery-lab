#!/usr/bin/env bash

printf '%s\n' \
  'This legacy sync helper has been retired.' \
  'Stage the reviewed Git-tracked source in a new private controller directory. See docs/fresh-clone-setup.md.' >&2
exit 1
