"""Project model and the per-shot payload builder for multi-shot (Multi-Mirror) films.

build_shots() is pure: it turns a project (shots, starting frames, characters) into one payload per
shot with the final prompt (character lock blocks appended), the ordered reference images and the
starting-frame source. A provider adapter then maps a payload onto the generator's request.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from .characters import VIEWS, CharacterBook, find_in_prompt, lock_block, normalize_text
from .errors import StudioError
from .references import ReferenceStore, valid_id

MAX_SHOTS = 30  # upstream builds stories of 1-30 shots
ASPECTS = ("16:9", "9:16", "1:1", "4:3", "3:4")
MIN_SECONDS, MAX_SECONDS = 4, 12


@dataclass(frozen=True)
class ProviderCaps:
    """What the active generator accepts. Reference limit: 5 images (Flash) or 8 (2.5)."""
    max_reference_images: int = 5
    supports_start_frame: bool = True
    supports_reference_images: bool = True


def validate_project(raw: dict, store: ReferenceStore, book: CharacterBook) -> dict:
    if not isinstance(raw, dict):
        raise StudioError(422, "bad_body", "Project must be an object.")
    shots_in = raw.get("shots") or []
    if not isinstance(shots_in, list) or len(shots_in) > MAX_SHOTS:
        raise StudioError(422, "bad_shots", f"A project can have at most {MAX_SHOTS} shots.")
    known_chars = {c["id"] for c in book.list()}

    def ref_or_none(value, field):
        if value in (None, ""):
            return None
        if not valid_id(value) or not store.exists(value) or store.get(value).kind != "start_frame":
            raise StudioError(422, "unknown_reference", f"{field} refers to a starting frame that was not uploaded.")
        return value

    shots = []
    for n, item in enumerate(shots_in, 1):
        if not isinstance(item, dict):
            raise StudioError(422, "bad_shots", f"Shot {n} must be an object.")
        chars = item.get("characters") or []
        if not isinstance(chars, list) or any(c not in known_chars for c in chars):
            raise StudioError(422, "unknown_character", f"Shot {n} names a character that does not exist.")
        seconds = item.get("seconds")
        if seconds is not None and not (isinstance(seconds, int) and MIN_SECONDS <= seconds <= MAX_SECONDS):
            raise StudioError(422, "bad_seconds", f"Shot {n}: seconds must be {MIN_SECONDS}-{MAX_SECONDS}.")
        shots.append({
            "title": normalize_text(item.get("title"), 60, f"Shot {n} title"),
            "prompt": normalize_text(item.get("prompt"), 4000, f"Shot {n} prompt"),
            "start_frame": ref_or_none(item.get("start_frame"), f"Shot {n} start frame"),
            "characters": list(dict.fromkeys(chars)),
            "seconds": seconds,
        })
    aspect = raw.get("aspect", "16:9")
    if aspect not in ASPECTS:
        raise StudioError(422, "bad_aspect", f"Aspect ratio must be one of: {', '.join(ASPECTS)}.")
    return {
        "title": normalize_text(raw.get("title"), 60, "Title"),
        "aspect": aspect,
        "opening_frame": ref_or_none(raw.get("opening_frame"), "Opening frame"),
        "chain_last_frame": bool(raw.get("chain_last_frame", False)),
        "auto_detect_characters": bool(raw.get("auto_detect_characters", True)),
        "shots": shots,
    }


class ProjectStore:
    EMPTY = {"title": "", "aspect": "16:9", "opening_frame": None, "chain_last_frame": False,
             "auto_detect_characters": True, "shots": []}

    def __init__(self, root: Path):
        self.path = Path(root) / "project.json"

    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else dict(self.EMPTY)
        except (OSError, ValueError):
            return dict(self.EMPTY)

    def save(self, project: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".proj-", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(project, fh, indent=1)
        os.replace(tmp, self.path)


def _ordered_images(character: dict) -> List[dict]:
    return sorted(character.get("images", []), key=lambda i: VIEWS.index(i["view"]))


def pick_references(characters: List[dict], limit: int) -> List[dict]:
    """One image per character first (face, then costume, then body), then fill up in book order."""
    chosen, spare = [], []
    for c in characters:
        imgs = _ordered_images(c)
        if imgs:
            chosen.append({"ref_id": imgs[0]["ref_id"], "character_id": c["id"], "view": imgs[0]["view"]})
            spare += [{"ref_id": i["ref_id"], "character_id": c["id"], "view": i["view"]} for i in imgs[1:]]
    return (chosen + spare)[:max(0, limit)]


def build_shots(project: dict, characters: List[dict], store: ReferenceStore,
                caps: ProviderCaps = ProviderCaps()) -> dict:
    book = {c["id"]: c for c in characters}
    order = [c["id"] for c in characters]
    warnings: List[str] = []
    shots: List[dict] = []

    def frame_ok(ref_id) -> bool:
        return bool(ref_id) and store.exists(ref_id)

    for n, scene in enumerate(project.get("shots", []), 1):
        prompt = scene.get("prompt", "")
        shot_warnings: List[str] = []
        if not prompt:
            shot_warnings.append("The prompt is empty.")

        # -- starting frame -------------------------------------------------------------
        start = {"source": "none", "ref_id": None, "from_shot": None}
        if frame_ok(scene.get("start_frame")):
            start = {"source": "scene", "ref_id": scene["start_frame"], "from_shot": None}
        elif n == 1 and frame_ok(project.get("opening_frame")):
            start = {"source": "opening", "ref_id": project["opening_frame"], "from_shot": None}
        elif n > 1 and project.get("chain_last_frame"):
            start = {"source": "chain", "ref_id": None, "from_shot": n - 1}
        if scene.get("start_frame") and not frame_ok(scene.get("start_frame")):
            shot_warnings.append("Its starting frame was deleted.")
        if start["ref_id"] and store.get(start["ref_id"]).aspect != project.get("aspect", "16:9"):
            shot_warnings.append(f"The starting frame is {store.get(start['ref_id']).aspect} but the film is "
                                 f"{project.get('aspect', '16:9')}; it may be cropped.")
        if start["source"] != "none" and not caps.supports_start_frame:
            shot_warnings.append("The generator does not support starting frames; it was dropped.")
            start = {"source": "none", "ref_id": None, "from_shot": None}

        # -- characters -----------------------------------------------------------------
        explicit = {cid for cid in scene.get("characters", []) if cid in book}
        mentioned = ({c["id"] for c in find_in_prompt(prompt, characters)}
                     if project.get("auto_detect_characters", True) else set())
        present = [cid for cid in order if cid in explicit or cid in mentioned]
        in_shot = [{"id": cid, "name": book[cid]["name"],
                    "source": "explicit" if cid in explicit else "mentioned"} for cid in present]
        for cid in present:
            if not book[cid].get("images"):
                shot_warnings.append(f"{book[cid]['name']} has no reference images; only the text lock is used.")

        # -- references -----------------------------------------------------------------
        refs: List[dict] = []
        if caps.supports_reference_images:
            candidates = pick_references([book[c] for c in present], 10 ** 6)
            candidates = [r for r in candidates if store.exists(r["ref_id"])]
            refs = candidates[:caps.max_reference_images]
            if len(candidates) > len(refs):
                shot_warnings.append(f"{len(candidates)} character images available; only {len(refs)} fit the "
                                     f"generator limit and were sent.")
        elif any(book[c].get("images") for c in present):
            shot_warnings.append("The generator does not accept reference images; only the text lock is used.")

        blocks = [lock_block(book[c]) for c in present]
        final_prompt = prompt + ("\n\n" + "\n\n".join(blocks) if blocks else "")
        shots.append({
            "index": n, "title": scene.get("title") or f"Shot {n}", "seconds": scene.get("seconds"),
            "prompt": prompt, "final_prompt": final_prompt, "start_frame": start,
            "characters": in_shot, "reference_images": refs, "warnings": shot_warnings,
        })
        warnings += [f"Shot {n}: {w}" for w in shot_warnings]

    return {"aspect": project.get("aspect", "16:9"), "shots": shots, "warnings": warnings,
            "caps": {"max_reference_images": caps.max_reference_images,
                     "supports_start_frame": caps.supports_start_frame,
                     "supports_reference_images": caps.supports_reference_images}}


def resolve_start_frame(shot: dict, store: ReferenceStore, chained: Dict[int, Path]) -> Optional[Path]:
    """Absolute image path for a shot's starting frame, or None. Chained frames come from `chained`
    (shot index -> extracted last-frame PNG) once the previous shot has rendered."""
    start = shot["start_frame"]
    if start["source"] in ("scene", "opening"):
        return store.path(start["ref_id"])
    if start["source"] == "chain":
        return chained.get(start["from_shot"])
    return None
