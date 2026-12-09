# HomeRewind

Automatic version control and rollback for Home Assistant configuration.

HomeRewind is a Home Assistant add-on that keeps a git history of your
automations, scripts, scenes, dashboards and UI helpers, so you can see what
changed and when.

> **Status: v0.5.** Snapshots follow file changes, and a web UI in the Home
> Assistant sidebar shows the history, diffs and search. Single automations,
> scripts, scenes, helpers and dashboards can be restored from any snapshot
> through the Home Assistant API.

## Install

1. In Home Assistant, go to **Settings → Add-ons → Add-on Store**.
2. Open the **⋮** menu (top right) → **Repositories**.
3. Add `https://github.com/Murtzl/homerewind` and close the dialog.
4. Find **HomeRewind** in the store (reload the page if needed) and click **Install**.
   Home Assistant builds the image locally; this takes a few minutes.
5. Optionally change `snapshot_interval` on the **Configuration** tab.
6. Enable **Show in sidebar** on the add-on's **Info** tab.
7. Click **Start** and open the **Log** tab.

Supported architectures: `amd64`, `aarch64` (Home Assistant no longer supports
32-bit ARM or i386 add-ons).

### Updating

After a new version is pushed, open the add-on store, use **⋮ → Check for
updates**, and update HomeRewind like any other add-on. If the sidebar entry
is missing afterwards, enable **Show in sidebar** on the add-on's **Info** tab.

## What it does

Every `snapshot_interval` minutes (default 5) HomeRewind copies the tracked files
from your config folder into a git repository at `/data/repo` (the add-on's own
storage, included in Home Assistant backups) and commits whatever changed.
Your config folder is mounted **read-only**; restores go through Home
Assistant's own API, which validates and reloads the item.

**Tracked:** `automations.yaml`, `scripts.yaml`, `scenes.yaml`,
`.storage/lovelace*`, `.storage/input_*`, `.storage/counter`, `.storage/timer`,
`.storage/schedule`, the area/floor/label/category/device/entity registries,
`.storage/zone`, `.storage/person`, plus any YAML files you list in the
`extra_files` option (e.g. `packages/*.yaml`).

**Never tracked:** `secrets.yaml`, `.storage/auth*`, `.storage/onboarding`,
`.storage/cloud`, and any file that looks like it contains a token, password,
API key or client secret. This check is intentionally strict: a file is rather
left out than risk a credential in the history.

**Safety rules:**

- If the config folder is missing or contains no tracked files, the snapshot is
  aborted and nothing in the repository changes.
- Files that are not valid YAML/JSON (for example while Home Assistant is
  writing them) are skipped for that round; the last good version is kept.

The log stays quiet unless a commit was made, a file was skipped, or an error
occurred.

## Command line

Inside the add-on container (for example via the
[Advanced SSH & Web Terminal](https://github.com/hassio-addons/addon-ssh) add-on
with protection mode off: `docker exec -it addon_<id>_homerewind sh`):

```sh
homerewind snapshot          # take a snapshot now
homerewind log -n 20         # list snapshots, newest first
homerewind diff <commit>     # show what a snapshot changed
```

## Development

The Python package lives in the add-on folder (`homerewind/`), because Home
Assistant only uses that folder as the Docker build context.

```sh
cd homerewind
pip install -e ".[dev]"
ruff check . && ruff format --check .
pytest
```

CI runs ruff and pytest on Python 3.12 and 3.13 and builds the add-on image for
amd64 and arm64. See [CLAUDE.md](CLAUDE.md) for architecture notes.

## License

[MIT](LICENSE)
