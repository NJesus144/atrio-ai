#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
root=$PWD

terraform fmt -check -recursive infra
[ ! -f infra/fase0/montar.py ] || [ -d infra/fase0/pacotes ] || uv run -q --no-project --python 3.13 --with pip python infra/fase0/montar.py

check_stack() {
  # Separado da .terraform que a pessoa usa em infra/base.
  export TF_DATA_DIR="$root/.nb/terraform/$1"
  validate() { terraform -chdir="$root/infra/$1" validate -no-color; }
  validate "$1" >/dev/null 2>&1 && return 0
  terraform -chdir="$root/infra/$1" init -backend=false -input=false -lockfile=readonly -no-color >/dev/null && validate "$1"
}

declare -A pids
mkdir -p .nb/terraform
for dir in infra/*/; do
  stack=$(basename "$dir")
  check_stack "$stack" >".nb/terraform/$stack.log" 2>&1 &
  pids[$stack]=$!
done

failed=0
for stack in "${!pids[@]}"; do
  if wait "${pids[$stack]}"; then echo "ok: $stack"; else failed=1; echo "FAILED: $stack"; cat ".nb/terraform/$stack.log"; fi
done
exit $failed
