#!/usr/bin/env bash
# Remove leftover git worktrees of this repo. Keeps only
# ~/Documents/3d_modeling_tool. Does not touch unrelated folders.
set -euo pipefail

MAIN="${HOME}/Documents/3d_modeling_tool"
KEEP="$(cd "$MAIN" && pwd -P)"

if [[ ! -e "$MAIN/.git" ]]; then
  echo "main repo not found at $MAIN" >&2
  exit 1
fi

belongs_to_this_repo() {
  local dir="$1"
  local gitfile="$dir/.git"
  [[ -f "$gitfile" ]] || return 1
  grep -q '/3d_modeling_tool/.git/worktrees/' "$gitfile"
}

remove_worktree() {
  local path="$1"
  echo "removing $path"
  if git -C "$MAIN" worktree remove --force "$path" 2>/dev/null; then
    return 0
  fi
  git -C "$MAIN" worktree prune
  if [[ -d "$path" ]] && belongs_to_this_repo "$path"; then
    rm -rf "$path"
    git -C "$MAIN" worktree prune
  else
    echo "skip (not a worktree of this repo): $path" >&2
  fi
}

extras=()
while IFS= read -r path; do
  [[ -z "$path" ]] && continue
  resolved="$(cd "$path" && pwd -P)"
  if [[ "$resolved" == "$KEEP" ]]; then
    continue
  fi
  extras+=("$path")
done < <(git -C "$MAIN" worktree list --porcelain | awk '/^worktree / { print substr($0, 10) }')

# Detached leftover folders under Documents only (name pattern + this-repo worktree).
shopt -s nullglob
for dir in "${HOME}"/Documents/3d_modeling_tool-*; do
  resolved="$(cd "$dir" && pwd -P)"
  [[ "$resolved" == "$KEEP" ]] && continue
  belongs_to_this_repo "$dir" || continue
  already=
  for extra in "${extras[@]+"${extras[@]}"}"; do
    [[ "$(cd "$extra" && pwd -P)" == "$resolved" ]] && already=1
  done
  [[ -n "$already" ]] && continue
  extras+=("$dir")
done
shopt -u nullglob

cwd="$(pwd -P)"
later=
for path in "${extras[@]+"${extras[@]}"}"; do
  resolved="$(cd "$path" 2>/dev/null && pwd -P || true)"
  if [[ -n "$resolved" && "$resolved" == "$cwd" ]]; then
    later="$path"
    continue
  fi
  remove_worktree "$path"
done

if [[ -n "$later" ]]; then
  echo "current directory is a leftover worktree; removing it last"
  remove_worktree "$later"
fi

git -C "$MAIN" worktree prune
echo "kept $KEEP"
git -C "$MAIN" worktree list
