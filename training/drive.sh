#!/usr/bin/env bash
# Move training files between this machine and Google Drive for the Colab notebook. Needs rclone.
# The app never runs this and never contacts Drive: it is a manual step on a machine you choose.
set -euo pipefail
REMOTE="${BANKGUARD_DRIVE_REMOTE:-gdrive-simplyadx}"
ROOT="$REMOTE:Projects/BankGuard-IR"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
VAR="${BANKGUARD_HOME:-$HERE/var}"

usage() {
  cat <<USAGE
Usage: training/drive.sh <command> [name]
  tree              create the Drive folders (safe to repeat)
  push-data [name]  upload a dataset folder from $VAR/datasets (default: newest)
  push-code         upload the committed code (git archive HEAD) and the notebook
  pull-model <run>  download 50_models/finetuned/<run> to $VAR/models/<run>
  pull-results      download 60_results to $VAR/colab-results
  ls                list what is on Drive
Remote: $REMOTE (set BANKGUARD_DRIVE_REMOTE to change)
USAGE
}

case "${1:-}" in
  tree)
    for d in 00_admin 10_code 20_data/synthetic 30_notebooks 40_experiments 50_models/cache 50_models/finetuned \
             60_results 90_archive; do rclone mkdir "$ROOT/$d"; done
    rclone lsd "$ROOT" ;;
  push-data)
    name="${2:-$(ls -t "$VAR/datasets" | head -1)}"
    [ -f "$VAR/datasets/$name/manifest.json" ] || { echo "No dataset $name in $VAR/datasets" >&2; exit 1; }
    rclone copy --progress "$VAR/datasets/$name" "$ROOT/20_data/synthetic/$name" ;;
  push-code)
    tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
    git -C "$HERE" archive --format=tar.gz -o "$tmp/bankguard-ir.tar.gz" HEAD
    rclone copyto "$tmp/bankguard-ir.tar.gz" "$ROOT/10_code/bankguard-ir.tar.gz"
    rclone copy "$HERE/training" "$ROOT/30_notebooks" --include "*.ipynb" ;;
  pull-model)
    [ -n "${2:-}" ] || { usage; exit 1; }
    rclone copy --progress "$ROOT/50_models/finetuned/$2" "$VAR/models/$2" ;;
  pull-results)
    rclone copy --progress "$ROOT/60_results" "$VAR/colab-results" ;;
  ls)
    rclone lsf -R --max-depth 3 "$ROOT" ;;
  *) usage ;;
esac
