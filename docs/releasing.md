# Releasing

Edge images publish themselves from every green `main` push. Stable releases are cut from a terminal with one command. Versions come from git tags and Conventional Commit PR titles; nobody edits version numbers, and there is no release PR or extra token.

## Edge
Every push to `main` that passes CI publishes edge images (`ci.yml` → `publish-edge` → `images.yml`):
- Tags: `edge`, `edge-<short sha>` and `sha-<sha>`.
- Version string: `<last vX.Y.Z tag>+edge.<short sha>`, e.g. `0.3.0+edge.1a2b3c4`.

## Stable
```sh
make release                # next version picked from the commits since the last tag
make release BUMP=minor     # or patch | major | an exact X.Y.Z (e.g. BUMP=1.0.0 to leave 0.x)
scripts/release.sh -y --no-watch patch   # no prompt, don't follow the run
```
`scripts/release.sh` needs `gh` logged in with access to the repository. It:
1. fetches `origin/main` and prints the next version and the release notes (`scripts/release_plan.py`);
2. refuses unless CI passed on that commit's push to `main`;
3. asks for confirmation, then runs `gh workflow run release.yml -f bump=... -f sha=<commit>` and follows the run.

The **Release** workflow (`.github/workflows/release.yml`) can also be started from the Actions tab. It:
1. checks the commit is on `main` and CI passed there, recomputes the plan, and fails if the tag already exists;
2. builds and pushes stable images tagged `X.Y.Z`, `X.Y`, `X` (from 1.0 on), `stable` and `latest`;
3. creates a draft release, which tags `vX.Y.Z` on that commit, with the generated notes;
4. attaches the install files `compose.yaml`, `env.example`, `install.sh`, `quadlet.tar.gz` and `SHA256SUMS`, pinned to `X.Y.Z`;
5. publishes the release and marks it latest.

If the workflow fails before step 3, nothing is tagged: fix the cause and run `make release` again. Images already pushed for that version are simply overwritten.

`backend/pyproject.toml` and `frontend/package.json` keep a placeholder version; images get their version from the build (`APP_VERSION`), and a checkout reports `channel: dev`.

Each image build (`images.yml`) runs these steps:
1. Builds amd64 once and fails on CRITICAL Trivy findings that have a fix.
2. Builds and pushes amd64 and arm64 with an SBOM and `provenance: mode=max`.
3. Records a GitHub build-provenance attestation.

The version, commit, channel and build date are baked into both images.

## Version bumps (`BUMP=auto`)
| Commits since the last tag include | While 0.x | From 1.0 |
|---|---|---|
| `feat!:`, `fix!:` … or a `BREAKING CHANGE:` footer | minor | major |
| `feat:` | minor | minor |
| anything else | patch | patch |

The first release is `0.1.0`. Release notes group `feat`, `fix`, `perf`, `revert`, `build` and `docs`; `ci`, `test`, `refactor` and `chore` are left out, and older non-conventional subjects appear under "Other changes".

**What counts as breaking for self-hosters:** a renamed or removed env var, a changed volume path or port, a migration that can't be downgraded, or a removed API endpoint. Mark it with `!` and describe the upgrade step in a `BREAKING CHANGE:` footer (in the squash-merge commit body). Those words end up in the release notes.

## Hotfixes
Fix on `main` with a `fix:` PR, then `make release`. The patch release contains everything on `main` since the last tag.

If `main` holds work that must not ship yet, push a `release/X.Y` branch from the tag, cherry-pick the fix, and release that commit by hand (tag, then **Actions → Republish release**). Do this only when it is actually needed; one branch is simpler.

## Republishing a release
**Actions → Republish release → tag `vX.Y.Z`** rebuilds that tag from the same source. Use it to pick up base-image security fixes; Dependabot bumps the digests on `main` and the next release picks them up too. Untick **floating** for an older release, so `stable` and `latest` keep pointing at the newest one.

## Repository settings this relies on
- **Packages:** after the first publish, make `alphabridge-backend` and `alphabridge-frontend` public and link them to the repository.
- **Branch protection on `main`:** require a PR and the CI checks (add `PR title / conventional`); allow squash merges only, using the PR title as the commit message.

## Checking a release
```sh
gh release view vX.Y.Z
podman pull ghcr.io/andyg-0/alphabridge-backend:X.Y.Z
podman run --rm ghcr.io/andyg-0/alphabridge-backend:X.Y.Z version
gh attestation verify oci://ghcr.io/andyg-0/alphabridge-backend:X.Y.Z --owner AndyG-0
```
