"""Framework-free service behind the studio endpoints (so it can be tested without a web server)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping, Optional
from urllib.parse import urlparse

from . import __version__
from .characters import MAX_CHARACTERS, MAX_IMAGES_PER_CHARACTER, VIEWS, CharacterBook, lock_block, validate_character
from .errors import StudioError
from .multishot import ASPECTS, MAX_SECONDS, MAX_SHOTS, MIN_SECONDS, ProjectStore, ProviderCaps, build_shots, validate_project
from .references import KINDS, MAX_BYTES, MAX_DIM, MIN_DIM, ReferenceStore

CLIENT_HEADER = "x-aliacine-client"
CLIENT_VALUE = "studio"
_OFF = {"0", "off", "false", "no"}


def caps_from_env(env: Mapping[str, str]) -> ProviderCaps:
    try:
        limit = int(env.get("ALIACINE_MAX_REFS", "5"))
    except ValueError:
        limit = 5
    return ProviderCaps(
        max_reference_images=min(8, max(1, limit)),
        supports_start_frame=env.get("ALIACINE_START_FRAMES", "on").strip().lower() not in _OFF,
        supports_reference_images=env.get("ALIACINE_REFERENCE_IMAGES", "on").strip().lower() not in _OFF,
    )


class StudioService:
    def __init__(self, data_dir: Path, caps: Optional[ProviderCaps] = None):
        root = Path(data_dir) / "references"
        self.root = root
        self.store = ReferenceStore(root)
        self.book = CharacterBook(root, self.store)
        self.projects = ProjectStore(root)
        self.caps = caps or caps_from_env(os.environ)

    # -- request hygiene ---------------------------------------------------------------
    @staticmethod
    def check_client(method: str, headers: Mapping[str, str]) -> None:
        """State-changing calls need a custom header (forces a CORS preflight) and a same-origin Origin."""
        if method.upper() in ("GET", "HEAD", "OPTIONS"):
            return
        lowered = {k.lower(): v for k, v in headers.items()}
        if lowered.get(CLIENT_HEADER) != CLIENT_VALUE:
            raise StudioError(403, "client_header", "Missing or wrong X-AliaCine-Client header.")
        origin, host = lowered.get("origin"), lowered.get("host")
        if origin and origin != "null" and host and urlparse(origin).netloc != host:
            raise StudioError(403, "cross_origin", "Cross-origin requests are not allowed.")

    # -- info --------------------------------------------------------------------------
    def capabilities(self) -> dict:
        return {
            "brand": "AliaCineStudio", "version": __version__,
            "limits": {"max_upload_bytes": MAX_BYTES, "min_side": MIN_DIM, "max_side": MAX_DIM,
                       "max_shots": MAX_SHOTS, "max_characters": MAX_CHARACTERS,
                       "max_images_per_character": MAX_IMAGES_PER_CHARACTER, "views": list(VIEWS),
                       "seconds": [MIN_SECONDS, MAX_SECONDS], "kinds": list(KINDS),
                       "aspects": list(ASPECTS)},
            "provider": {"max_reference_images": self.caps.max_reference_images,
                         "supports_start_frame": self.caps.supports_start_frame,
                         "supports_reference_images": self.caps.supports_reference_images},
        }

    # -- references --------------------------------------------------------------------
    def upload(self, kind: str, data: bytes, filename: Optional[str]) -> dict:
        return self.store.add(kind, data, filename).as_dict()

    def list_refs(self, kind: Optional[str] = None) -> dict:
        if kind is not None and kind not in KINDS:
            raise StudioError(400, "bad_kind", "Unknown kind.")
        return {"references": [r.as_dict() for r in self.store.list(kind)]}

    def read_ref(self, ref_id: str):
        return self.store.read(ref_id)

    def delete_ref(self, ref_id: str) -> None:
        ref = self.store.get(ref_id)
        project = self.projects.load()
        used_by_project = ref.id == project.get("opening_frame") or any(
            s.get("start_frame") == ref.id for s in project.get("shots", []))
        used_by_character = any(i["ref_id"] == ref.id for c in self.book.list() for i in c.get("images", []))
        if used_by_project or used_by_character:
            raise StudioError(409, "in_use", "That image is still used by the project or a character. Remove it there first.")
        self.store.delete(ref_id)

    # -- characters / project / compose ------------------------------------------------
    def characters(self) -> dict:
        return {"characters": self.book.list()}

    def preview_lock(self, raw: dict) -> dict:
        """The exact Character Visual Lock text that will be appended to prompts."""
        return {"block": lock_block(validate_character(raw, self.store))}

    def get_project(self) -> dict:
        return self.projects.load()

    def put_project(self, raw: dict) -> dict:
        project = validate_project(raw, self.store, self.book)
        self.projects.save(project)
        return project

    def compose(self, raw: Optional[dict] = None) -> dict:
        project = validate_project(raw, self.store, self.book) if raw is not None else self.projects.load()
        return build_shots(project, self.book.list(), self.store, self.caps)
