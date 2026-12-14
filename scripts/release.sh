#!/bin/sh
# Cut a stable release from a terminal:   make release   |   make release BUMP=minor   |   scripts/release.sh 1.0.0
#
# Previews the next version and its notes for the head of origin/main, checks CI passed there, asks for
# confirmation, then starts the Release workflow (.github/workflows/release.yml) and follows it. The workflow
# builds the stable images, then tags vX.Y.Z and publishes the GitHub release. Needs: git, gh (logged in), python3.
#   -y  skip the confirmation     --no-watch  return once the workflow has started
set -eu

bump=auto yes=0 watch=1
for arg in "$@"; do
  case "$arg" in
    -y | --yes) yes=1 ;;
    --no-watch) watch=0 ;;
    -h | --help) sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "unknown option: $arg" >&2; exit 2 ;;
    *) bump=$arg ;;
  esac
done

die() { echo "release: $*" >&2; exit 1; }
command -v gh >/dev/null || die "needs the GitHub CLI (gh)"
gh auth status >/dev/null 2>&1 || die "run 'gh auth login' first"
cd "$(git rev-parse --show-toplevel)"

git fetch --quiet --tags origin main
sha=$(git rev-parse origin/main)
repo=$(gh repo view --json nameWithOwner --jq .nameWithOwner)

echo "Release plan for origin/main ($repo):"
python3 scripts/release_plan.py --ref "$sha" --bump "$bump" --repo "$repo" || exit $?

ci=$(gh run list --repo "$repo" --workflow ci.yml --commit "$sha" --event push --limit 1 --json status,conclusion \
  --jq '.[0] | if . == null then "none" elif .status != "completed" then .status else .conclusion end')
[ "$ci" = success ] || die "CI on main for ${sha%"${sha#???????}"} is '$ci'; wait for it to pass"

if [ "$yes" != 1 ]; then
  printf 'Publish this as a stable release? [y/N] '
  read -r answer
  case "$answer" in y | Y | yes) ;; *) die "cancelled" ;; esac
fi

gh workflow run release.yml --repo "$repo" --ref main -f bump="$bump" -f sha="$sha"
echo "Started the Release workflow."
[ "$watch" = 1 ] || exit 0
sleep 5  # the run takes a moment to appear
run=$(gh run list --repo "$repo" --workflow release.yml --event workflow_dispatch --limit 1 --json databaseId --jq '.[0].databaseId')
gh run watch "$run" --repo "$repo" --exit-status
gh release view --repo "$repo" --json tagName,url --jq '"Published \(.tagName): \(.url)"'
