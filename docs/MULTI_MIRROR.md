# Multi-Mirror: starting frames and character consistency

"Multi-Mirror" in this project means the multi-shot film workflow (upstream calls it Creative Video /
Manuscript Video: a story split into 1-30 shots that are generated and stitched). Upstream already has one
character reference image, custom end frames and up to 5 reference images per clip on Flash (8 on 2.5).
AliaCineStudio adds what it lacks: **several named characters with locked traits**, **starting frames** (film
opening and per shot) and **last-frame chaining**.

Open it at `http://127.0.0.1:8765/studio/` (or start with `AliaCineStudio.exe --studio`). On the phone, the
connect screen has an "Open studio workspace" button.

## What is built and tested

| Feature | Where | Notes |
|---|---|---|
| Opening frame (shot 1) and per-shot starting frames | Starting frames tab, shot inspector | Drag and drop or browse, preview, aspect-ratio badge, replace / clear. A shot's own frame beats the opening frame and chaining |
| Last-frame chaining | Starting frames tab, "Chain shots" | Shot N+1 starts from the last frame of shot N. `studio/frames.py` extracts it with the bundled FFmpeg |
| Characters | Characters tab | Name, role/tag, up to 5 reference images (face / costume / body), locked visual traits (600 chars) |
| Character Visual Lock | automatic | A fixed text block is appended to every prompt in which the character appears (named in the prompt, or pinned on the shot). Preview it in the Characters tab |
| Reference image selection | automatic | One image per character first (face, then costume, then body), then the rest, capped at the generator's limit (default 5, set `ALIACINE_MAX_REFS` up to 8) |
| Aspect check | Starting frames tab | Warns when a frame's ratio differs from the film's |
| Storyboard and pipeline view | Storyboard / Pipeline tabs | Film strip with timecodes, prompt preview per shot, 5-stage pipeline |

Compose output (one entry per shot, `POST /api/studio/compose`):

```json
{
  "index": 2, "title": "Rooftop", "seconds": 8,
  "prompt": "Mara waits.",
  "final_prompt": "Mara waits.\n\n[CHARACTER LOCK - Mara (lead)]\nLocked visual traits: ...\n...[/CHARACTER LOCK]",
  "start_frame": {"source": "chain", "ref_id": null, "from_shot": 1},
  "characters": [{"id": "c1a2b3c4", "name": "Mara", "source": "mentioned"}],
  "reference_images": [{"ref_id": "0123456789abcdef", "character_id": "c1a2b3c4", "view": "face"}],
  "warnings": []
}
```

Files are stored in `%LOCALAPPDATA%\AliaCineStudio\references\` (never next to the exe): `start_frame\`,
`character\`, `index.json`, `characters.json`, `project.json`. Names are content hashes; uploaded file names
are only kept as a sanitized label.

## What is NOT wired yet: handing shots to the generator

The workspace prepares everything, but it does not yet submit shots to upstream's generation pipeline. I could
not read upstream's pipeline code or its request format, and I will not guess at it. Until it is wired:

1. Use **Copy all prompts** and paste each final prompt into the generator's Creative / Manuscript fields.
2. Upload the character's face image in the generator's own reference-image field (upstream supports one).

### How to finish it (one CI run)
1. Run the GitHub workflow. The `analyze` job dumps upstream's real API.
2. Download the **upstream-reports** artifact and send me `upstream-api.openapi.json` (and `upstream-api.md`).
3. I write `studio/adapter.py`: it maps a compose payload onto the generator's task request (starting frame as
   first frame, character images as references, lock block already in the prompt), calls it, polls progress into
   the Pipeline view, and uses `frames.extract_last_frame` for chaining. The interfaces it needs already exist:
   `ProviderCaps`, `build_shots`, `resolve_start_frame`, `extract_last_frame`.

## Limits (all enforced server-side)
Images: PNG, JPEG or WebP, 10 MB, 64-8192 px per side. 60 starting frames, 80 character images, 12 characters,
5 images per character, 30 shots per film, prompts 4000 characters. Uploads are checked by file signature and
header (no trust in the file name or content type), stored under a content hash, and every state-changing call
needs the `X-AliaCine-Client` header and a same-origin `Origin`.
