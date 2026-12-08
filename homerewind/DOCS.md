# HomeRewind

HomeRewind keeps a git history of your Home Assistant configuration. Every
`snapshot_interval` minutes it copies the tracked files into a git repository
inside the add-on's own storage and commits whatever changed.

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
| `snapshot_interval` | `5` | Minutes between snapshots (1 to 1440). |

## Log output

The log stays quiet unless a snapshot created a commit, a file was skipped, or
something failed. After each commit the last five snapshots are listed.
