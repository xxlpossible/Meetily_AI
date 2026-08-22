## Branching model

- `main` is the production branch. It should always be deployable.
- `test` is the integration/test branch.
- Feature work is done on development branches created from `main`.

## Git authority

- By default, modify files and run verification while leaving all changes unstaged.
- Stage, commit, switch branches, merge, push, or create a pull request only when the user explicitly authorizes that Git action in the current request.
- The user decides when changes are committed and when development branches are merged into `test` or `main`.

When the user explicitly authorizes Git finalization, follow this workflow:

1. From `main`, create a development branch (e.g. `git checkout main && git checkout -b feat/xxx`).
2. Do the development work and commit on that branch.
3. Merge the development branch into `test` first (`git checkout test && git merge feat/xxx`), then test.
4. Only after the change passes testing on `test`, merge it into `main` and push.

Do not commit directly to `main` or `test`.

## Agent skills

### Backend tests

All backend test scripts must be created in `backend/test/`.

### Test files and directories

- Test files under `backend/` and `frontend/` are local-only and must not be committed or uploaded to GitHub.
- The root `test/` directory is local-only and must not be committed or uploaded to GitHub.
- Keep the corresponding patterns in `.gitignore`; if tracked test files already exist, remove them from the Git index with `git rm -r --cached` without deleting the local files.

### Issue tracker

Issues are tracked in this repository's GitHub Issues. See `docs/agents/issue-tracker.md`.

### Triage labels

Use the default five-role triage label vocabulary. See `docs/agents/triage-labels.md`.

### Domain docs

This repository uses a single-context domain documentation layout. See `docs/agents/domain.md`.
