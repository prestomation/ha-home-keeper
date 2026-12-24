#!/usr/bin/env bash
# Publish a folder to the gh-pages branch, or remove one from it. Never forces a push.
#
#   publish-gh-pages.sh --target DIR --folder SITE --message TEXT
#   publish-gh-pages.sh --target DIR --remove --message TEXT
#   publish-gh-pages.sh --root [--keep NAME]... --folder SITE --message TEXT
#
# --target replaces DIR of the branch with SITE, or removes DIR. Nothing else changes.
# --root replaces the root of the branch. Each NAME at the root stays as it is.
#
# The branch is many GB. The script makes no checkout: it gets the tip commit and its
# trees, makes the new trees from them, and sends only the new files.
#
# Several jobs push at the same time. A push that loses is made again on the new tip. A
# push that fails for another reason (HTTP 5xx, a lost connection) can still have landed,
# so the script reads the branch before it pushes again. It succeeds only when the branch
# contains its commit, or needs no change.
#
# Environment: GITHUB_TOKEN, GITHUB_REPOSITORY, GITHUB_SERVER_URL and GITHUB_ACTOR as in a
# workflow. PUBLISH_NAME and PUBLISH_EMAIL set the author. PUBLISH_TIME_LIMIT and
# PUBLISH_PAUSE (seconds) are for the tests.
set -euo pipefail

BRANCH=gh-pages
TRY_LIMIT=300 # seconds for 1 fetch or push
TIME_LIMIT="${PUBLISH_TIME_LIMIT:-900}"
FIRST_PAUSE="${PUBLISH_PAUSE:-5}"
# These stay at the root when the site has none of its own. GitHub Pages reads the first 2.
ROOT_FILES=(CNAME .nojekyll .github)
# These errors do not go away with another try.
PERMANENT='returned error: 40[134]|HTTP 40[134]|Authentication failed|could not read Username|Permission to .* denied|hook declined|protected branch'

die() {
  echo "::error::gh-pages: $*" >&2
  exit 1
}

target='' folder='' message='' root=false remove=false
keep=()
while [ $# -gt 0 ]; do
  case "$1" in
    --root) root=true; shift ;;
    --remove) remove=true; shift ;;
    --target | --folder | --message | --keep)
      [ $# -ge 2 ] || die "$1 needs a value."
      case "$1" in
        --target) target=$2 ;;
        --folder) folder=$2 ;;
        --message) message=$2 ;;
        --keep) keep+=("$2") ;;
      esac
      shift 2
      ;;
    *) die "unknown argument '$1'." ;;
  esac
done

# A plain relative path: no empty part, no leading slash, no '.' or '..' part.
safe_path() {
  [[ "$1" =~ ^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$ ]] && [[ ! "/$1/" =~ /(\.|\.\.|\.git)/ ]]
}

if $root; then
  [ -z "$target" ] || die "use --root or --target, not both."
  ! $remove || die "--root cannot be removed."
else
  safe_path "$target" || die "the target '$target' is not a plain folder name."
  [ ${#keep[@]} -eq 0 ] || die "--keep is only for --root."
fi
for name in "${keep[@]}"; do
  if ! safe_path "$name" || [[ "$name" == */* ]]; then die "--keep '$name' is not a plain name."; fi
done
[ -n "$message" ] || die "--message is missing."
if $remove; then
  [ -z "$folder" ] || die "use --folder or --remove, not both."
else
  [ -d "$folder" ] || die "the folder '$folder' does not exist."
  # An empty build must not wipe a site.
  [ -n "$(ls -A -- "$folder")" ] || die "the folder '$folder' is empty."
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# A trace can print the token. The other variables can point git at another repository.
unset GIT_TRACE GIT_TRACE_CURL GIT_TRACE_PACKET GIT_CURL_VERBOSE GIT_WORK_TREE GIT_INDEX_FILE
export LC_ALL=C GIT_TERMINAL_PROMPT=0 GIT_DIR="$work/repo"
export GIT_AUTHOR_NAME="${PUBLISH_NAME:-${GITHUB_ACTOR:-github-actions[bot]}}"
export GIT_AUTHOR_EMAIL="${PUBLISH_EMAIL:-${GITHUB_ACTOR:-github-actions[bot]}@users.noreply.github.com}"
export GIT_COMMITTER_NAME="$GIT_AUTHOR_NAME" GIT_COMMITTER_EMAIL="$GIT_AUTHOR_EMAIL"

server="${GITHUB_SERVER_URL:-https://github.com}"
# The token goes to git in the environment: not in the URL, in an argument or in a file.
if [ -n "${GITHUB_TOKEN:-}" ]; then
  auth="$(printf 'x-access-token:%s' "$GITHUB_TOKEN" | base64 -w0)"
  if [ "${GITHUB_ACTIONS:-}" = true ]; then echo "::add-mask::$auth"; fi
  n="${GIT_CONFIG_COUNT:-0}"
  export "GIT_CONFIG_KEY_$n=http.$server/.extraheader"
  export "GIT_CONFIG_VALUE_$n=AUTHORIZATION: basic $auth"
  export GIT_CONFIG_COUNT=$((n + 1))
  unset GITHUB_TOKEN auth
fi

git init --quiet --bare --template= "$GIT_DIR"
git remote add origin "$server/${GITHUB_REPOSITORY:?is not set}.git"
git config remote.origin.promisor true
git config remote.origin.partialclonefilter blob:none
# Store each file byte for byte. A .gitattributes file of the site must not run a filter.
mkdir -p "$GIT_DIR/info"
echo '* -filter -text -ident -eol -working-tree-encoding' > "$GIT_DIR/info/attributes"

site=''
if ! $remove; then
  export GIT_INDEX_FILE="$work/index"
  git -C "$folder" --work-tree=. add --all --force -- . \
    ':(exclude,glob)**/.git/**' ':(exclude,glob)**/.github/**' ':(exclude,glob)**/.ssh/**'
  site="$(git write-tree)"
  unset GIT_INDEX_FILE
  git ls-tree -r "$site" > "$work/files"
  if grep -q '^160000 ' "$work/files"; then die "the folder '$folder' contains a Git repository."; fi
  for name in "${keep[@]}"; do
    [ -z "$(git ls-tree "$site" -- "$name")" ] || die "the site has its own '$name', which must stay."
  done
  if $root; then
    for name in "${ROOT_FILES[@]}"; do
      if [ -z "$(git ls-tree "$site" -- "$name")" ]; then keep+=("$name"); fi
    done
  fi
fi

started=$SECONDS
time_left() { echo $((TIME_LIMIT - (SECONDS - started))); }

# Run a git command against the server, with its output in the log and in $work/log.
online() {
  local limit status=0
  limit="$(time_left)"
  if [ "$limit" -gt "$TRY_LIMIT" ]; then limit=$TRY_LIMIT; fi
  if [ "$limit" -lt 1 ]; then limit=1; fi
  timeout --kill-after=10 "$limit" git "$@" > "$work/log" 2>&1 || status=$?
  cat "$work/log"
  if [ "$status" -eq 124 ]; then echo "git $1 took more than $limit s."; fi
  if [ "$status" -ne 0 ] && grep -qE "$PERMANENT" "$work/log"; then
    die "git $1 failed, and another try cannot help. See the lines above."
  fi
  return "$status"
}

# Set `tip` to the commit of the branch, or to nothing when there is no branch. The first
# fetch gets 1 commit. A later one gets only the commits that are new since then.
tip=''
fetch_tip() {
  local depth=()
  if [ -z "$tip" ]; then depth=(--depth=1); fi
  if online fetch --quiet --no-tags "${depth[@]}" --filter=blob:none origin \
    "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH"; then
    tip="$(git rev-parse --verify "refs/remotes/origin/$BRANCH^{commit}")" || return 1
  elif grep -q "couldn't find remote ref" "$work/log"; then
    tip=''
  else
    return 1
  fi
}

# Whether the branch contains a commit that this run pushed.
pushed=()
landed() {
  local commit
  [ -n "$tip" ] || return 1
  for commit in "${pushed[@]}"; do
    if git merge-base --is-ancestor "$commit" "$tip" 2> /dev/null; then return 0; fi
  done
  return 1
}

# Write the entries of folder $1 of the tip ('' is the root) to $work/old. A folder that is
# not there has no entries. An error is an error, never an empty folder.
read_entries() {
  local entry
  : > "$work/old"
  [ -n "$tip" ] || return 0
  if [ -n "$1" ]; then
    entry="$(git ls-tree "$tip" -- "$1")" || return 1
    [ -n "$entry" ] || return 0
  fi
  git ls-tree -z "$tip:$1" > "$work/old"
}

# Copy from $work/old to $work/new the entries that are named after $1 ("only"), or all
# the others ("not").
copy_entries() {
  local how=$1 line name found
  shift
  while IFS= read -r -d '' line; do
    found=not
    for name in "$@"; do
      if [ "${line#*$'\t'}" = "$name" ]; then found=only; fi
    done
    if [ "$found" = "$how" ]; then printf '%s\0' "$line" >> "$work/new"; fi
  done < "$work/old"
}

# Print the root tree of the tip with the change of this run.
new_root() {
  local child=$site dir=$target parent
  if $root; then
    read_entries '' || return 1
    git ls-tree -z "$site" > "$work/new" || return 1
    copy_entries only "${keep[@]}"
    git mktree -z --missing < "$work/new"
    return
  fi
  while [ -n "$dir" ]; do
    parent=''
    if [[ "$dir" == */* ]]; then parent=${dir%/*}; fi
    read_entries "$parent" || return 1
    : > "$work/new"
    copy_entries not "${dir##*/}"
    if [ -n "$child" ]; then
      printf '040000 tree %s\t%s\0' "$child" "${dir##*/}" >> "$work/new"
    fi
    child=''
    # Git has no empty folder: the last removal in a folder removes it too.
    if [ -s "$work/new" ] || [ -z "$parent" ]; then
      child="$(git mktree -z --missing < "$work/new")" || return 1
    fi
    dir=$parent
  done
  echo "$child"
}

commit='' base='' pause=$FIRST_PAUSE
# 1 try. Status 0: done. 1: failed. 2: another push got in first.
attempt() {
  local tree old='' parents=()
  fetch_tip || return 1
  if landed; then
    echo "The branch contains commit $commit."
    return 0
  fi
  # On the same tip, push the same commit again.
  if [ -z "$commit" ] || [ "$tip" != "$base" ]; then
    tree="$(new_root)" || return 1
    if [ -n "$tip" ]; then
      old="$(git rev-parse --verify "$tip^{tree}")" || return 1
      parents=(-p "$tip")
    elif $remove; then
      old=$tree
    fi
    if [ "$tree" = "$old" ]; then
      echo "The branch needs no change."
      return 0
    fi
    commit="$(git commit-tree "$tree" "${parents[@]}" -m "$message")" || return 1
    base=$tip
  fi
  pushed+=("$commit")
  # --no-thin: a thin pack can ask the server for the old files.
  if ! online push --porcelain --no-thin origin "$commit:refs/heads/$BRANCH"; then
    if grep -qE '\[rejected\]|cannot lock ref' "$work/log"; then return 2; fi
    return 1
  fi
  fetch_tip || return 1
  landed || return 1
  echo "Published commit $commit."
}

tries=0
while :; do
  tries=$((tries + 1))
  echo "Try $tries, $(time_left) s left."
  status=0
  attempt || status=$?
  if [ "$status" -eq 0 ]; then exit 0; fi
  if [ "$status" -eq 2 ]; then
    # Another job published. The random part keeps 2 jobs from a race in step.
    wait=$((FIRST_PAUSE > 0 ? 1 + RANDOM % 3 : 0))
    echo "Another push got in first. Next try in $wait s."
  else
    wait=$((FIRST_PAUSE > 0 ? pause + RANDOM % 3 : 0))
    pause=$((pause * 2 > 60 ? 60 : pause * 2))
    echo "The try failed. The next one is in $wait s, and first reads the branch."
  fi
  if [ "$(time_left)" -le "$wait" ]; then
    # The last push can have landed too.
    TIME_LIMIT=$((SECONDS - started + 30))
    if [ ${#pushed[@]} -gt 0 ] && fetch_tip && landed; then exit 0; fi
    die "the publish failed. $tries tries in $((SECONDS - started)) s."
  fi
  sleep "$wait"
done
