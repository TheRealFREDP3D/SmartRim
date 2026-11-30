---
name: smartrim-gdrive-backup
description: Backup SmartRim uncommitted project data to a local timestamped zip and optionally upload it to Google Drive. Use this skill whenever the user asks to back up uncommitted changes, dirty worktree files, WIP, local-only project data, or wants a Google Drive/GDrive backup/sync snapshot of the current SmartRim repo before risky changes, after a session, or on demand. Also use it when the user mentions "backup to gdrive", "save uncommitted files", "upload my WIP to Drive", or wants a reusable backup workflow/skill for this repo, even if they do not explicitly say "skill".
---

# SmartRim GDrive Backup

Back up the current repo's **uncommitted** work (modified, staged, deleted, and untracked non-ignored files) into a timestamped zip. Optionally upload it to Google Drive via `rclone`.

## What gets backed up

- Files reported by `git status --porcelain` (uncommitted/staged/untracked, non-ignored by default).
- A `manifest.json` inside the zip and a sibling `.manifest.json` next to the zip.

## What does NOT get backed up by default

- `.git/`, `.venv/`, `runtime/`, `backups/`, `__pycache__/`, `.pytest_cache/`, `.ruff_cache/`, `.mypy_cache/`.
- Ignored files are excluded by git status default behavior.
- This skill **does not** commit, push, delete, or overwrite project files.

## Quick use

Run from the repo root:

```powershell
# Preview what will be backed up
python .agents/skills/smartrim-gdrive-backup/scripts/backup_uncommitted.py --dry-run

# Create local backup zip in backups/
python .agents/skills/smartrim-gdrive-backup/scripts/backup_uncommitted.py

# Create backup and upload to Google Drive via rclone
python .agents/skills/smartrim-gdrive-backup/scripts/backup_uncommitted.py --remote gdrive:SmartRimBackups
```

## Google Drive upload (rclone)

The upload path uses `rclone` because it is scriptable and avoids embedding Google credentials in the repo.

To upload an **existing** backup zip (without creating a new one):

```powershell
rclone copy backups\smartrim-uncommitted-YYYYMMDD-HHMMSS.zip gdrive:SmartRimBackups
rclone copy backups\smartrim-uncommitted-YYYYMMDD-HHMMSS.manifest.json gdrive:SmartRimBackups
```

One-time setup:

1. Install rclone: https://rclone.org/install/
2. Configure a Drive remote:
   ```powershell
   rclone config
   ```
   - New remote name: `gdrive` (or any name)
   - Storage: `drive` (Google Drive)
   - Follow the browser OAuth flow
3. Test:
   ```powershell
   rclone lsd gdrive:
   ```
4. Backup + upload:
   ```powershell
   python .agents/skills/smartrim-gdrive-backup/scripts/backup_uncommitted.py --remote gdrive:SmartRimBackups
   ```

## Alternative (no API setup)

If the user has **Google Drive for Desktop** installed, skip `--remote` and set `--output-dir` to a Drive-synced folder, or let it write to local `backups/` inside a synced location. The zip is the backup artifact.

## Safety checks before running

- Confirm the user wants untracked non-ignored files included (default: yes). Use `--no-untracked` to exclude them.
- Remind the user that secrets in uncommitted files (e.g. `.env`, tokens) will be included if they are uncommitted/unignored. Check for sensitive files before uploading.
- Do not upload if the remote or auth is unclear; prefer `--dry-run` first.

## Output

- `backups/smartrim-uncommitted-YYYYMMDD-HHMMSS.zip`
- `backups/smartrim-uncommitted-YYYYMMDD-HHMMSS.manifest.json`

Report both paths and whether upload succeeded. If upload fails, keep the local zip and report the error.
