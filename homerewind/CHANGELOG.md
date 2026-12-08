# Changelog

## 0.1.0

- First release.
- `homerewind` CLI with `snapshot`, `log` and `diff <commit>`.
- Tracks `automations.yaml`, `scripts.yaml`, `scenes.yaml`, `.storage/lovelace*`
  and UI helper storage files in a git repository under `/data/repo`.
- Hard-coded denylist: `secrets.yaml`, `.storage/auth*`, `.storage/onboarding`,
  `.storage/cloud` and any file that looks like it contains a credential.
- Snapshots are aborted when the config folder is missing or holds no tracked files.
- Files that fail to parse as YAML/JSON are skipped for that round.
- Snapshot every `snapshot_interval` minutes (default 5); the log only shows commits and errors.
