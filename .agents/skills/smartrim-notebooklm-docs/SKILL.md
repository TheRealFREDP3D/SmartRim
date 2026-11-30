---
name: smartrim-notebooklm-docs
description: Manage and keep SmartRim's NotebookLM documentation notebook in sync with local docs/notebook-sources. Use this skill whenever the user asks to sync, update, verify, audit, or publish SmartRim notebook-sources to NotebookLM; when docs/notebook-sources files change; when roadmap/milestone docs are updated; or when preparing official NotebookLM visuals/documentation for SmartRim. Also use when the user mentions "notebooklm sync", "update notebook sources", "keep notebook up to date", or asks to refresh the SmartRim NotebookLM notebook.
---

# SmartRim NotebookLM Docs Sync

Keep the SmartRim NotebookLM notebook aligned with the canonical local documentation in `docs/notebook-sources/`.

## Canonical targets

- **Notebook**: `SmartRim`
- **Notebook ID**: `8c6501f6-d4e4-45e9-804d-b56c0e016ff5`
- **Local source dir**: `docs/notebook-sources/`
- **Canonical source files** (13):
  1. `01-vision-and-purpose.md`
  2. `02-architecture-overview.md`
  3. `03-capability-registry-and-policy.md`
  4. `04-recipes-declarative-capabilities.md`
  5. `05-reflex-layer.md`
  6. `06-task-board-and-planner.md`
  7. `07-tool-maker-loop.md`
  8. `08-monitor-loop-and-runtime.md`
  9. `09-memory-and-learning-loop.md`
  10. `10-safety-model.md`
  11. `11-run-protocol-and-evaluation.md`
  12. `12-module-map-and-layout.md`
  13. `13-roadmap-and-status.md`

If files are added/removed/renamed in `docs/notebook-sources/`, update this skill and the sync report.

## When to sync

Run this workflow when:
- Any `docs/notebook-sources/*.md` file changes.
- `ROADMAP_TO_v0.5.0.md` or milestone status changes materially.
- Memory model, mod API, architecture, or safety model changes.
- The user asks to refresh NotebookLM visuals/docs.

## Preflight

1. Verify CLI/auth (use `notebooklm` skill rules):
   ```powershell
   notebooklm --version
   notebooklm auth check --test --json
   ```
   Require `status == "ok"` and `checks.token_fetch == true`.
2. Confirm notebook exists:
   ```powershell
   notebooklm list --json
   ```
3. List current notebook sources:
   ```powershell
   notebooklm source list -n 8c6501f6-d4e4-45e9-804d-b56c0e016ff5 --json
   ```

## Sync strategy

### Default: clean replace (preferred when content changed)
Use when local docs were updated and NotebookLM should mirror them exactly.

1. **Get confirmation before destructive delete**. Deleting sources is destructive.
2. Delete existing outdated sources:
   ```powershell
   notebooklm source delete <SOURCE_ID> -n 8c6501f6-d4e4-45e9-804d-b56c0e016ff5 -y --json
   ```
3. Add all canonical local files:
   ```powershell
   notebooklm source add docs/notebook-sources/<file> -n 8c6501f6-d4e4-45e9-804d-b56c0e016ff5 --json
   ```
4. Wait for every added source:
   ```powershell
   notebooklm source wait <SOURCE_ID> -n 8c6501f6-d4e4-45e9-804d-b56c0e016ff5 --timeout 600 --json
   ```
   Require exit 0 and `status == "ready"`.
5. Re-list sources and verify count/titles/status.

### Alternative: add-only
Use only if user explicitly asks not to delete old sources. Warn that duplicates will exist until cleanup is confirmed.

## Verification checklist

- [ ] Auth check passed.
- [ ] Notebook ID confirmed.
- [ ] All 13 canonical local files present.
- [ ] Old outdated sources deleted only with explicit confirmation.
- [ ] New sources added; every `source wait` returned `ready`.
- [ ] Final `source list` shows 13 expected titles, all ready.
- [ ] Sync recorded in `ROADMAP_TO_v0.5.0.md` progress log (or current roadmap).
- [ ] Any file list/ID changes recorded in this skill.

## Reporting format

Report:
- Notebook title + ID
- Sources deleted (IDs/titles)
- Sources added (IDs/titles)
- Wait/ready status
- Any failures and exact command/error
- Final source count

## Safety / boundaries

- **Destructive deletes require explicit user confirmation** before execution.
- Do not expose auth tokens/cookies.
- Use `--json` and explicit notebook/source IDs.
- Do not guess source IDs; read them from CLI output.
- If a wait fails/times out, report it and inspect the exact source; do not silently continue.
- Keep local `docs/notebook-sources/` as the canonical source of truth; NotebookLM is a synced publication surface.

## Maintenance

After each sync:
- Update the progress log in `ROADMAP_TO_v0.5.0.md`.
- If source set changed, update this skill's canonical file list.
- If notebook ID changes, update this skill and record reason.