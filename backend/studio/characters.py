"""Character sheets and the deterministic Character Visual Lock block."""
from __future__ import annotations

import json
import os
import re
import secrets
import tempfile
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from .errors import StudioError
from .references import ReferenceStore, valid_id

VIEWS = ("face", "costume", "body")
MAX_CHARACTERS = 12
MAX_IMAGES_PER_CHARACTER = 5
NAME_RE = re.compile(r"^[\w][\w .'\-]{0,39}$", re.UNICODE)
ID_RE = re.compile(r"^c[a-f0-9]{8}$")
_CTRL = re.compile(r"[\x00-\x1f\x7f]+")


def normalize_text(value: object, limit: int, field: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise StudioError(422, "bad_field", f"{field} must be text.")
    text = " ".join(_CTRL.sub(" ", value).split())
    if len(text) > limit:
        raise StudioError(422, "too_long", f"{field} may be at most {limit} characters.")
    return text


def validate_character(raw: dict, store: ReferenceStore) -> dict:
    if not isinstance(raw, dict):
        raise StudioError(422, "bad_body", "Character must be an object.")
    name = normalize_text(raw.get("name"), 40, "Name")
    if not NAME_RE.match(name):
        raise StudioError(422, "bad_name", "Name must be 1-40 characters: letters, digits, spaces, . ' -")
    role = normalize_text(raw.get("role"), 40, "Role")
    traits = normalize_text(raw.get("traits"), 600, "Locked visual traits")
    images_in = raw.get("images") or []
    if not isinstance(images_in, list) or len(images_in) > MAX_IMAGES_PER_CHARACTER:
        raise StudioError(422, "bad_images", f"A character can have at most {MAX_IMAGES_PER_CHARACTER} reference images.")
    images, seen = [], set()
    for item in images_in:
        ref_id = item.get("ref_id") if isinstance(item, dict) else None
        view = item.get("view", "face") if isinstance(item, dict) else None
        if not valid_id(ref_id) or view not in VIEWS:
            raise StudioError(422, "bad_images", f"Each image needs a ref_id and a view ({', '.join(VIEWS)}).")
        if not store.exists(ref_id) or store.get(ref_id).kind != "character":
            raise StudioError(422, "unknown_reference", "A character image refers to a file that was not uploaded.")
        if ref_id not in seen:
            seen.add(ref_id)
            images.append({"ref_id": ref_id, "view": view})
    return {"name": name, "role": role, "traits": traits, "images": images}


class CharacterBook:
    def __init__(self, root: Path, store: ReferenceStore):
        self.path = Path(root) / "characters.json"
        self.store = store

    def _load(self) -> List[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return [c for c in data if isinstance(c, dict) and ID_RE.match(str(c.get("id", "")))]
        except (OSError, ValueError, TypeError):
            return []

    def _save(self, items: List[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".chars-", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(items, fh, indent=1)
        os.replace(tmp, self.path)

    def list(self) -> List[dict]:
        return self._load()

    def get(self, char_id: str) -> dict:
        for item in self._load():
            if item["id"] == char_id:
                return item
        raise StudioError(404, "not_found", "Character not found.")

    def create(self, raw: dict) -> dict:
        items = self._load()
        if len(items) >= MAX_CHARACTERS:
            raise StudioError(409, "limit_reached", f"At most {MAX_CHARACTERS} characters are supported.")
        data = validate_character(raw, self.store)
        if any(i["name"].lower() == data["name"].lower() for i in items):
            raise StudioError(409, "duplicate_name", "A character with that name already exists.")
        item = {"id": "c" + secrets.token_hex(4), **data}
        items.append(item)
        self._save(items)
        return item

    def update(self, char_id: str, raw: dict) -> dict:
        items = self._load()
        data = validate_character(raw, self.store)
        for i, item in enumerate(items):
            if item["id"] == char_id:
                if any(o["id"] != char_id and o["name"].lower() == data["name"].lower() for o in items):
                    raise StudioError(409, "duplicate_name", "A character with that name already exists.")
                items[i] = {"id": char_id, **data}
                self._save(items)
                return items[i]
        raise StudioError(404, "not_found", "Character not found.")

    def delete(self, char_id: str) -> None:
        items = self._load()
        kept = [i for i in items if i["id"] != char_id]
        if len(kept) == len(items):
            raise StudioError(404, "not_found", "Character not found.")
        self._save(kept)


def lock_block(character: dict) -> str:
    """Deterministic text appended to every prompt in which the character appears."""
    role = f" ({character['role']})" if character.get("role") else ""
    views = [v for v in VIEWS if any(i["view"] == v for i in character.get("images", []))]
    lines = [f"[CHARACTER LOCK - {character['name']}{role}]"]
    if character.get("traits"):
        lines.append(f"Locked visual traits: {character['traits']}")
    if views:
        lines.append(f"Reference images attached: {', '.join(views)}")
    lines.append("Render this character with the same face, hair, outfit, colors and build in every shot. "
                 "Do not restyle or substitute them.")
    lines.append("[/CHARACTER LOCK]")
    return "\n".join(lines)


def find_in_prompt(prompt: str, characters: Iterable[dict]) -> List[dict]:
    """Characters whose name appears as a whole word in the prompt, in book order."""
    found = []
    for c in characters:
        if re.search(r"(?<!\w)" + re.escape(c["name"]) + r"(?!\w)", prompt, re.IGNORECASE | re.UNICODE):
            found.append(c)
    return found
