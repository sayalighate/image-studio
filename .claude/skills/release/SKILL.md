---
name: release
description: Cut a release (changelog, version, tag) and deploy or roll back. Use when asked to release, tag, deploy or roll back.
---

# Release

1. Make sure `master` is green: lint, types, tests, build, dependency and secret scans (`.github/workflows/ci.yml`).
2. Update `CHANGELOG.md`: move "Unreleased" entries under `## [X.Y.Z] - YYYY-MM-DD`.
3. Bump `version` in `pyproject.toml` and `__version__` in `app/__init__.py` (semver). If output pixels changed, bump
   `RENDERER_VERSION` and refresh snapshots first.
4. Commit: `git commit -am "Release vX.Y.Z"`.
5. Tag and push (the tag triggers `release.yml`: build image, push to GHCR, deploy over SSH):
   ```
   git tag vX.Y.Z && git push origin master vX.Y.Z
   ```
6. Watch the workflow. `deploy/deploy.sh` backs up, pulls the image, starts it and waits for `/health`. If the new image never
   becomes healthy it rolls back to the previous tag by itself.
7. Manual rollback: run the Release workflow with input `rollback_to=vPREVIOUS`, or on the server
   `sh deploy/deploy.sh vPREVIOUS`. Data restore (only if a migration or bug damaged data):
   `python -c "from app.storage.backup import restore; ..."`, see README "Backups".

Required GitHub secrets: `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY` (environment `production`). Never print them.
