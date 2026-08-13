## Branching model

- `main` is the production branch. It should always be deployable.
- `test` is the integration/test branch.
- Feature work is done on development branches created from `main`.

Workflow for any change:

1. From `main`, create a development branch (e.g. `git checkout main && git checkout -b feat/xxx`).
2. Do the development work and commit on that branch.
3. Merge the development branch into `test` first (`git checkout test && git merge feat/xxx`), then test.
4. Only after the change passes testing on `test`, merge it into `main` and push.

Do not commit directly to `main` or `test`.

## Agent skills

### Issue tracker

Issues are tracked in this repository's GitHub Issues. See `docs/agents/issue-tracker.md`.

### Triage labels

Use the default five-role triage label vocabulary. See `docs/agents/triage-labels.md`.

### Domain docs

This repository uses a single-context domain documentation layout. See `docs/agents/domain.md`.
