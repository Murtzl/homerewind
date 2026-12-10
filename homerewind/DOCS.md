# HomeRewind

HomeRewind keeps a git history of your Home Assistant configuration. It copies
the tracked files into a git repository inside the app's own storage and
commits whatever changed.

A snapshot is taken when the app starts and shortly after tracked files
change: once they have been quiet for 10 seconds, at the latest 60 seconds after
the first change. Saving an automation several times in a row therefore gives
one snapshot, not five. A slow fallback snapshot every `snapshot_interval`
minutes catches anything the file watcher missed.

## Getting started

1. On the **Info** tab, turn on **Show in sidebar** and click **Start**.
2. Open **HomeRewind** in the sidebar. The timeline already shows the first
   snapshot: the current state of everything HomeRewind tracks.
3. Change something, for example an automation, and save it. About 10 to 40
   seconds later (Home Assistant itself waits a few seconds before writing
   UI changes to disk) a new snapshot appears with exactly what you changed.

The defaults work for most installations. If you keep automations or
templates in your own YAML files (packages), add them under `extra_files` on
the **Configuration** tab.

## Web UI

Open **HomeRewind** in the Home Assistant sidebar (or **Open Web UI** on the
app page). The UI is only reachable through Home Assistant, so it uses your
Home Assistant login; by default only administrators see it.

The sidebar entry only appears if **Show in sidebar** is enabled on the
app's **Info** tab. Check this after installing or updating the app.

- **Timeline:** every snapshot, newest first, with the files it changed.
- **Snapshot:** a colored diff per file. Large snapshots load each file's diff
  when you expand it. **View file** shows the whole file as it was then.
- **Files:** every file in the latest snapshot; click one for its history.
- **Search:** *in content* finds snapshots that added or removed a text, for
  example an entity ID (case-sensitive). *In file names* finds snapshots that
  changed a file whose path contains the text.

## Notes

Every snapshot page has a **Note** field, for example "before reworking the
heating". Notes show up in the timeline, so you can find the state you want to
go back to. They are stored in the HomeRewind repository (part of backups) and
never change your configuration.

## Deletion alerts

If one snapshot removes `alert_threshold` or more automations, scripts,
scenes, helpers or dashboards (default 3), HomeRewind creates a notification in
Home Assistant listing what disappeared. Restores done in HomeRewind never
trigger it. Set `alert_threshold` to `0` to turn it off.

## Impact check

Home Assistant does not update automations, scripts, scenes or dashboards when
you delete an entity or change its entity id: they keep the old id and quietly
stop working. When a snapshot removes or renames entities in the entity
registry, HomeRewind searches the snapshot's automations, scripts, scenes,
helpers, dashboards and extra files for the old ids.

- The snapshot page shows a **Still in use** box listing each affected entity
  (with the new id if it was renamed) and the automations, dashboards or file
  lines that still use it. Entities that are no longer referenced anywhere are
  listed in a collapsed section.
- With `impact_notify` on (the default), Home Assistant gets a notification as
  well.

Only text references to the entity id are found (including `states.<id>` in
templates); device triggers that use a device id, and YAML outside tracked
files (e.g. `configuration.yaml` without `extra_files`), are not checked.

## Sensor and snapshot event

With `ha_integration` on (the default), HomeRewind keeps a sensor in Home
Assistant and listens for snapshot requests.

**`sensor.homerewind_last_snapshot`**: the time of the latest snapshot.
Attributes: `commit`, `subject`, `files_changed`, `files`, `author`,
`snapshots` (total count) and `warnings` (files currently skipped). The
app creates the sensor through the API, so it has no unique ID and cannot
be renamed in the UI; it is set again after every Home Assistant restart.

Example: notify when no snapshot was taken for a week.

```yaml
triggers:
  - trigger: template
    value_template: >
      {{ now() - as_datetime(states('sensor.homerewind_last_snapshot'))
         > timedelta(days=7) }}
actions:
  - action: persistent_notification.create
    data:
      message: HomeRewind has not taken a snapshot for a week.
```

**Event `homerewind_snapshot`**: takes a snapshot right away. The optional
`note` is attached to it (or to the latest snapshot if nothing changed).

```yaml
# First step of a script that reworks the heating
- event: homerewind_snapshot
  event_data:
    note: before reworking the heating
```

When done, HomeRewind fires `homerewind_snapshot_taken` with `commit`,
`committed` (whether anything changed) and, if it failed, `error`. Requests
within 5 seconds of each other share one snapshot.

## Restoring an item

On a snapshot, click **restore…** next to a file. HomeRewind lists the
automations, scripts, scenes, helpers or the dashboard in that file as they were
in the snapshot, marked *changed since*, *deleted since* or *unchanged*.

1. Click **review…** next to an item. You see what the restore would change:
   red is how it looks now, green how it will look.
2. Click **Restore this version** to confirm.

What happens then:

- HomeRewind first takes a snapshot of the current state, so the restore itself
  can be undone the same way.
- If the item changed after you opened the review, nothing is restored and you
  are asked to review again.
- The item is sent to Home Assistant through its API, exactly like saving it in
  the editor: Home Assistant checks it, writes the file and reloads. The config
  folder stays read-only for HomeRewind.
- The resulting snapshot names you as its author and says what was restored.

Limits:

- One item at a time. Items created after the snapshot are not removed.
- A dashboard is restored as a whole. Dashboard and resource lists
  (`lovelace_dashboards`, `lovelace_resources`) cannot be restored.
- A helper that was deleted is created again; Home Assistant derives its ID
  from the name, so its entity ID can differ if it was renamed before.
- Items that use `!include`, `!secret` or other YAML tags, and automations
  without an `id`, have to be restored by hand.

Set `rollback` to `false` to make the UI read-only.

Who made a change is only known for restores done in HomeRewind: Home
Assistant does not record which user saved an automation, script, scene,
helper or dashboard, so other snapshots have no author.

## Tracked files

- `automations.yaml`, `scripts.yaml`, `scenes.yaml`
- `.storage/lovelace*` (dashboards)
- UI helpers: `.storage/input_*`, `.storage/counter`, `.storage/timer`, `.storage/schedule`
- Registries: areas, floors, labels, categories, devices and entities
  (`.storage/core.area_registry`, `core.floor_registry`, `core.label_registry`,
  `core.category_registry`, `core.device_registry`, `core.entity_registry`),
  so renames, area and label assignments and disabled entities show up
- Zones and persons created in the UI (`.storage/zone`, `.storage/person`)
- Your own YAML files listed in `extra_files` (see below)

Registries, zones, persons and `extra_files` are versioned and searchable, but
cannot be restored from the UI.

### Extra files

`extra_files` takes patterns relative to the config folder, for example:

```yaml
extra_files:
  - packages/*.yaml
  - packages/**/*.yaml
  - templates.yaml
```

`*` matches within one folder, `**/` any number of folders. Only `.yaml` and
`.yml` files outside hidden folders can be added: `.storage` stays limited to the
files listed above. Invalid patterns are ignored with a warning in the log. The
denylist and the credential check apply to these files too, so a package with
a plain-text password is skipped (use `!secret`). Removing a pattern removes its
files from the next snapshot; their history stays.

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
| `rollback` | `true` | Allow restoring items from the web UI. `false` makes the UI read-only. |
| `extra_files` | `[]` | Additional YAML files to track, as patterns (see *Extra files*). |
| `alert_threshold` | `3` | Notify Home Assistant when a snapshot deletes this many items or more; `0` turns it off. |
| `impact_notify` | `true` | Notify Home Assistant when a snapshot removes or renames entities that are still referenced. |
| `ha_integration` | `true` | Keep `sensor.homerewind_last_snapshot` and take a snapshot when the `homerewind_snapshot` event is fired. |

## Log output

At start the log shows which watch mode is active and that the web UI is up
(and whether rollback is enabled). Every restore is logged with the user who
asked for it. After that it stays quiet
unless a snapshot created a commit, a file was skipped, or something failed. After each commit the last five snapshots are listed.

## Troubleshooting

**The sidebar entry is missing.** Turn on **Show in sidebar** on the **Info**
tab. Home Assistant can turn it off when the app is updated.

**A change does not show up.** Wait up to a minute: Home Assistant writes UI
changes with a delay, and HomeRewind waits until the files are quiet. If it
still does not appear, check the **Log** tab. A file is skipped while it
cannot be parsed (the last good version is kept), and a file that looks like
it contains a password, token or API key is never stored. Move such values to
`secrets.yaml` and use `!secret`.

**The log says `polling`.** inotify was not available, so HomeRewind checks
for changes every 5 seconds instead. This works the same, with slightly more
disk activity.

**A restore is refused.** The item uses `!include`, `!secret` or another YAML
tag, has no `id`, or looks like it contains a credential. Copy the old
version from the snapshot page (**view file**) and restore it by hand.

**Restore says the item changed.** Someone or something saved the item after
you opened the review. Open the review again and check the new preview.

## Your data

The history lives in the app's own storage (`/data/repo`, a plain git
repository) and is included in Home Assistant backups, so restoring a backup
restores the history too. Nothing is sent anywhere.

When you uninstall the app, Home Assistant can delete its storage, and with
it the history. To keep it, make a backup that includes HomeRewind first.

