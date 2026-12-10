# HomeRewind roadmap

HomeRewind goes from v0.6 to a public v1.0 in three more feature releases,
then gets promoted in the Home Assistant community. Each release is its own
pull request with tests and a changelog entry, and is live-tested in a real
Home Assistant install before the next one is merged.

_Last updated: December 2026._

## Principles

These hold for every release:

- The config folder stays read-only. Changes to Home Assistant go through its
  official API only.
- The denylist and the credential scan stay hard-coded and cannot be turned off.
- `main` always builds and installs; CI covers the image build.
- No breaking option changes after v1.0 without a major version.

## Done

| Version | Scope |
| --- | --- |
| v0.6 | Deletion alerts in Home Assistant, snapshot notes |
| v0.5 | Registries, zones, persons, `extra_files` (packages) |
| v0.4 | Per-item rollback through the Home Assistant API, ingress user attribution |
| v0.3 | Web UI in the sidebar: timeline, diffs, search |
| v0.2 | File watcher with debounce, fallback timer |
| v0.1 | CLI `snapshot` / `log` / `diff`, denylist, abort rules |

## v0.7 – Impact check (in progress)

**Goal:** warn before a removed or renamed entity silently breaks an
automation.

- Detect entities removed from the entity registry, and changed `entity_id`s,
  between two snapshots.
- Search the old ids in automations, scripts, scenes, dashboards and
  `extra_files`.
- Show hits as a warning box in the snapshot diff; for renames, suggest the new
  id.
- Optional persistent notification (option `impact_notify`, default on).

**Done when:** renaming a test entity used by a test automation produces a
notification within a minute, and the diff names the automation and the new
id. An unused entity triggers nothing.

**Risks:** ids built in templates (`'light.' ~ room`) cannot be found by text
search. Partial matches (`light.kitchen` in `light.kitchen_2`) need strict
word boundaries.

## v0.8 – Sensor and manual snapshot

**Goal:** make HomeRewind visible and controllable from Home Assistant itself.

- `sensor.homerewind_last_snapshot` (timestamp, commit, file count, open
  warnings), set through the REST API.
- Trigger a snapshot with the `homerewind_snapshot` event (for example from an
  automation before an update) or a button in the UI, optionally with a note.
- A persistent WebSocket connection to Home Assistant, with reconnect.

**Done when:** the sensor appears after start, updates after every commit and
comes back after a Home Assistant restart. An event fired from an automation
creates a snapshot with its note within 15 s.

**Risks:** sensors set through the REST API have no `unique_id`, cannot be
customised in the UI and disappear on a Home Assistant restart until the add-on
sets them again. A real `homerewind.snapshot` service needs a custom
integration and is out of scope here.

## v0.9 – Offsite push and housekeeping

**Goal:** the history survives a dead SD card, and the repository does not grow
without bound.

- Optional push after each commit to the user's own private remote (GitHub,
  Gitea, Forgejo) over SSH with a deploy key that the add-on generates; the
  public key is shown in the UI.
- Push failures never block a snapshot; retry with backoff; status in the v0.8
  sensor.
- Regular `git gc` and the repository size in the UI. Thinning old snapshots
  (for example one per day after 90 days) only as an option, off by default.

**Done when:** pushing to a test remote works and a dropped connection only
produces a warning. CI tests the push against a local bare repository. A
simulated year of changes stays below an agreed size.

**Risks:** with a push, data leaves the house: zones with coordinates, persons,
device names. The docs must say so plainly and require a private remote.
Thinning rewrites history and needs a force push, so it comes only after the
push is stable.

## v1.0 – Release

**Goal:** a stranger installs HomeRewind in under 10 minutes and understands
what it does without help.

- Add-on `icon.png` and `logo.png`; option descriptions in `translations/en.yaml`
  and `de.yaml`.
- README with screenshots, a short GIF (change, diff, rollback) and the
  my.home-assistant.io "Add repository" button.
- Complete DOCS.md with an FAQ: what is tracked, what never is, backups,
  privacy of the offsite push.
- Optional: pre-built images on GHCR so a Raspberry Pi does not build for
  minutes (open decision).
- Security review of all endpoints, upgrade test from 0.6, stable option names.

**Done when:** fresh installs on amd64 and aarch64 work without errors, two
weeks of continuous use without a bug, no open bug in the tracker.

**Risks:** polishing drags on. A fixed list is agreed up front; everything else
goes to 1.1.

## Release and promotion

1. **Beta (before v1.0, about two weeks):** 3–5 testers from the forum or
   Discord, ideally with a Raspberry Pi and a large config.
2. **Launch kit:** README with screenshots and GIF, install button, a 1–2
   minute demo video, issue templates.
3. **Launch day:** post in the Home Assistant community forum under
   "Share your Projects!" and on r/homeassistant.
4. **First two weeks:** answer questions and ship bugfix releases quickly.
5. **Afterwards:** reach out to Home Assistant YouTubers (English and German),
   open a PR to the awesome-home-assistant list.

HACS does not accept add-ons, so distribution runs through this add-on
repository and the install button.

Funding: Ko-fi and/or GitHub Sponsors via `.github/FUNDING.yml` and links in
README and DOCS.md. No features behind a paywall.

## Ideas after 1.0

Not committed; picked based on feedback.

| Idea | Value | Effort |
| --- | --- | --- |
| Companion integration (HACS) for a real `homerewind.snapshot` service and sensors with `unique_id` | high | medium |
| Automatic snapshot before Home Assistant updates | high | small |
| Readable dashboard diffs (cards instead of JSON) | high | large |
| Compare any two snapshots, not only with the parent | medium | small |
| More restore targets: blueprints, template helpers, groups | medium | medium |
| Export an item as YAML for sharing | medium | small |
| Translated UI (German first) | medium | medium |
| Change statistics per automation | low | small |
