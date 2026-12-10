# CLAUDE.md

Guidance for working on HomeRewind.

## Ground rules

- Everything in this repository (code, comments, docs, commit messages) is in English.
- The maintainer tests only by installing the add-on in Home Assistant straight
  from this GitHub repository. `main` must always build and install there, and
  CI must cover anything that can break the build (`addon-build` job).
- Tests use synthetic fixture files only. Never add real Home Assistant
  configuration, tokens or personal data to the repository.
- Bump `version` in `homerewind/config.yaml`, `homerewind/pyproject.toml` and
  `homerewind/src/homerewind/__init__.py` together, and add a
  `homerewind/CHANGELOG.md` entry. Home Assistant only offers an update when the
  `config.yaml` version changes.

## Layout

```
repository.yaml              Home Assistant add-on repository manifest
homerewind/                  The add-on folder (= Docker build context)
  config.yaml                Add-on manifest: arch, map, options/schema
  Dockerfile                 Image build; base image named explicitly (see below)
  run.sh                     Container entry point (bashio): execs `homerewind watch`
  DOCS.md, CHANGELOG.md      Shown in the Home Assistant add-on UI
  icon.png                   Store/app icon (128x128); source in docs/images/icon.svg
  translations/en.yaml       Option names and descriptions for the Configuration tab
  pyproject.toml             Python package, ruff and pytest config
  src/homerewind/
    cli.py                   argparse CLI: snapshot, watch, serve, log, diff, impact
    watcher.py               watchfiles event source, debounce, fallback timer
    snapshot.py              Mirror tracked files into the repo, commit changes
    tracking.py              Tracked patterns, hard-coded denylist, credential scan
    validate.py              YAML/JSON parse checks (accepts HA's !include etc.)
    gitrepo.py               Thin subprocess wrapper around git
    history.py               Git queries for the UI (log, diffs, search) and snapshot notes
    alerts.py                Deletion alert: persistent notification after mass deletions
    impact.py                Impact check: removed/renamed entities still referenced
    integration.py           Last-snapshot sensor (REST states) + snapshot event (WS)
    service.py               SnapshotService: lock shared by watcher and UI, attribution
    restore.py               Per-item parsing, comparison and restore via the HA API
    haapi.py                 HA client: REST + one-shot WebSocket via the Supervisor proxy
    web/app.py               FastAPI app: pages, htmx fragments, client IP guard
    web/server.py            uvicorn in a background thread
    web/templates/, static/  Jinja2 templates, style.css, vendored htmx.min.js
  tests/                     pytest; fixtures in conftest.py are synthetic
.github/workflows/ci.yml     ruff + pytest (3.12, 3.13), image build amd64/arm64
                             with CLI, watcher and web UI smoke tests
.github/ISSUE_TEMPLATE/      Bug/feature forms (warn against pasting secrets)
docs/images/                 README screenshots, demo.gif, icon source
docs/screenshots/            make_screenshots.py: synthetic demo history + Playwright
README.md, SECURITY.md       GitHub landing page, vulnerability reporting
```

- Screenshots and the GIF must come from `docs/screenshots/make_screenshots.py`
  (synthetic data only), never from a real installation. Re-run it after UI
  changes. Keep README options and `translations/en.yaml` in step with
  `config.yaml`.

## Architecture

- **Source:** Home Assistant's config folder, mapped read-only at
  `/homeassistant` (`map: homeassistant_config`, `read_only: true`).
- **Repository:** a plain git repo at `/data/repo` whose work tree mirrors the
  tracked files with the same relative paths. `/data` is the add-on's private,
  persistent storage and is part of Home Assistant backups.
- **Git:** called through `subprocess` (no GitPython). System and global git
  config are ignored; the repo-local identity is always
  `HomeRewind <homerewind@local>`.
- **Snapshot algorithm** (`snapshot.take_snapshot`):
  1. Abort without touching the repo if the source is missing, overlaps the
     repo, or contains zero tracked files (protects against an unmounted
     folder wiping the latest state).
  2. For each tracked file: parse check (skip this round and keep the last
     committed version on failure), then credential scan (never write; remove
     from the work tree if previously committed).
  3. Delete work tree files that are no longer tracked or that are denylisted.
  4. `git add --all`; commit only if something changed. The commit message
     lists added/modified/deleted files.
  5. Warnings are deduplicated across runs via `.git/homerewind-warnings.json`
     so the add-on log is not flooded every interval.
- **Denylist** (`tracking.py`): hard-coded, never configurable. Path patterns
  (`secrets.yaml`, `.storage/auth*`, `.storage/onboarding`, `.storage/cloud`,
  key/cert files) plus a content scan for credential-like keys (`*token`,
  `*password`, `*secret`, `*api_key`) with real values, and for JWTs. Values
  that are `!secret` references or empty are allowed. Err on the side of
  excluding: a false positive loses history for one file, a false negative
  leaks a credential into git.
- **Watcher** (`watcher.run_watch`, v0.2): `watchfiles` watches the config
  folder and `.storage` non-recursively in a background thread; events are
  filtered with `is_tracked`. Snapshot on start, then once tracked files were
  quiet for 10 s (max 60 s after the first change), plus a fallback snapshot
  every `snapshot_interval` minutes. `watch_mode: auto` switches to polling
  (5 s) if inotify fails. A missing watch path does not raise in watchfiles,
  it just yields nothing; the fallback covers that. The initial poll scan
  takes up to ~1 s, so tests wait before writing.
- **Web UI** (`web/`, v0.3): read-only browsing (rollback routes since v0.4), runs in the `watch` process via
  `--ui-port 8099` (uvicorn thread, access log off). Ingress (`ingress: true`,
  port 8099). `run.sh` passes `--ui-allow 172.30.32.2`, so only the Supervisor's
  ingress gateway is served. All links are relative to a `<base href>` built
  from a validated `X-Ingress-Path` header. htmx 2.0.11 is vendored (no CDN);
  CSP forbids inline script/style, so htmx runs with `includeIndicatorStyles`
  and `allowEval` off. User input reaches git only as validated snapshot ids
  (hex) and paths (`history.valid_path`, passed as `:(literal)` pathspecs).
- **Rollback** (`restore.py`, v0.4): per item, never by writing files.
  automations/scripts/scenes via `POST /api/config/<domain>/config/<id>`,
  helpers via WS `<domain>/update` (or `/create` if deleted), dashboards via WS
  `lovelace/config/save` (`url_path` from `.storage/lovelace_dashboards`).
  `homeassistant_api: true`; `http://supervisor/core` + `SUPERVISOR_TOKEN`.
  Flow: preview (diff now -> snapshot) with an HMAC token over
  sha/path/item/current digest (random per-process key) -> POST -> snapshot
  under the service lock -> re-check token (409 if the item changed) -> API
  call -> `SnapshotService.expect(path, Attribution)` so the next snapshot
  touching that path is authored by the ingress user (`X-Remote-User-*`).
  Refused: YAML tags (`!include`, `!secret`), credential-like content,
  `Sec-Fetch-Site` cross-site/same-site. Option `rollback` (default true).
- **Tracking scope** (v0.5): built-in patterns plus registries, zone, person.
  `extra_files` option -> repeated `--extra` CLI args, validated by
  `tracking.validate_extra` (relative, `.yaml`/`.yml`, no `..`, no hidden
  parts). `*` stays in one folder, `**/` spans folders (own matcher, not
  fnmatch). Denylist and credential scan apply to extras. `discover` skips
  files under symlinked folders. The watcher watches each extra pattern's
  static folder: flat, or recursively (second watchfiles thread) if the
  pattern has a wildcard folder. Extras and registries are not restorable.
- **Safety net** (v0.6): `alerts.Alerter` runs in the snapshot report
  callback; counts restorable items removed vs. the parent commit (via
  `restore.parse_items`) and posts `persistent_notification/create` at or
  above `alert_threshold` (skipped for attributed/restore commits; errors only
  logged). Notes: `git notes --ref=refs/notes/homerewind`, max 500 chars,
  control chars stripped, POST `/snapshot/{ref}/note` (same-origin check,
  303 to the ingress-relative URL). Notes never touch the work tree.
- **Impact check** (v0.7, `impact.py`): only for snapshots that modify or
  delete `.storage/core.entity_registry`. Registry entries are matched by
  their registry `id`: gone = removed, other `entity_id` = renamed; an id that
  another entry now uses is not a change. Consumers = every file of that
  snapshot except denylisted files, `.storage/core.*`, person and zone. Match
  is whole-token (`(?<![\w.])id(?!\w)`, plus `states.<id>`); restorable files
  report item names, others line numbers. Shown on the snapshot page;
  `ImpactNotifier` posts `persistent_notification/create` with id
  `homerewind_impact_<short>` (option `impact_notify`, default true; run.sh
  treats a missing option as true). Watch hooks run in order: reporter,
  Alerter, ImpactNotifier.
- **HA integration** (v0.8, `integration.py`, option `ha_integration`):
  no custom component. `sensor.homerewind_last_snapshot` via `POST
  /api/states/...` (not persistent: pushed on every WS (re)connect, i.e. after
  HA restarts, on commit and when the warning list changes). A daemon thread
  holds a WS `subscribe_events` for `homerewind_snapshot` (`HAClient.listen`,
  reconnect 5/10/30/60 s); each event runs `service.snapshot()` (shared lock),
  attaches `note` to the result or HEAD, fires `homerewind_snapshot_taken`.
  Requests within 5 s reuse the previous snapshot.
- **Attribution:** HA does not pass a user context when automations, scripts,
  scenes, helpers or dashboards are saved (config views reload without
  context; collection/lovelace WS handlers fire no user event; checked in core
  2026.2). Only restores done in HomeRewind are attributed; do not guess.
- **Logging contract:** the CLI prints to stdout only when a commit was made,
  and to stderr for new warnings and errors. `watch` adds one startup line
  naming the watch mode, one for the web UI and one for the HA integration. Output is unbuffered
  (`PYTHONUNBUFFERED`).
- **Exit codes:** 0 success (with or without commit), 1 git error, 2 snapshot
  aborted.

## Home Assistant build conventions (checked December 2026)

- `build.yaml` is no longer used. Since Supervisor 2026.04.0 the base image must
  be named in the Dockerfile `FROM` line (no `BUILD_FROM` default). We pin
  `ghcr.io/home-assistant/base-python:<py>-alpine<ver>-<release>`.
- HA no longer publishes updated Python 3.12 base images; the add-on runs on
  the 3.13 image while the package stays compatible with 3.12 (CI tests both).
- Supported arches are `aarch64` and `amd64` only (armhf, armv7, i386 dropped).
- Base images use s6-overlay v3, so `config.yaml` has `init: false` and
  `run.sh` runs as the container `CMD` via `#!/usr/bin/with-contenv bashio`.
- No `image:` key in `config.yaml`: Supervisor builds the image locally from
  this repository on install.
- References: <https://developers.home-assistant.io/docs/apps/configuration>,
  <https://developers.home-assistant.io/blog/2026/04/02/builder-migration/>.

## Commands

```sh
cd homerewind
pip install -e ".[dev]"
ruff check . && ruff format --check .
pytest
```

## Roadmap

- **v0.1:** CLI `snapshot` / `log` / `diff`, snapshot loop every
  `snapshot_interval` minutes, denylist, parse validation, abort rules.
- **v0.2: file watcher with debounce.** Replace polling with inotify (e.g.
  `watchfiles`) on the tracked paths; debounce bursts (HA rewrites `.storage`
  files in several steps) into one snapshot; keep a slow periodic snapshot as a
  fallback for missed events.
- **v0.3: web UI via ingress.** FastAPI + HTMX served through Home Assistant
  ingress (`ingress: true`, `panel_icon`): timeline of snapshots, per-file
  diffs, search. Read-only at first.
- **v0.4: rollback + user attribution.** Restore single items
  through the Home Assistant API (config mapping stays read-only), with
  preview, confirmation and a snapshot before each restore. Restores are
  credited to the ingress user. Event-based attribution of other changes is
  not possible (see Architecture).
- **v0.5: more tracking.** Registries (area, floor, label,
  category, device, entity), zones, persons; optional `extra_files`
  allowlist for the user's own YAML (packages). Denylist stays hard.
- **v0.6: safety net.** Deletion alerts in HA, snapshot notes.
- **v0.7: impact check.** Entities removed or renamed in the entity
  registry but still referenced in automations/scripts/scenes/helpers/
  dashboards/extra files: snapshot page box + HA notification.
- **v0.8 (current): HA sensor + snapshot event.**
  Next ideas: optional offsite push and pruning, v1.0.
