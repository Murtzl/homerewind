<p align="center">
  <img src="docs/images/icon.png" alt="" width="112">
</p>

<h1 align="center">HomeRewind</h1>

<p align="center">
  <b>Undo for your Home Assistant configuration.</b><br>
  Automatic history of every automation, script, scene, helper and dashboard change,
  with diffs, search and one-click restore.
</p>

<p align="center">
  <a href="https://github.com/Murtzl/homerewind/actions/workflows/ci.yml"><img src="https://github.com/Murtzl/homerewind/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="homerewind/CHANGELOG.md"><img src="https://img.shields.io/badge/dynamic/yaml?url=https%3A%2F%2Fraw.githubusercontent.com%2FMurtzl%2Fhomerewind%2Fmain%2Fhomerewind%2Fconfig.yaml&query=%24.version&label=version" alt="Version"></a>
  <img src="https://img.shields.io/badge/arch-amd64%20%7C%20aarch64-blue" alt="Architectures">
  <a href="LICENSE"><img src="https://img.shields.io/github/license/Murtzl/homerewind" alt="License: MIT"></a>
</p>

<p align="center">
  <a href="https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FMurtzl%2Fhomerewind"><img src="https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg" alt="Add this repository to your Home Assistant"></a>
</p>

<p align="center">
  <img src="docs/images/demo.gif" alt="HomeRewind: timeline, snapshot diff, restore list and restore preview" width="820">
</p>

You changed an automation last week and now the hallway light behaves oddly.
Which part did you touch? HomeRewind knows: it quietly keeps a git history of
your Home Assistant configuration, shows exactly what changed and when, and
puts any single item back the way it was, through Home Assistant's own API.

No git knowledge, no YAML editing, no cloud account. Everything stays on your
Home Assistant and is part of its regular backups.

## Features

- **Automatic snapshots.** A file watcher notices when you save something in
  the Home Assistant editors and takes a snapshot about 10 seconds later.
  Ten quick saves become one snapshot.
- **Timeline and diffs.** A panel in the sidebar lists every snapshot with a
  colored diff per file, the whole file as it was at any point, and the
  history of each file.
- **Search.** Find when an entity ID or any text appeared in or disappeared
  from your configuration.
- **Restore single items.** Bring back one automation, script, scene, helper
  or dashboard from any snapshot, deleted ones included. You see a preview
  first, and HomeRewind takes a snapshot before every restore, so a restore
  can be undone too.
- **Deletion alerts.** A Home Assistant notification when one change removes
  several automations, scripts, scenes, helpers or dashboards at once.
- **Impact check.** Renamed or removed an entity? HomeRewind lists the
  automations, scripts and dashboards that still use the old entity ID.
- **Notes.** Label a snapshot ("before reworking the heating") to find it again.
- **Home Assistant integration.** A `sensor.homerewind_last_snapshot` sensor,
  and an event to take a snapshot from your own automations or scripts.
- **Safe by design.** The config folder is mounted read-only. `secrets.yaml`,
  login data and any file that looks like it contains a password or token are
  never stored.

## Screenshots

| Timeline | Snapshot diff |
| --- | --- |
| <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/timeline-dark.png"><img src="docs/images/timeline-light.png" alt="Timeline of snapshots"></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/diff-dark.png"><img src="docs/images/diff-light.png" alt="Diff of one snapshot"></picture> |
| **Restore preview** | **Impact check** |
| <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/restore-preview-dark.png"><img src="docs/images/restore-preview-light.png" alt="Preview before restoring an automation"></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/impact-dark.png"><img src="docs/images/impact-light.png" alt="Renamed entity still used by an automation, a script and a dashboard"></picture> |

The UI follows your light or dark theme. All screenshots show made-up demo data.

## Installation

Requires Home Assistant OS or a Supervised installation (apps, formerly
called add-ons, are not available on Container or Core installs).

1. Click the **Add repository** button above, or add it by hand: **Settings →
   Apps → Install app**, then **⋮ (Menu) → Repositories**, and add
   `https://github.com/Murtzl/homerewind`.
2. Find **HomeRewind** in the store (reload the page if it does not show up)
   and click **Install**. Home Assistant builds the app on your machine; this
   takes a few minutes.
3. On the **Info** tab, turn on **Show in sidebar**, then click **Start**.
4. Open **HomeRewind** in the sidebar. The first snapshot is already there.

Supported architectures: `amd64` and `aarch64` (Raspberry Pi 4/5 with a
64-bit OS, Home Assistant Green and Yellow, most mini PCs).

### Updating

Home Assistant shows updates for HomeRewind like for any other app. To check
right away, open the store and use **⋮ → Check for updates**. If the sidebar
entry is gone after an update, turn **Show in sidebar** on again.

## Usage

The full guide is on the app's **Documentation** tab in Home Assistant, and
here: [homerewind/DOCS.md](homerewind/DOCS.md). The short version:

- **See what changed:** open HomeRewind, click a snapshot, read the diff.
- **Find a change:** search for an entity ID such as `light.hallway`.
- **Go back:** on a snapshot, click **restore…** next to the file, pick the
  item, check the preview, click **Restore this version**.
- **Mark a point in time:** type a note on the snapshot page.

### Options

| Option | Default | What it does |
| --- | --- | --- |
| `snapshot_interval` | `60` | Minutes between fallback snapshots, in case the file watcher missed something. |
| `watch_mode` | `auto` | `auto`, `inotify` or `polling` (every 5 seconds). |
| `rollback` | `true` | Allow restores from the UI. `false` makes it read-only. |
| `extra_files` | `[]` | Your own YAML files to track, e.g. `packages/*.yaml`. |
| `alert_threshold` | `3` | Notify when one snapshot deletes this many items; `0` turns it off. |
| `impact_notify` | `true` | Notify when removed or renamed entities are still in use. |
| `ha_integration` | `true` | Provide the last-snapshot sensor and the snapshot event. |

## What is tracked

| Tracked | Never tracked |
| --- | --- |
| `automations.yaml`, `scripts.yaml`, `scenes.yaml` | `secrets.yaml` |
| Dashboards (`.storage/lovelace*`) | Login data (`.storage/auth*`, `onboarding`, `cloud`) |
| UI helpers (`input_*`, `counter`, `timer`, `schedule`) | Integration settings (`core.config_entries`) |
| Area, floor, label, category, device and entity registries | Key and certificate files |
| Zones and persons created in the UI | Any file with a plain-text password, token, API key or secret |
| Your own YAML files listed in `extra_files` | The database, logs and everything else |

Only automations, scripts, scenes, helpers and dashboards can be restored from
the UI. The other files are versioned and searchable.

## How it works

HomeRewind runs as an app next to Home Assistant. It reads the configuration
folder (mounted **read-only**) and mirrors the tracked files into a plain git
repository in the app's own storage (`/data/repo`). Restores never write
files: they go through the same Home Assistant API the editors use, so Home
Assistant validates and reloads the item. The web UI is only reachable through
Home Assistant's ingress, behind your Home Assistant login.

## Privacy and security

- Nothing leaves your Home Assistant. HomeRewind makes no internet
  connections at runtime and has no telemetry.
- The history is stored in the app's data folder and is included in Home
  Assistant backups. Treat those backups as you already do: they contain
  your configuration.
- The credential check is strict on purpose: a file that only *looks* like it
  holds a secret is skipped rather than stored. Use `!secret` in your YAML and
  those files are tracked normally.
- Found a security problem? Please see [SECURITY.md](SECURITY.md).

## FAQ

**Does it replace backups?** No. Backups restore a whole system; HomeRewind
shows and undoes small changes. Use both. HomeRewind's history is itself part
of your backups.

**Can I see who made a change?** Only for restores made in HomeRewind. Home
Assistant does not record which user saved an automation or dashboard, so
other snapshots have no author.

**Why is a file missing?** Check the app's **Log** tab. A file is skipped if
it looks like it contains a credential, or if it could not be parsed at that
moment (the last good version is kept).

**Does it work with YAML packages?** Yes, list them in `extra_files`. They are
versioned and searchable, but restores of those files are done by hand.

**How much space does it use?** Git stores files compressed and packs similar
versions together, so text changes are cheap. The registries change most
often. The history grows slowly over time and adds to your backup size;
thinning out old
snapshots is planned.

## Development

The Python package lives in the app folder (`homerewind/`), because Home
Assistant uses only that folder as the Docker build context.

```sh
cd homerewind
pip install -e ".[dev]"
ruff check . && ruff format --check .
pytest
```

CI runs ruff and pytest on Python 3.12 and 3.13 and builds the image for amd64
and arm64 with smoke tests. [CLAUDE.md](CLAUDE.md) has the architecture notes.
The screenshots are generated from synthetic data with
[`docs/screenshots/make_screenshots.py`](docs/screenshots/make_screenshots.py).

Bug reports and ideas are welcome in the
[issue tracker](https://github.com/Murtzl/homerewind/issues). Please never
paste tokens, passwords or your `secrets.yaml` into an issue.

## License

[MIT](LICENSE)
