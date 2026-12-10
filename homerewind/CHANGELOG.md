# Changelog

## 0.8.0

- New sensor `sensor.homerewind_last_snapshot`: time of the latest snapshot,
  with commit, subject, changed files, author, snapshot count and current
  warnings as attributes. Use it on dashboards or to alert when no snapshot
  was taken for a while.
- Take a snapshot from Home Assistant: fire the event `homerewind_snapshot`
  (optionally with a `note`), e.g. at the start of a script before a big
  change. HomeRewind answers with the event `homerewind_snapshot_taken`.
- New option `ha_integration` (default on) for both.
- App icon, and names and descriptions for all options on the Configuration
  tab.
- Documentation: getting started, troubleshooting and what happens to your
  data on backup and uninstall.

## 0.7.0

- Impact check: when a snapshot removes entities or changes their entity id,
  HomeRewind searches automations, scripts, scenes, helpers, dashboards and
  extra files for the old ids. The snapshot page shows a "Still in use" box
  with every reference (and the new id for renames); Home Assistant gets a
  notification too (new option `impact_notify`, default on).
- New CLI command `homerewind impact [commit]`.

## 0.6.0

- Deletion alerts: when one snapshot removes several automations, scripts,
  scenes, helpers or dashboards (option `alert_threshold`, default 3), a
  Home Assistant notification lists them. Restores never trigger it; `0`
  turns it off.
- Notes: add a short note to any snapshot from its page; notes show up in the
  timeline.

## 0.5.0

- Tracks the area, floor, label, category, device and entity registries, and
  zones and persons created in the UI. Renames, area and label assignments
  and disabled entities now show up in the history.
- New option `extra_files`: patterns for your own YAML files, e.g.
  `packages/*.yaml` or `packages/**/*.yaml`. The denylist and the credential
  check still apply; hidden folders such as `.storage` cannot be added.
  Matching folders are watched for changes as well.

## 0.4.0

- Rollback: restore a single automation, script, scene, UI helper or dashboard
  from any snapshot. The web UI shows what would change and asks for
  confirmation; a snapshot of the current state is taken first.
- Restores go through the Home Assistant API (validated and reloaded by Home
  Assistant); the config folder stays read-only. The add-on now requests
  Home Assistant API access for this.
- A restore is refused if the item changed after it was reviewed, if it uses
  YAML tags such as `!include` or `!secret`, or if it looks like it contains a
  credential.
- Snapshots caused by a restore name the Home Assistant user who asked for it
  as their author; the timeline shows it.
- New option `rollback` (default `true`); `false` keeps the UI read-only.
- Docs: enable **Show in sidebar** on the add-on's Info tab to get the sidebar
  entry.

## 0.3.0

- New read-only web UI in the Home Assistant sidebar (ingress): timeline of
  snapshots, colored per-file diffs, the full file at any snapshot, per-file
  history, and search by content or file name.
- The UI is served by the same process as the watcher and only accepts
  requests from Home Assistant's ingress gateway.
- New `homerewind serve` command to run only the UI.

## 0.2.0

- Snapshots now follow changes: a file watcher (inotify) takes a snapshot about
  10 seconds after tracked files stop changing, at the latest 60 seconds after
  the first change. Bursts of saves end up as one snapshot.
- New `homerewind watch` command; the add-on runs it instead of a shell loop.
- New option `watch_mode` (`auto`, `inotify`, `polling`). `auto` falls back to
  polling every 5 seconds if inotify cannot be used.
- `snapshot_interval` is now a fallback for missed events. The default for new
  installs is 60 minutes; existing installs keep their value.
- A snapshot is taken on every add-on start.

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
