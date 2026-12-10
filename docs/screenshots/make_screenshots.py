"""Build a demo history from synthetic data and take the README screenshots.

Everything here is made up: the "home" below exists only in this script.
Run from the repository root with the add-on package installed
(``pip install -e "homerewind[dev]"``) and Playwright with Chromium available:

    python docs/screenshots/make_screenshots.py

Writes PNG files and ``demo.gif`` to ``docs/images/``. Needs git, Pillow, Python
3.12+ and a free port 8199.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from homerewind.gitrepo import GitRepo
from homerewind.history import set_note
from homerewind.snapshot import Attribution, take_snapshot

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "images"
PORT = 8199

# --- Synthetic demo home ---------------------------------------------------

AUTOMATIONS = """\
- id: "1712000000001"
  alias: Hallway light on motion
  mode: restart
  triggers:
    - trigger: state
      entity_id: binary_sensor.hallway_motion
      to: "on"
  conditions:
    - condition: sun
      after: sunset
  actions:
    - action: light.turn_on
      target:
        entity_id: light.hallway
      data:
        brightness_pct: {brightness}
    - wait_for_trigger:
        - trigger: state
          entity_id: binary_sensor.hallway_motion
          to: "off"
          for: "00:0{delay}:00"
    - action: light.turn_off
      target:
        entity_id: light.hallway
- id: "1712000000002"
  alias: Good morning
  triggers:
    - trigger: time
      at: "{wake}"
  conditions:
    - condition: time
      weekday: [mon, tue, wed, thu, fri]
  actions:
    - action: cover.open_cover
      target:
        entity_id: cover.bedroom_blinds
    - action: climate.set_temperature
      target:
        entity_id: climate.living_room
      data:
        temperature: 21
"""

EXTRA_AUTOMATIONS = """\
- id: "1712000000003"
  alias: Notify when the washing machine is done
  triggers:
    - trigger: state
      entity_id: sensor.washing_machine_status
      to: idle
  actions:
    - action: notify.notify
      data:
        message: The laundry is ready.
- id: "1712000000004"
  alias: Turn off the TV at midnight
  triggers:
    - trigger: time
      at: "00:00:00"
  actions:
    - action: media_player.turn_off
      target:
        entity_id: media_player.living_room_tv
- id: "1712000000005"
  alias: Water the plants reminder
  triggers:
    - trigger: time
      at: "18:00:00"
  conditions:
    - condition: numeric_state
      entity_id: sensor.balcony_soil_moisture
      below: 20
  actions:
    - action: notify.notify
      data:
        message: The balcony plants need water.
"""

SCRIPTS = """\
movie_time:
  alias: Movie time
  sequence:
    - action: light.turn_off
      target:
        entity_id: light.hallway
    - action: scene.turn_on
      target:
        entity_id: scene.living_room_dim
"""

SCENES = """\
- id: "1712000000101"
  name: Living room dim
  entities:
    light.living_room_ceiling:
      state: "on"
      brightness: 60
"""


def storage(key: str, data: object, version: int = 1) -> str:
    return json.dumps({"version": version, "minor_version": 1, "key": key, "data": data}, indent=2)


def lovelace(title_cards: list[dict]) -> str:
    return storage(
        "lovelace",
        {"config": {"views": [{"title": "Home", "path": "home", "cards": title_cards}]}},
    )


CARDS = [
    {"type": "tile", "entity": "light.hallway"},
    {"type": "tile", "entity": "climate.living_room"},
    {"type": "thermostat", "entity": "climate.living_room"},
]

REGISTRY_ENTITIES = [
    ("e01", "light.hallway", "Hallway light"),
    ("e02", "binary_sensor.hallway_motion", "Hallway motion"),
    ("e03", "climate.living_room", "Living room thermostat"),
    ("e04", "cover.bedroom_blinds", "Bedroom blinds"),
    ("e05", "light.living_room_ceiling", "Living room ceiling"),
    ("e06", "sensor.washing_machine_status", "Washing machine"),
]


def registry(entities: list[tuple[str, str, str]]) -> str:
    items = [
        {"id": rid, "entity_id": eid, "original_name": name, "platform": "demo"}
        for rid, eid, name in entities
    ]
    # HA writes one JSON object per line; keep it readable the same way.
    body = ",\n".join("    " + json.dumps(i) for i in items)
    return (
        '{\n  "version": 1,\n  "minor_version": 15,\n  "key": "core.entity_registry",\n'
        f'  "data": {{\n   "entities": [\n{body}\n   ]\n  }}\n}}\n'
    )


def helpers(items: list[dict]) -> str:
    return storage("input_boolean", {"items": items})


# --- History ----------------------------------------------------------------

STEPS: list[dict] = []


def step(hours_ago: float, note: str | None = None, author: str | None = None):
    def deco(fn):
        STEPS.append({"hours": hours_ago, "fn": fn, "note": note, "author": author})
        return fn

    return deco


def write(base: Path, rel: str, content: str) -> None:
    path = base / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def automations(brightness: int = 80, delay: int = 2, wake: str = "06:45:00", extra=True) -> str:
    text = AUTOMATIONS.format(brightness=brightness, delay=delay, wake=wake)
    return text + (EXTRA_AUTOMATIONS if extra else "")


@step(26 * 24)
def initial(base: Path) -> None:
    write(base, "configuration.yaml", "default_config:\n")
    write(base, "automations.yaml", automations())
    write(base, "scripts.yaml", SCRIPTS)
    write(base, "scenes.yaml", SCENES)
    write(base, ".storage/lovelace", lovelace(CARDS))
    write(base, ".storage/input_boolean", helpers([{"id": "guest_mode", "name": "Guest mode"}]))
    write(base, ".storage/core.entity_registry", registry(REGISTRY_ENTITIES))


@step(9 * 24)
def add_vacation(base: Path) -> None:
    write(
        base,
        ".storage/input_boolean",
        helpers(
            [
                {"id": "guest_mode", "name": "Guest mode"},
                {"id": "vacation_mode", "name": "Vacation mode", "icon": "mdi:airplane"},
            ]
        ),
    )


@step(5 * 24, note="Before reworking the morning routine")
def dashboard(base: Path) -> None:
    write(
        base,
        ".storage/lovelace",
        lovelace([*CARDS, {"type": "tile", "entity": "cover.bedroom_blinds"}]),
    )


@step(3 * 24)
def morning(base: Path) -> None:
    write(base, "automations.yaml", automations(wake="07:15:00"))


@step(30)
def brightness(base: Path) -> None:
    write(base, "automations.yaml", automations(brightness=40, delay=5, wake="07:15:00"))


@step(26, author="Alex")
def restore_brightness(base: Path) -> None:
    write(base, "automations.yaml", automations(brightness=80, delay=2, wake="07:15:00"))


@step(5)
def rename_entity(base: Path) -> None:
    renamed = [
        (rid, "light.hallway_ceiling" if eid == "light.hallway" else eid, name)
        for rid, eid, name in REGISTRY_ENTITIES
    ]
    write(base, ".storage/core.entity_registry", registry(renamed))


@step(0.4)
def delete_automations(base: Path) -> None:
    write(
        base, "automations.yaml", automations(brightness=80, delay=2, wake="07:15:00", extra=False)
    )


def build(source: Path, repo: Path) -> dict[str, str]:
    """Run the steps; return step name -> commit sha."""
    shas: dict[str, str] = {}
    git = GitRepo(repo)
    now = time.time()
    for s in STEPS:
        s["fn"](source)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now - s["hours"] * 3600))
        os.environ["GIT_AUTHOR_DATE"] = os.environ["GIT_COMMITTER_DATE"] = stamp
        attribute = None
        if s["author"]:
            who = s["author"]

            def attribute(paths: list[str], who: str = who) -> Attribution:
                return Attribution(
                    name=who,
                    email="demo@homeassistant.local",
                    subject="Restore automation 'Hallway light on motion' from snapshot",
                    details=f"Restored by {who} through HomeRewind.",
                )

        take_snapshot(source, repo, attribute=attribute)
        sha = git.run("rev-parse", "HEAD").stdout.strip()
        shas[s["fn"].__name__] = sha
        if s["note"]:
            set_note(git, sha, s["note"])
    for var in ("GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE"):
        os.environ.pop(var, None)
    return shas


# --- Screenshots ------------------------------------------------------------


def wait_for(url: str) -> None:
    for _ in range(100):
        try:
            urllib.request.urlopen(url, timeout=1)  # noqa: S310 - local demo server
            return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError(f"{url} did not come up")


def capture(page, name: str, scheme: str, max_height: int = 1000) -> Path:
    """Screenshot down to the footer, so short pages have no blank space."""
    page.wait_for_load_state("networkidle")
    time.sleep(0.2)
    bottom = page.evaluate(
        "Math.ceil(document.querySelector('footer').getBoundingClientRect().bottom"
        " + window.scrollY + 8)"
    )
    path = OUT / f"{name}-{scheme}.png"
    page.screenshot(
        path=str(path),
        full_page=True,
        clip={"x": 0, "y": 0, "width": 1100, "height": min(bottom, max_height)},
    )
    return path


def open_review(page, item: str) -> None:
    review = re.compile("review", re.I)
    row = page.locator("li", has_text=item).filter(has=page.locator("a", has_text=review))
    row.last.locator("a", has_text=review).first.click()


def shoot(shas: dict[str, str]) -> None:
    from playwright.sync_api import sync_playwright

    base = f"http://127.0.0.1:{PORT}/"
    OUT.mkdir(parents=True, exist_ok=True)
    # Ingress headers the Supervisor would add; the name shows up on restores.
    headers = {"X-Remote-User-Id": "demo", "X-Remote-User-Display-Name": "Alex"}
    frames: list[Path] = []
    with sync_playwright() as pw:
        # PLAYWRIGHT_CHROMIUM lets you point at an installed Chromium binary.
        exe = os.environ.get("PLAYWRIGHT_CHROMIUM")
        browser = pw.chromium.launch(executable_path=exe) if exe else pw.chromium.launch()
        for scheme in ("light", "dark"):
            ctx = browser.new_context(
                viewport={"width": 1100, "height": 700},
                device_scale_factor=2,
                color_scheme=scheme,
                extra_http_headers=headers,
            )
            page = ctx.new_page()

            page.goto(base)
            timeline = capture(page, "timeline", scheme, 820)
            page.goto(base + f"snapshot/{shas['brightness']}")
            diff = capture(page, "diff", scheme, 900)
            page.goto(base + f"snapshot/{shas['rename_entity']}")
            capture(page, "impact", scheme, 900)
            page.goto(base + "?q=light.hallway&mode=content")
            capture(page, "search", scheme, 820)
            page.goto(base + f"restore?ref={shas['morning']}&path=automations.yaml")
            restore_list = capture(page, "restore-list", scheme)
            # The motion automation was later changed (40 %) and restored (80 %):
            # going back to the 40 % version shows a real red/green preview.
            page.goto(base + f"restore?ref={shas['brightness']}&path=automations.yaml")
            open_review(page, "Hallway light on motion")
            preview = capture(page, "restore-preview", scheme, 1100)
            if scheme == "light":
                frames = [timeline, diff, restore_list, preview]
            ctx.close()
        browser.close()
    make_gif(frames, OUT / "demo.gif")


def make_gif(frames: list[Path], target: Path) -> None:
    """Slide show of the given screenshots at half resolution."""
    from PIL import Image

    images = []
    for path in frames:
        img = Image.open(path).convert("RGB")
        img = img.resize((img.width // 2, img.height // 2), Image.LANCZOS)
        canvas = Image.new("RGB", (1100, 550), (250, 250, 250))
        canvas.paste(img.crop((0, 0, 1100, min(img.height, 550))), (0, 0))
        images.append(canvas.quantize(colors=128, method=Image.Quantize.MEDIANCUT))
    images[0].save(
        target, save_all=True, append_images=images[1:], duration=2600, loop=0, optimize=True
    )


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "homeassistant"
        repo = Path(tmp) / "repo"
        shas = build(source, repo)
        env = dict(os.environ, SUPERVISOR_TOKEN="demo-not-a-token")  # noqa: S106
        server = subprocess.Popen(  # noqa: S603
            [
                sys.executable,
                "-m",
                "homerewind",
                "--source",
                str(source),
                "--repo",
                str(repo),
                "serve",
                "--ui-host",
                "127.0.0.1",
                "--ui-port",
                str(PORT),
                "--rollback",
                "--ha-url",
                "http://127.0.0.1:9",
            ],
            env=env,
        )
        try:
            wait_for(f"http://127.0.0.1:{PORT}/")
            shoot(shas)
        finally:
            server.terminate()
            server.wait(timeout=10)
    print(f"Screenshots written to {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
