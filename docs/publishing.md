# Publishing orchetto to PyPI

This guide is written for someone who knows npm and is publishing a Python
package for the first time. It covers the one-time set-up, the regular release
flow, and the npm ↔ PyPI analogies along the way.

## Quick npm → PyPI mapping

| npm world | PyPI / uv world |
|---|---|
| `package.json` | `pyproject.toml` |
| `npm version 1.2.3` | `uv version 0.2.0` |
| `npm publish` | `uv build` + `uv publish` (or CI "Trusted Publishing") |
| `npm publish --dry-run` | `uv build` + `twine check dist/*` |
| npm provenance (OIDC) | PyPI **Trusted Publishing** (same idea: GitHub Actions signs identity) |
| npm scoped packages | *no equivalent* — PyPI namespace is flat, first upload claims the name |
| `npm dist-tag latest` | no tags — PyPI "latest" is just the highest stable version (pre-releases ignored) |
| `npm deprecate` | no built-in CLI equivalent — use the PyPI web UI or `pip index versions`-adjacent tooling; deprecation lives in release notes/README |
| deleting a version | not allowed; yank via the **PyPI web UI** (releases page → options) |
| re-uploading same version | **not allowed** — file names are immutable; fix = bump version |
| `.npmignore` | sdist file selection in `pyproject.toml` (`[tool.hatch.build.targets.sdist]`) |

Two things that bite npm folks the most:

1. **Immutability.** You cannot re-upload the same version, ever — even to fix
   a broken README. Always bump the version first.
2. **One flat namespace.** `orchetto` is globally unique across all of PyPI;
   there are no scopes. As of writing, the name `orchetto` is free.

---

## 0. Prerequisites (one-time)

1. **PyPI account** — create one at [pypi.org](https://pypi.org/account/register/)
   and enable two-factor authentication (required for publishing).
2. **TestPyPI account** (only if you want a staging dry-run — see appendix).
   TestPyPI is a *separate site* with separate accounts; the `orchetto` name
   there is independent too.
3. The repository is on GitHub as `bcd00/orchetto` with GitHub Actions enabled.

## 1. Set up Trusted Publishing (one-time on PyPI)

Trusted Publishing means PyPI trusts a specific GitHub Actions workflow based
on OIDC — no API token to provision and rotate. This is the recommended path,
and it is what the repository's `release.yml` workflow is built for.

On [pypi.org](https://pypi.org):

1. Log in, go to your account → *Publishing* (or
   <https://pypi.org/manage/account/publishing/>).
2. Under **Add a new pending publisher**, fill in exactly:
   - **PyPI project name (existing or new):** `orchetto`
   - **Owner:** `bcd00`
   - **Repository:** `orchetto`
   - **Workflow:** `release.yml` (the filename, not the display name)
   - **Environment:** `pypi` (must match the `environment:` field on the
     workflow's publish job)
3. Save. Now pushing a `v*` tag is authorised to publish `orchetto`.
4. Protect the gate: on GitHub, **Settings → Environments → `pypi`**
   (the environment is created on the first workflow run) → **Required
   reviewers** → add yourself. Every publish then waits for an explicit
   human approval — a stray tag or a compromised maintainer token cannot
   ship a release on its own.

> Because the project does not exist on PyPI yet, the first successful
> workflow run will *create* the project and claim the name.

## 2. Regular release flow

```bash
# 1. Bump the version (updates [project].version in pyproject.toml).
#    orchetto.__version__ reads installed metadata, so this is the single
#    source of truth.
uv version 0.2.0            # or: uv version --bump minor / --bump patch

# 2. Update CHANGELOG.md: move [Unreleased] notes into a new dated section.

# 3. Final gate: everything green.
make check

# 4. Sanity-check the build artefacts locally (optional but recommended).
uv build
uvx twine check dist/*      # validates metadata + README rendering
rm -rf dist/                # local check artefacts are not needed

# 5. Commit, tag, push — the tag triggers the Release workflow.
git add pyproject.toml uv.lock CHANGELOG.md
git commit -m "Releasing v0.2.0"
git tag v0.2.0
git push origin main --follow-tags
```

Pushing the tag makes the `Release` workflow:

1. **build** — `uv build` (produces the sdist + wheel), uploads them as
   workflow artefacts;
2. **publish** — uploads both files to PyPI via Trusted Publishing (no
   secrets involved);
3. **github-release** — creates a GitHub Release with generated notes.

## 3. Verify the release

- <https://pypi.org/project/orchetto/> shows the new version.
- Fresh install works:

  ```bash
  uv run --with orchetto orchetto --help   # or
  python -m venv /tmp/v && /tmp/v/bin/pip install orchetto && /tmp/v/bin/orchetto version
  ```

- `orchetto.__version__` / `orchetto version` report the new version.

## 4. Manual (non-CI) publishing, if you ever need it

If you must publish from your machine (e.g. CI is down):

1. Create a PyPI **API token** (pypi.org → Account settings → API tokens,
   scope it to the `orchetto` project).
2. Then:

   ```bash
   uv build
   uvx twine check dist/*
   uv publish --token "$UV_PUBLISH_TOKEN"
   ```

   (`UV_PUBLISH_TOKEN` is the env var name read by `uv publish`; the token
   starts with `pypi-`.)

## Appendix: staging dry-run on TestPyPI

Recommended for the first release if you want zero first-time surprises. The
name is separate on TestPyPI; under the `--index-url` shown there, imports and
tests run unprefixed.

1. Create a TestPyPI account (<https://test.pypi.org/account/register/>) and
   an API token for it.
2. Publish locally without affecting real PyPI:

   ```bash
   uv build
   uv publish \
     --publish-url https://test.pypi.org/legacy/ \
     --check-url https://test.pypi.org/legacy/ \
     --token "$TESTPYPI_TOKEN"
   ```

3. Verify on <https://test.pypi.org/project/orchetto/>, and try installing
   from it:

   ```bash
   python -m venv /tmp/v && source /tmp/v/bin/activate
   pip install --index-url https://test.pypi.org/simple/ \
       --extra-index-url https://pypi.org/simple/ orchetto
   orchetto version
   ```

   (The `--extra-index-url` lets dependency fallbacks come from real PyPI.)

## Cheatsheet: what lives where

| File | Role |
|---|---|
| `pyproject.toml` | package metadata, version, extras, build backend (hatchling) |
| `[tool.hatch.build.targets.sdist] include` | what goes into the source distribution (the ".tar.gz") |
| `src/orchetto/` | code that ships (wheel contains this compiled-free layout — "src layout") |
| `CHANGELOG.md` | user-facing release notes (linked from PyPI via URLs.Changelog) |
| `PYPI.md`-style long description | not needed — the PyPI page renders `README.md` |
