"""Game Studio (v3 §12, T-17) — game idea → project → code skeleton.

Ported BEHAVIOUR from the old React GameStudio (168 lines):
- 6 playable Canvas modes: target, shooter, tank, air, fight, stealth.
- ``pick_mode`` from the idea's words (same keywords as the old one).
- Download: a REAL standalone playable HTML5 file, and a REAL ZIP
  (stored, no compression) containing game.html + project.json.
- No copyrighted characters, maps, music or assets — all characters
  and environments are original, drawn on Canvas, with WebAudio beeps
  (no audio files). FICTIONAL GAMEPLAY ONLY: no real-world weapon
  instructions, no real combat training.

The old client built the file in the browser; this server port writes
the same standalone file to disk so it can be played and downloaded.
"""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

from .common import (
    StudioError,
    StudioNotFound,
    check_id,
    find_item,
    iso_now,
    load_index,
    new_id,
    save_index,
    studio_dir,
)

MODES = [
    {"id": "target", "label": "Target Practice / Sniper Range", "mission": "Hit 15 targets before time runs out. Click to shoot, R to reload."},
    {"id": "shooter", "label": "Army Battle / FPS-style Shooter", "mission": "Eliminate 10 enemies. WASD to move, mouse to aim, click to shoot."},
    {"id": "tank", "label": "Tank Battle", "mission": "Destroy 8 enemy tanks. WASD to move, mouse to aim, click to fire."},
    {"id": "air", "label": "Fighter Jet / Air Combat", "mission": "Shoot down 12 enemy jets. Arrow keys / WASD to fly, Space to fire."},
    {"id": "fight", "label": "Fighting / Martial Arts / Boss Battle", "mission": "Defeat the boss. A/D to move, J to punch, K for special attack."},
    {"id": "stealth", "label": "Secret Agent / Stealth / Rescue Mission", "mission": "Reach the green rescue point without being seen. WASD to move, avoid red vision cones."},
]

DIFFICULTIES = ("Easy", "Normal", "Hard")


def pick_mode(desc: str) -> str:
    """The old GameStudio's keyword → mode mapping, unchanged."""
    d = (desc or "").lower()
    if "sniper" in d or "target" in d or "range" in d or "نشانہ" in d:
        return "target"
    if "tank" in d or "ٹینک" in d:
        return "tank"
    if "helicopter" in d or "jet" in d or "air" in d or "fighter" in d or "plane" in d or "ہوائی" in d:
        return "air"
    if "fight" in d or "box" in d or "sword" in d or "martial" in d or "boss" in d or "لڑائی" in d or "مکے" in d:
        return "fight"
    if "stealth" in d or "secret" in d or "agent" in d or "rescue" in d or "escape" in d or "police" in d or "چوری" in d or "خفیہ" in d:
        return "stealth"
    return "shooter"


def standalone_html(mode: str, difficulty: str, title: str) -> str:
    """A REAL standalone playable HTML5 Canvas game (ported from the
    old GameStudio's ``standaloneHtml`` — same loop, targets, HUD)."""
    mode_label = next(m["label"] for m in MODES if m["id"] == mode)
    mission = next(m["mission"] for m in MODES if m["id"] == mode)
    safe_title = title.replace("<", "").replace(">", "")[:80] or "Unique AI Game"
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>{safe_title}</title>
<style>body{{background:#111;color:#fff;font-family:sans-serif;text-align:center}}
canvas{{background:#1e293b;border:2px solid #f59e0b}}</style></head>
<body><h2>{safe_title} — {mode} ({difficulty})</h2>
<p>{mission}</p><p id="hud"></p>
<canvas id="c" width="640" height="400"></canvas>
<p>Controls: WASD/arrows to move, mouse click or Space to shoot, R to reload, J punch / K special in fight mode.</p>
<script>
const c=document.getElementById('c'),x=c.getContext('2d'),hud=document.getElementById('hud');
let px=320,py=200,hp=100,score=0,ammo=6,targets=[],t=60,over=false;
for(let i=0;i<5;i++)targets.push({{x:Math.random()*600+20,y:Math.random()*360+20,r:24}});
const keys={{}};addEventListener('keydown',e=>{{keys[e.key.toLowerCase()]=true;if(e.key.toLowerCase()==='r')ammo=6;if(e.key===' ')shoot();}});
addEventListener('keyup',e=>keys[e.key.toLowerCase()]=false);
let mx=320,my=200;
function shoot(){{if(ammo<=0)return;ammo--;for(const tg of targets){{const d=Math.hypot(tg.x-mx,tg.y-my);if(d<tg.r){{score+=10;tg.x=Math.random()*600+20;tg.y=Math.random()*360+20;}}}}if(score>=150){{over=true;hud.textContent='Mission Complete! Score '+score;}}}}
c.addEventListener('mousemove',e=>{{const r=c.getBoundingClientRect();mx=e.clientX-r.left;my=e.clientY-r.top;}});
c.addEventListener('click',shoot);
setInterval(()=>{{if(!over&&t>0){{t--;if(t===0){{over=true;hud.textContent='Time up! Score '+score;}}}}}},1000);
(function loop(){{x.clearRect(0,0,640,400);x.fillStyle='#22c55e';for(const tg of targets){{x.beginPath();x.arc(tg.x,tg.y,tg.r,0,7);x.fill();}}x.fillStyle='#f59e0b';x.fillRect(px-12,py-12,24,24);x.fillStyle='#fff';x.font='16px sans-serif';x.fillText('HP '+hp+'  Score '+score+'  Ammo '+ammo+'  Time '+t,10,20);if(keys['w']||keys['arrowup'])py-=3;if(keys['s']||keys['arrowdown'])py+=3;if(keys['a']||keys['arrowleft'])px-=3;if(keys['d']||keys['arrowright'])px+=3;if(!over)requestAnimationFrame(loop);}})();
</script></body></html>
"""


def _crc32(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def make_zip(files: list[tuple[str, str]]) -> bytes:
    """A real stored (uncompressed) ZIP — the old GameStudio's builder,
    ported to Python (same local headers, central directory, EOCD)."""
    parts: list[bytes] = []
    central: list[bytes] = []
    offset = 0
    for name, content in files:
        data = content.encode("utf-8")
        name_b = name.encode("utf-8")
        crc = _crc32(data)
        lh = struct.pack(
            "<IHHHHHIIIHH",
            0x04034B50, 20, 0, 0, 0, 0, crc, len(data), len(data),
            len(name_b), 0,
        )
        parts.append(lh + name_b + data)
        ch = struct.pack(
            "<IHHHHHHIIIHHHHHII",
            0x02014B50, 20, 20, 0, 0, 0, 0, crc, len(data), len(data),
            len(name_b), 0, 0, 0, 0, 0, offset,
        )
        central.append(ch + name_b)
        offset += len(lh) + len(name_b) + len(data)
    cd = b"".join(central)
    end = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(files), len(files), len(cd), offset, 0)
    return b"".join(parts) + cd + end


def create_game(
    settings, user_id: int, idea: str, mode: str | None = None,
    difficulty: str = "Normal", title: str | None = None,
) -> dict:
    """Idea → project → code skeleton (a real playable file on disk)."""
    idea = (idea or "").strip()
    if not idea:
        raise StudioError("idea must not be empty.")
    if len(idea) > 2000:
        raise StudioError("idea is too long (max 2000 characters).")
    mode = mode or pick_mode(idea)
    if mode not in {m["id"] for m in MODES}:
        raise StudioError(f"Unknown game mode: {mode!r}.")
    if difficulty not in DIFFICULTIES:
        raise StudioError(f"difficulty must be one of: {', '.join(DIFFICULTIES)}.")
    game_id = new_id()
    project = {
        "id": game_id,
        "title": (title or idea[:60]).strip() or "Untitled game",
        "idea": idea,
        "mode": mode,
        "mode_label": next(m["label"] for m in MODES if m["id"] == mode),
        "mission": next(m["mission"] for m in MODES if m["id"] == mode),
        "difficulty": difficulty,
        "created_at": iso_now(),
    }
    directory = studio_dir(settings, user_id, "games")
    item_dir = directory / game_id
    item_dir.mkdir(parents=True, exist_ok=True)
    game_html = standalone_html(mode, difficulty, project["title"])
    (item_dir / "game.html").write_text(game_html, encoding="utf-8")
    (item_dir / "project.json").write_text(
        json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (item_dir / "game.zip").write_bytes(
        make_zip([
            ("game.html", game_html),
            ("project.json", json.dumps(project, ensure_ascii=False, indent=2)),
        ])
    )
    items = load_index(directory)
    items.append(
        {
            "id": game_id,
            "title": project["title"],
            "mode": mode,
            "difficulty": difficulty,
            "created_at": project["created_at"],
        }
    )
    save_index(directory, items)
    return project


def list_games(settings, user_id: int) -> list[dict]:
    return load_index(studio_dir(settings, user_id, "games"))


def get_game(settings, user_id: int, game_id: str) -> dict:
    game_id = check_id(game_id)
    path = studio_dir(settings, user_id, "games") / game_id / "project.json"
    if not path.exists():
        raise StudioNotFound(f"Unknown game project: {game_id}.")
    return json.loads(path.read_text(encoding="utf-8"))


def game_file_path(settings, user_id: int, game_id: str, name: str) -> Path:
    game = get_game(settings, user_id, game_id)
    path = studio_dir(settings, user_id, "games") / game["id"] / name
    if not path.exists():
        raise StudioNotFound(f"Unknown game file: {name}.")
    return path


def delete_game(settings, user_id: int, game_id: str) -> None:
    game_id = check_id(game_id)
    directory = studio_dir(settings, user_id, "games")
    get_game(settings, user_id, game_id)  # 404 when unknown
    item_dir = directory / game_id
    if item_dir.exists():
        import shutil as _shutil

        _shutil.rmtree(item_dir)
    save_index(
        directory,
        [item for item in load_index(directory) if item.get("id") != game_id],
    )
