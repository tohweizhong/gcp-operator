#!/usr/bin/env bash
# Symlink skills from this repository into a local agent harness skills directory.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET_DIR=""
HARNESS="auto"
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: ./install.sh [--harness auto|agy|jetski|gemini|claude] [--target DIR] [--dry-run]

Symlinks every skill under skills/ into an agent harness skills directory.

Options:
  --harness NAME  Target harness preset:
                    agy     -> ~/.gemini/antigravity/skills
                    jetski  -> ~/.gemini/config/skills
                    gemini  -> ~/.gemini/skills
                    claude  -> ~/.claude/skills
                    auto    -> detect existing directory (default)
  --target DIR    Explicit target skills directory (overrides --harness).
  --dry-run       Print planned symlink operations without making changes.
  -h, --help      Show this help message.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --harness)
      HARNESS="${2:-}"
      shift 2
      ;;
    --target)
      TARGET_DIR="${2:-}"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

if [[ -z "${TARGET_DIR}" ]]; then
  case "${HARNESS}" in
    agy|antigravity)
      TARGET_DIR="${HOME}/.gemini/antigravity/skills"
      ;;
    jetski)
      TARGET_DIR="${HOME}/.gemini/config/skills"
      ;;
    gemini)
      TARGET_DIR="${HOME}/.gemini/skills"
      ;;
    claude)
      TARGET_DIR="${HOME}/.claude/skills"
      ;;
    auto)
      if [[ -d "${HOME}/.gemini/config/skills" ]]; then
        TARGET_DIR="${HOME}/.gemini/config/skills"
      elif [[ -d "${HOME}/.gemini/antigravity/skills" ]]; then
        TARGET_DIR="${HOME}/.gemini/antigravity/skills"
      elif [[ -d "${HOME}/.gemini/skills" ]]; then
        TARGET_DIR="${HOME}/.gemini/skills"
      elif [[ -d "${HOME}/.claude/skills" ]]; then
        TARGET_DIR="${HOME}/.claude/skills"
      else
        TARGET_DIR="${HOME}/.gemini/antigravity/skills"
      fi
      ;;
    *)
      echo "Unknown harness: ${HARNESS}" >&2
      usage >&2
      exit 1
      ;;
  esac
fi

if [[ "${DRY_RUN}" -eq 0 ]]; then
  mkdir -p "${TARGET_DIR}"
fi

count=0
for skill_dir in "${REPO_ROOT}"/skills/*; do
  [[ -d "${skill_dir}" && -f "${skill_dir}/SKILL.md" ]] || continue
  skill_name="$(basename "${skill_dir}")"
  dest="${TARGET_DIR}/${skill_name}"
  if [[ "${DRY_RUN}" -eq 1 ]]; then
    echo "[dry-run] ln -sfn ${skill_dir} ${dest}"
  else
    ln -sfn "${skill_dir}" "${dest}"
    echo "Installed ${skill_name} -> ${dest}"
  fi
  count=$((count + 1))
done

echo "Done (${count} skill(s) processed)."
