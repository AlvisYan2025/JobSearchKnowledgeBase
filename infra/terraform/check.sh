#!/bin/sh
# Checks all Terraform code: formatting, validity, and the tests next to each module
# and environment. The tests run against mocked providers, so this needs no AWS
# account, no credentials, and talks to nothing but the Terraform registry (to
# download the providers on first use).
#
#   make infra-check        # runs this in the official Terraform container
#   infra/terraform/check.sh  # if Terraform is installed

set -eu
cd "$(dirname "$0")"

export TF_IN_AUTOMATION=1
# Download each provider once, not once per directory.
export TF_PLUGIN_CACHE_DIR="${TF_PLUGIN_CACHE_DIR:-${TMPDIR:-/tmp}/jobkb-terraform-plugins}"
mkdir -p "$TF_PLUGIN_CACHE_DIR"

terraform fmt -check -recursive -diff

for dir in \
  modules/network \
  modules/storage \
  modules/database \
  modules/service \
  modules/github_deploy_role \
  environments/dev \
  environments/prod; do
  echo "== $dir"
  (
    cd "$dir"
    terraform init -backend=false -input=false -no-color >/dev/null
    terraform validate -no-color
    if [ -d tests ]; then
      terraform test -no-color
    fi
  )
done

echo "All Terraform checks passed."
