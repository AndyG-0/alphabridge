# Releasing

Every green push to `main` publishes **edge**. **Stable** promotes what edge already built: no rebuild, so a stable
release runs the same images that ran on edge. Versions come from git tags and the labels on the merged PRs. Nobody
edits version numbers, and there is no release PR or extra token. There is no `test` channel.

## Edge
`.github/workflows/edge.yml` runs on every push to `main`:
1. **test:** the full CI (`ci.yml`, called as a reusable workflow): hooks, lint, types, unit tests, migrations on
   SQLite and Postgres, e2e, and the container and install smoke tests.
2. **publish:** builds each image (`backend`, `frontend`). The amd64 build must pass a Trivy scan (CRITICAL with a fix)
   before anything is pushed. Then it pushes amd64 + arm64 with an SBOM and `provenance: mode=max` as
   `ghcr.io/andyg-0/alphabridge-<image>:sha-<12 hex of the commit>`.
3. **tag-edge:** once both images exist, moves `:edge` on both to that build, then moves the git tag `edge` to the
   commit.

Version string baked into edge images: `<last vX.Y.Z tag>+edge.<short sha>`, for example `0.3.0+edge.1a2b3c4`.
A newer push cancels an edge run that is still in progress.

## Stable
Any of these runs `.github/workflows/promote.yml`:
```sh
make release                         # = gh workflow run promote.yml --ref main -f channel=stable
make release VERSION=1.0.0           # pick the version yourself
make release-plan                    # dry run locally: prints the version and the commands, changes nothing
```
You can also use **Actions → Promote → Run workflow**, or a claude-queue `release` issue.

The workflow builds the install files from the commit tagged `edge`: `compose.yaml`, `env.example`, `install.sh`,
`quadlet.tar.gz` and `SHA256SUMS`. Then it runs `scripts/release.sh stable`, which:
1. takes the commit the `edge` tag points to, and stops if `stable` is already there;
2. picks the version: the last `vX.Y.Z` tag, bumped by the labels of the PRs merged since then (see below), unless
   `version` is given;
3. retags each image from `.preview/preview.toml`'s `[edge]` table, `:sha-<12 hex>` → `:stable`, `:vX.Y.Z` and
   `:latest` (`docker buildx imagetools create`, no rebuild);
4. creates the GitHub release `vX.Y.Z` on that commit with notes generated from the merged PRs, grouped by
   `.github/release.yml`, attaches the install files, and marks it latest;
5. moves the git tag `stable`.

If it fails before step 4, no version tag exists yet, so fix the cause and run it again. The release files keep the
`stable` image tag; `install.sh --version X.Y.Z` pins the version itself.

`backend/pyproject.toml` and `frontend/package.json` keep a placeholder version. Images get their version from the
edge build (`APP_VERSION`), so a promoted image still reports its edge build string (see `ARCHITECTURE.md`, Known
issues). A source checkout reports `channel: dev`.

## Version bumps and release notes
PR labels pick the bump:

| Label on a PR merged since the last tag | Bump |
|---|---|
| `breaking` | major |
| `feature` or `enhancement` | minor |
| anything else | patch |

The first release was `0.1.0`. Release notes group PRs by label: Breaking changes, Features, Fixes
(`bug`, `fix`, `security`), Dependencies (Dependabot adds `dependencies`), Standards and maintenance, and Other
changes. A PR labelled `skip-changelog` is left out.

PR titles stay Conventional Commits (`pr-title.yml`), and the title is the squash-merge commit message.

**What counts as breaking for self-hosters:** a renamed or removed env var, a changed volume path or port, a
migration that can't be downgraded, or a removed API endpoint. Label the PR `breaking`, mark the title with `!`, and
describe the upgrade step in the PR body. The generated notes link each PR.

## Hotfixes and base-image fixes
Fix on `main`, wait for edge, then `make release`. The patch release contains everything on `main` up to the commit
tagged `edge`. Base-image security fixes arrive the same way: Dependabot bumps the digests on `main`, and the next
promotion ships them. Releases are never rebuilt in place.

## Repository settings this relies on
- **Packages:** make `alphabridge-backend` and `alphabridge-frontend` public and link them to the repository.
- **Branch protection on `main`:** require a PR and the CI checks (add `PR title / conventional`); allow squash
  merges only, using the PR title as the commit message.
- **Labels:** `breaking`, `feature`, `bug`, `dependencies`, `maintenance` (and the others in `.github/release.yml`)
  exist and are put on PRs.

## Checking a release
```sh
gh release view vX.Y.Z
podman pull ghcr.io/andyg-0/alphabridge-backend:vX.Y.Z
podman run --rm ghcr.io/andyg-0/alphabridge-backend:vX.Y.Z version
docker buildx imagetools inspect ghcr.io/andyg-0/alphabridge-backend:vX.Y.Z --format '{{ json .Provenance }}'
```
