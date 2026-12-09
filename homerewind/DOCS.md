# HomeRewind

HomeRewind keeps a git history of your Home Assistant configuration. It copies
the tracked files into a git repository inside the add-on's own storage and
commits whatever changed.

A snapshot is taken when the add-on starts and shortly after tracked files
change: once they have been quiet for 10 seconds, at the latest 60 seconds after
the first change. Saving an automation several times in a row therefore gives
one snapshot, not five. A slow fallback snapshot every `snapshot_interval`
minutes catches anything the file watcher missed.

## Web UI

Open **HomeRewind** in the Home Assistant sidebar (or **Open Web UI** on the
add-on page). The UI is read-only and only reachable through Home Assistant, so
it uses your Home Assistant login; by default only administrators see it.

- **Timeline:** every snapshot, newest first, with the files it changed.
- **Snapshot:** a colored diff per file. Large snapshots load each file's diff
  when you expand it. **View file** shows the whole file as it was then.
- **Files:** every file in the latest snapshot; click one for its history.
- **Search:** *in content* finds snapshots that added or removed a text, for
  example an entity ID (case-sensitive). *In file names* finds snapshots that
  changed a file whose path contains the text.

## Tracked files

- `automations.yaml`, `scripts.yaml`, `scenes.yaml`
- `.storage/lovelace*` (dashboards)
- UI helpers: `.storage/input_*`, `.storage/counter`, `.storage/timer`, `.storage/schedule`

## Never tracked

`secrets.yaml`, `.storage/auth*`, `.storage/onboarding`, `.storage/cloud`, and any
file that looks like it contains a token, password, API key or client secret.
Such files are skipped with a warning in the log.

The configuration folder is mounted read-only: HomeRewind never changes it.

## Options

| Option | Default | Description |
| --- | --- | --- |
| `snapshot_interval` | `60` | Minutes between fallback snapshots (1 to 1440). |
| `watch_mode` | `auto` | How changes are detected: `inotify`, `polling` (checks every 5 seconds), or `auto` (inotify, polling if inotify fails). |

## Log output

At start the log shows which watch mode is active and that the web UI is up. After that it stays quiet
unless a snapshot created a commit, a file was skipped, or something failed. After each commit the last five snapshots are listed.
