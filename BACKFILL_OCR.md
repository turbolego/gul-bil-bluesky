# Gul Bil 725-post OCR backfill runbook (for Kveita)

**Status:** 2027-01-02. This is the one-time historical backfill runbook for the
Gul Bil Bluesky bot. It turns the 725-post history into a complete
post-to-webcam mapping using OCR of the location line printed on webcam images.

For a different Hermes agent with more RAM (Kveita), follow this file end to end.
The current small machine (Intel Atom D525, 2 GB RAM, no SSE4/AVX) is **not**
suitable for the full 929 + 725 OCR pass; do not run the full batch there.

---

## 1. Goal and acceptance criteria

The bot posts an annotated webcam image but does **not** record the camera ID.
There are **725 posts** from **2025-07-30T14:54:39Z** through **2026-12-30T20:40:09Z**.

* **105 posts** are already log-confirmed from GitHub Actions logs
  (`data/log_known_105.json`; 100 have a Bluesky URI, 5 are log-only).
* **620 posts** have no log/camera and are currently `needs_review`.
* There are **929 Statens vegvesen cameras** in `data/map_markers.geojson`
  and `webcams/`; the bot's own `valid_webcam_ids.txt` has about 814 entries
  and is **not** the 929-camera universe.

The backfill must produce:

1. `data/webcam_ocr.json` — one record per one of the **929** webcam cameras:
   camera ID, downloaded/current still, OCR text from the top strip, the
   extracted location, any timestamp, OCR confidence, and status.
2. `data/ocr_matches.json` — one record per one of the **725** bot posts:
   post URI/time/image, OCR text/location, the matched webcam camera, score,
   runner-up, margin, method (`log` or `ocr`), status (`confirmed` or
   `review`), and enough detail to audit the match.
3. `data/posts_725.json` — all 725 posts, with the 105 log cameras preserved
   and the 620 no-log posts filled by OCR where confident.
4. `data/posts.json` — the 725-post curated list used by the scoreboard build,
   with a camera for every post.
5. `data/yellow_cars.geojson` and `data/meta.json` rebuilt from that list.
6. `data/backfill_ocr_report.json` — counts, confidence distribution,
   top cameras, unmatched/review items, validation result, and the exact
   command/workflow used.
7. A clean commit/push and a live Pages build showing **725 posts**, not 105.

Acceptance is **not** “the build succeeded”. It is:

* `data/posts.json` has 725 entries and **every entry has a non-empty camera**.
* Every camera in `data/posts.json` exists in `data/map_markers.geojson`.
* `data/posts_725.json` has 725 entries and **0 entries with
  `needs_review: true`** at the end (or a documented, explicit manual-review
  exception if the goal is deliberately not complete).
* The 105 log-confirmed posts keep their authoritative camera and, where
  present, their `run`/`index`; OCR must not overwrite them.
* `python3 scripts/validate_scoreboard_data.py ...` exits 0.
* `data/meta.json` says `posts: 725`, the correct `uniqueCameras`, and
  `mapMarkers: 929`; `data/yellow_cars.geojson` has one feature per camera
  with post counts that sum to 725.
* The live Pages site loads and shows 725 / the new camera count; the base map
  still has 929 markers and makes no Bluesky API call.

If any of those cannot be met, do **not** push a guessed 725. Leave the
unmatched posts in `needs_review`, report the queue, and fix OCR/crop/engine or
do the remaining matches manually.

---

## 2. Current state and source of truth

As of this runbook, the repository has:

| File | Current state | Role |
|---|---:|---|
| `data/posts_725.json` | 725 entries: 105 confirmed with camera, 620 `needs_review`/null camera | The post list; use this as the source of all 725 URIs, images, times, and text |
| `data/log_known_105.json` | 105 log rows; 100 with URI, 5 log-only; all with camera | Authoritative camera for the 105 log-known posts |
| `data/posts.json` | 105 entries | The scoreboard input today; this is **not** the full history |
| `data/map_markers.geojson` | 929 features, unique camera IDs, POINT geometry | Static map marker layer; committed, refreshed by `update-map-markers.yml` from Vegvesen OGC; no Bluesky at runtime |
| `webcams/<cameraId>.json` | 929 metadata files | Per-camera metadata |
| `data/yellow_cars.geojson` | 53 camera features today | Derived overlay from `data/posts.json`; will grow |
| `data/meta.json` | 105 posts / 53 cameras / 929 markers today | Derived summary; will be rebuilt |
| `data/ref_clip_embeddings.json` | CLIP cache, completeness not assumed | Optional validation only; OCR does not need it |
| `manual.html` | 725-post review page | Optional human fallback; not the source of truth |
| `ocr_batch.html`, `ocr_test.html`, `sample_top.png` | Temporary Tesseract.js test pages/sample | Useful proof OCR works; not part of the final data pipeline |

Important current facts:

* `data/posts_725.json` is already the complete 725-post list. Do **not**
  re-fetch 725 posts from Bluesky unless a URI/image/time is missing.
* The 105 log-known rows are authoritative. For the 100 rows with a URI, use
  the URI. For the 5 log-only rows, match to the feed post by timestamp
  (within 600 seconds) and/or OCR; do not invent a URI.
* The 105 log-known cameras were resolved from Actions logs using the run’s
  `head_sha` and the index into the webcam list **at that commit**. Do not
  re-derive them with the current `valid_webcam_ids.txt`; that file can change.
  If re-deriving is unavoidable, use the run’s `head_sha`, not `main`.
* `data/posts.json` currently has 105 entries because that is all that was
  recovered and matched. The 620 missing cameras are not “zero yellow cars”;
  they are unmatched.
* The public scoreboard currently says 105 posts / 53 cameras / 929 markers.
  After this backfill it should say 725 / the new unique-camera count / 929.
* The page loads `data/map_markers.geojson` as the base layer and
  `data/posts.json` through the build. It must not call the Bluesky API for
  markers. Keep that property.
* CLIP/SIFT matching exists (`scripts/backfill_clip.py`,
  `scripts/backfill_match.py`) and is useful as a tie-breaker, but it is not
  reliable enough to fill 620 posts by itself. CLIP on the 105 log-known posts
  was roughly 30% top-1 / 49% top-3 / 58% top-5; run-index + top-5 was worse.
  OCR of the printed location line is the required primary method.
* The 929 webcam stills are **current** images, not the exact historical image
  for each post. The top location line is stable; the timestamp is not. Match
  on the location line and ignore the timestamp for OCR matching.

---

## 3. Environment and prerequisites for Kveita

Recommended:

* Linux x86_64, Python **3.11** (the repository’s `pyproject.toml` pins
  `>=3.11,<3.12` for the bot; use 3.11 for compatibility), 8–16 GB RAM.
  A GPU is optional; OCR is CPU-friendly.
* `git`, `gh` authenticated, and write access to
  `https://github.com/turbolego/gul-bil-bluesky`.
* Tesseract OCR with English and, if available, Norwegian:
  `tesseract-ocr` and `tesseract-ocr-nob` on Debian/Ubuntu; `brew install
  tesseract tesseract-lang` on macOS. English is enough for the ASCII
  location line, but Norwegian text may improve `moh`, `retning`, `ferjekai`,
  etc.
* Python packages: `pytesseract`, `Pillow`, `numpy`, `opencv-python-headless`,
  and optionally `rapidfuzz` for fuzzy matching. RapidOCR/EasyOCR are optional
  fallbacks; they need more RAM and are not required if Tesseract works.
* Optional CLIP validation: `torch`, `torchvision`, `transformers`, and the
  cached `data/ref_clip_embeddings.json`. Do not install a large stack just for
  the backfill unless you need it.
* Working directories outside the Git tree, or add them to `.gitignore`:
  `work/refs`, `work/posts`, `work/ocr`. The 929 + 725 images are large;
  never commit them.

Do **not** run the full OCR on the 2 GB Atom. `rapidocr`/onnxruntime crashes
there with SIGILL because the CPU lacks SSE4/AVX, and browser Tesseract.js
batches can kill the browser harness (observed “no close frame”). Kveita with
more RAM should use a CLI/OCR script, not the browser harness.

Clone and branch:

```bash
git clone https://github.com/turbolego/gul-bil-bluesky.git
cd gul-bil-bluesky
git fetch origin
git checkout -b backfill/ocr-725
```

If the environment is already a clone, use the existing repo and branch; do not
commit directly to `main` unless the maintainer explicitly approves. A PR is
preferred; a direct `main` push is acceptable only for a solo/simple flow.

Create a Python environment:

```bash
python3.11 -m venv .venv-ocr
. .venv-ocr/bin/activate
pip install --upgrade pip
pip install pytesseract pillow numpy opencv-python-headless rapidfuzz
# optional fallbacks:
# pip install rapidocr-onnxruntime
# optional CLIP validation:
# pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
# pip install transformers
```

Check the tool:

```bash
tesseract --version
python3 -c "import pytesseract, PIL; print('ocr ok')"
```

If `tesseract` is missing, install it before proceeding. If `pytesseract` cannot
find the binary, set `pytesseract.pytesseract.tesseract_cmd` to the correct
path or fix `PATH`.

---

## 4. Inventory before changing anything

Record the current counts and preserve the current inputs:

```bash
git status --short
git fetch origin
git log -1 --oneline

python3 - <<'PY'
import json, os, collections
p = json.load(open('data/posts_725.json'))
print('posts_725', len(p))
print('confirmed', sum(1 for x in p if x.get('confirmed')))
print('review', sum(1 for x in p if x.get('needs_review')))
print('null camera', sum(1 for x in p if not x.get('camera')))
print('sources', collections.Counter(x.get('source') for x in p))
print('date range', min(x['at'] for x in p), max(x['at'] for x in p))
print('unique URIs', len({x['uri'] for x in p}))
print('fullsize', sum(1 for x in p if x.get('fullsize')))
print('thumb', sum(1 for x in p if x.get('thumb')))

k = json.load(open('data/log_known_105.json'))
print('log_known', len(k))
print('log_known with uri', sum(1 for x in k if x.get('uri')))
print('log_known with camera', sum(1 for x in k if x.get('camera')))

m = json.load(open('data/map_markers.geojson'))['features']
print('markers', len(m), 'unique', len({f['properties']['cameraId'] for f in m}))
print('webcam files', len([n for n in os.listdir('webcams') if n.endswith('.json')]))
PY
```

Expected on the current repo:

* `posts_725`: 725 entries, 105 confirmed, 620 review, 620 null camera,
  sources `log` (105) and `clip/unmatched` (620), date range
  `2025-07-30T14:54:39Z` → `2026-12-30T20:40:09Z`, 725 unique URIs, all
  have `fullsize`/`thumb`.
* `log_known_105`: 105 rows, 100 with URI, 105 with camera.
* `map_markers.geojson`: 929 features, 929 unique camera IDs; `webcams/` 929
  JSON files.

If these counts differ, stop and reconcile with the repository owner before
doing the OCR. The 725/929/105/620 numbers are the contract for this task.

Back up the current inputs:

```bash
mkdir -p backup
cp data/posts_725.json backup/posts_725.before.json
cp data/log_known_105.json backup/log_known_105.before.json
cp data/map_markers.geojson backup/map_markers.before.geojson
cp data/posts.json backup/posts.before.json
```

Do not modify `data/posts_725.json` until the OCR pipeline has a validated
holdout result (section 7).

---

## 5. Download the 929 webcam samples and OCR them

### 5.1 Download the stills

Use the **929** camera IDs from `data/map_markers.geojson`, not the 814-entry
`valid_webcam_ids.txt`. The image endpoint is:

```text
https://kamera.atlas.vegvesen.no/api/images/<cameraId>
```

It returns a JPEG (sometimes a different image format); validate the magic bytes
and size. Use 8–12 workers, retries, and a small delay if you see 429/5xx. Do
not use the `webkamera.atlas.vegvesen.no/public/kamera?id=...` HTML page; it is
JS-only and not needed.

Reference implementation sketch:

```python
import json, time, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

markers = json.load(open('data/map_markers.geojson'))['features']
cams = [f['properties']['cameraId'] for f in markers]
outdir = Path('work/refs')
outdir.mkdir(parents=True, exist_ok=True)

def download(cam):
    out = outdir / f'{cam}.jpg'
    if out.exists() and out.stat().st_size > 1000:
        return cam, True, 'cached'
    url = 'https://kamera.atlas.vegvesen.no/api/images/' + cam
    last = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'gul-bil-ocr-backfill/1.0'})
            with urllib.request.urlopen(req, timeout=60) as r:
                body = r.read()
            if len(body) < 1000:
                raise RuntimeError(f'small image {len(body)} bytes')
            # Accept JPEG/PNG/WebP magic; the API normally returns JPEG.
            if not (body.startswith(b'\xff\xd8') or body.startswith(b'\x89PNG') or body.startswith(b'RIFF')):
                raise RuntimeError('not an image')
            out.write_bytes(body)
            return cam, True, 'downloaded'
        except Exception as exc:
            last = exc
            time.sleep(1 + attempt)
    return cam, False, str(last)

with ThreadPoolExecutor(max_workers=8) as ex:
    results = list(ex.map(download, cams))

bad = [r for r in results if not r[1]]
print('downloaded', len(results) - len(bad), 'failed', len(bad))
if bad:
    print(bad[:20])
    # Do not proceed with a partial reference set unless every failed camera
    # has a documented manual/metadata fallback. Prefer fixing the download.
```

Keep the files in `work/refs/<cameraId>.jpg` (or `.png`/`.webp` if the server
returns another format). The filenames must be exactly the camera ID plus a
known extension; store the extension in `data/webcam_ocr.json`.

### 5.2 Crop and OCR the top strip

The proven sample is a **1024×96** crop of a **1024×576** webcam still: the top
16.7% (`96/576`). The text is:

```text
Fv118 Svinesund (68 moh - retning Halden) … 2027-01-02 14:41:05
```

The location part is before the timestamp/ellipsis; the timestamp changes and
must be stripped for matching. For post images, the dimensions are often around
1000×563; crop the same proportional top strip, then upscale the crop to
1024 px wide before OCR. The bot’s post images may have yellow annotation boxes;
the top strip is usually clean, but if the location line is obscured, try a few
crop heights (for example 12%, 16.7%, 20% of the image height) and keep the
best OCR result by confidence/text length.

Reference implementation sketch:

```python
import re, json, unicodedata
from pathlib import Path
from PIL import Image, ImageOps, ImageFilter
import pytesseract
from pytesseract import Output

TIMESTAMP_RE = re.compile(r'\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}')

def normalize(s):
    s = unicodedata.normalize('NFKC', s)
    s = s.replace('…', '...').replace('–', '-').replace('—', '-')
    s = re.sub(r'\s+', ' ', s).strip()
    return s

def parse_location(text):
    # Drop the trailing/any timestamp; keep the location text.
    text = TIMESTAMP_RE.sub(' ', text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    loc = ' '.join(lines)
    return loc, TIMESTAMP_RE.search(text)

def ocr_top(image_path, lang='eng', crop_fracs=(0.14, 0.167, 0.20)):
    im = Image.open(image_path).convert('RGB')
    w, h = im.size
    best = None
    for frac in crop_fracs:
        ch = max(48, int(round(h * frac)))
        crop = im.crop((0, 0, w, ch))
        # Upscale to 1024 wide for consistent OCR.
        if w != 1024:
            crop = crop.resize((1024, max(1, round(ch * 1024 / w))), Image.LANCZOS)
        # Mild preprocessing helps low-contrast camera overlays.
        crop = crop.convert('L')
        crop = ImageOps.autocontrast(crop)
        crop = crop.point(lambda p: 0 if p < 160 else 255)
        try:
            data = pytesseract.image_to_data(
                crop, lang=lang, config='--psm 6',
                output_type=Output.DICT
            )
            words = [t for t in data.get('text', []) if str(t).strip()]
            confs = [float(c) for c, t in zip(data.get('conf', []), data.get('text', []))
                     if str(t).strip() and str(c) not in ('-1', '-1.0')]
            text = ' '.join(words)
            conf = sum(confs) / len(confs) if confs else 0.0
        except Exception:
            text = pytesseract.image_to_string(crop, lang=lang)
            conf = 0.0
        candidate = {
            'text': text,
            'location': parse_location(text)[0],
            'timestamp': parse_location(text)[1].group(0) if parse_location(text)[1] else '',
            'crop_frac': frac,
            'crop_px': ch,
            'confidence': round(conf, 2),
            'word_count': len(words),
        }
        # Prefer high confidence, then more text, then the standard 16.7% crop.
        score = (conf, len(words), -abs(frac - 0.167))
        if best is None or score > best[0]:
            best = (score, candidate)
    return best[1]

# Example:
# rec = ocr_top('work/refs/0129001_1.jpg')
# print(rec)
```

Notes:

* Use `eng`; if `nob` is installed and the OCR text improves, try `nor`/`nob`
  only for the final pass. Do not let a language pack hallucinate a location.
* The `autocontrast`/threshold step is a starting point; if it hurts, fall back
  to the raw RGB crop. Record which preprocessing was used.
* Tesseract’s `image_to_data` confidence is word-level; average it, but also
  require a minimum number of words (for example ≥ 4) before accepting an OCR
  result. A single timestamp or a single word is not a location.
* If the top strip includes a border/score overlay, try the next crop fraction
  and keep the best. If all crops produce no usable text, mark the reference
  `status: review` and inspect the image manually; do not invent a location.
* The 929 reference set is the authority for OCR matching. If a camera’s top
  line cannot be read, you cannot OCR-match a post to that camera by location;
  either fix the crop/engine or use a manual lookup.

Write `data/webcam_ocr.json` as a list of records (or an object with a
`cameras` array). Suggested fields:

```json
{
  "cameraId": "0129001_1",
  "image": "work/refs/0129001_1.jpg",
  "imageExt": "jpg",
  "text": "Fv118 Svinesund (68 moh - retning Halden) ... 2027-01-02 14:41:05",
  "location": "Fv118 Svinesund (68 moh - retning Halden)",
  "timestamp": "2027-01-02T14:41:05Z",
  "normalized": "FV118 SVINESUND (68 MOH - RETNING HALDEN)",
  "cropFrac": 0.167,
  "cropPx": 96,
  "engine": "tesseract",
  "lang": "eng",
  "confidence": 91.4,
  "wordCount": 11,
  "status": "ok"
}
```

Require all 929 records. If some are `review`, list them and fix them before
matching. A reasonable initial gate is ≥ 95% `ok` and at least 900 usable
references; the exact gate should be set after inspecting the failures.

### 5.3 Validate the webcam OCR table

Check:

* 929 records; unique `cameraId`; every ID exists in `data/map_markers.geojson`.
* Every record has a non-empty `location` or is explicitly `review`.
* `text` and `location` are not just a timestamp.
* The OCR text contains a location-like token: `Svinesund`, `moh`, `retning`,
  `ferjekai`, `bom`, `døgnhvileplass`, a road number, or a camera code. Do not
  accept a generic “2027-01-02 14:41:05” as a location.
* No duplicate normalized locations that would make matching ambiguous; if
  duplicates exist, inspect whether the full line/road/direction distinguishes
  them. If they are truly identical for different cameras, those cameras need
  manual handling.
* The sample `0129001_1` should produce a usable location line; if the sample
  fails, the crop/engine is wrong.

---

## 6. Download the 725 post images

Use `data/posts_725.json` as the list. It has `fullsize` and `thumb` CDN URLs
for all 725. Prefer `fullsize`; fall back to `thumb` only if the full-size URL
fails and the thumb is acceptable for OCR (usually not; retry the full-size
first). The files are often WebP; PIL can read them, and Tesseract accepts the
in-memory image if you convert it. Save PNG/JPEG if your OCR tool needs a path.

Reference implementation sketch:

```python
import json, time, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

posts = json.load(open('data/posts_725.json'))
outdir = Path('work/posts')
outdir.mkdir(parents=True, exist_ok=True)

def download(p):
    rkey = p['uri'].rsplit('/', 1)[-1]
    out = outdir / f'{rkey}.webp'
    if out.exists() and out.stat().st_size > 1000:
        return p['uri'], True, 'cached'
    last = None
    for url in [p.get('fullsize'), p.get('thumb')]:
        if not url:
            continue
        for attempt in range(4):
            try:
                req = urllib.request.Request(url, headers={'User-Agent': 'gul-bil-ocr-backfill/1.0'})
                with urllib.request.urlopen(req, timeout=60) as r:
                    body = r.read()
                if len(body) < 1000:
                    raise RuntimeError('small image')
                out.write_bytes(body)
                return p['uri'], True, 'downloaded'
            except Exception as exc:
                last = exc
                time.sleep(1 + attempt)
    return p['uri'], False, str(last)

with ThreadPoolExecutor(max_workers=8) as ex:
    results = list(ex.map(download, posts))

bad = [r for r in results if not r[1]]
print('downloaded', len(results) - len(bad), 'failed', len(bad))
if bad:
    print(bad[:20])
```

Expected: 725 images (105 log-known + 620 review). If any fail, retry with a
different URL/worker count; do not proceed with a missing image unless you can
fetch it from Bluesky (`getAuthorFeed`/`listRecords`) or mark it review.
The post images are not committed; only metadata/OCR results are.

---

## 7. OCR the 620 no-log posts and validate against the 105 log-known

This is the core matching step. Use the 105 log-known posts as a **holdout**
before applying the matcher to the 620.

### 7.1 OCR all 725 post images

For each post in `data/posts_725.json`:

1. Open `work/posts/<rkey>.webp` (or the downloaded extension).
2. OCR the top strip using the same crop fractions/preprocessing as the webcam
   references. Try 14%, 16.7%, 20%; choose the best by confidence/word count.
3. Parse the timestamp and location exactly as in section 5.2.
4. Store `postUri`, `rkey`, `at`, `text`, `location`, `timestamp`,
   `confidence`, `cropFrac`, `engine`, `status`.

The 105 log-known posts should be OCR’d too; they are not extra work, they are
the validation set. The 620 are the candidates for OCR assignment.

### 7.2 Build the reference index

From `data/webcam_ocr.json`, build:

* an exact/normalized lookup: normalized location → camera ID (and record if
  multiple cameras share it);
* a fuzzy list of `(normalized_location, cameraId, text)` for similarity
  matching;
* optionally a token set / first-token / camera-code index for speed.

Normalization should:

* Unicode-normalize (`NFKC`), uppercase;
* collapse whitespace, normalize dashes/ellipses;
* keep Norwegian characters (`ø`, `æ`, `å`) or map them consistently in both
  sides; do not strip them blindly;
* remove the timestamp;
* optionally keep a “core” version without the camera code/elevation for
  secondary matching, but use the full line as the primary key.

The printed line often starts with a camera code such as `Fv118`. If that code
is unique across the 929 references, use it as a strong exact key; if it is not
unique, use the full line. Do not assume the code equals the camera ID.

### 7.3 Match

For each post OCR location:

1. Try exact/normalized match against the reference index.
2. If no exact, compute similarity to all references (or a blocked subset if
   the code/place gives candidates). `difflib.SequenceMatcher(None, a, b).ratio()`
   is fine; `rapidfuzz.fuzz.ratio`/`token_set_ratio` is faster. Use the same
   metric for the holdout and the production run.
3. Take the top 5 candidates. Record `bestCamera`, `bestScore`, `runnerUp`,
   `runnerScore`, `margin = bestScore - runnerScore`.
4. Accept `confirmed` only when:
   * best score is above a threshold you validated on the 105 log-known posts
     (start around 0.82–0.88, tune upward as needed), **and**
   * margin is above a minimum (start around 0.03–0.05), **and**
   * the best candidate is not a duplicate/ambiguous reference, **and**
   * if CLIP/SIFT is available, either it agrees or you explicitly flag the
     case for review. Do not let a low-confidence CLIP vote override OCR.
5. If the post is ambiguous or the OCR is poor, leave it `review` with the top
   candidates. Do not assign a camera just because one has the highest score.

The 105 log-known validation is the gate:

* For the 100 rows with a URI, compare the OCR prediction to the log camera.
  Report top-1 and top-3 accuracy.
* For the 5 log-only rows, use the time match (≤600 s) and OCR; report separately.
* If top-1 is below about 90% or top-3 is below about 99%, do **not** apply the
  matcher to the 620. Improve the crop, preprocessing, language, normalization,
  or use the 929 references more carefully. Re-run the holdout.
* If the 105 holdout passes but the 620 has many `review`, that is expected:
  ambiguous posts go to manual review. Do not lower the threshold just to
  reduce the review count.

### 7.4 Optional CLIP/SIFT tie-breaker

`scripts/backfill_clip.py` and `scripts/backfill_match.py` are available.
Use them only to:

* produce a runner-up/second opinion;
* flag cases where OCR and CLIP/SIFT disagree;
* validate a suspicious OCR result.

Do not let CLIP fill a post with a low-confidence OCR result. The current CLIP
accuracy is not high enough to be the sole authority. If you use CLIP, the
ref cache must be complete for the 929 cameras; `data/ref_clip_embeddings.json`
completeness is not guaranteed. If the cache is incomplete, OCR alone is
preferable, or run the cache workflow in chunks first.

### 7.5 Write `data/ocr_matches.json`

Suggested schema per post:

```json
{
  "postUri": "at://did:plc:.../app.bsky.feed.post/...",
  "rkey": "...",
  "postAt": "2025-...Z",
  "postImage": "work/posts/...webp",
  "ocrText": "...",
  "ocrLocation": "...",
  "ocrTimestamp": "...",
  "ocrConfidence": 88.2,
  "method": "ocr",
  "camera": "3000618_1",
  "webcamCamera": "3000618_1",
  "webcamText": "...",
  "score": 0.93,
  "runnerUp": "3000619_1",
  "runnerScore": 0.81,
  "margin": 0.12,
  "status": "confirmed",
  "note": ""
}
```

For log-known posts, `method` should be `log` (or `log-time` for the 5
log-only rows) and the camera must come from `data/log_known_105.json`, not OCR.
For OCR-confirmed posts, `method` is `ocr`. For unresolved posts, `camera` is
null and `status` is `review`; include `candidates` (top 3–5) and the reason.

The file must cover all 725 posts, including review items, so the audit trail
is complete.

---

## 8. Merge the 725 posts and write the data files

### 8.1 Preserve the 105 log-known

Load `data/log_known_105.json`. Build:

* `known_by_uri`: rows with `uri` and `camera`.
* `known_by_time`: rows without a URI but with a camera and time.

For each `data/posts_725.json` entry:

* If its URI is in `known_by_uri`, set:
  `camera = known.camera`, `confirmed = true`, `needs_review = false`,
  `source = 'log'`, and preserve `run`/`index` from the log row if present.
* If it is not URI-keyed but is within 600 seconds of a log-only row, and it
  has no camera, set the log camera with `source = 'log-time'`; preserve
  `run`/`index` if available. If multiple log-only rows are within 600 s, mark
  review and inspect; do not guess.
* Otherwise leave the post for OCR.

Do not let OCR overwrite a log-known camera. If OCR strongly disagrees with a
log-known camera, record a discrepancy in the report and investigate; the log
is authoritative for those 105.

### 8.2 Apply OCR to the remaining 620

For each post in `data/ocr_matches.json` with `status: confirmed` and no
existing camera:

* set `camera`, `confirmed = true`, `needs_review = false`,
  `source = 'ocr'`;
* add `ocrText`, `ocrLocation`, `ocrConfidence`, `ocrScore`, `ocrRunnerUp`,
  `ocrMargin`, and maybe `ocrMethod`;
* keep the original `fullsize`/`thumb`/`text`/`at`/`uri`.

For `status: review`, leave `camera` null and `needs_review: true`, or use a
separate `review_candidates` field. Do not write a null-camera row into
`data/posts.json` if the build/validator requires a camera; instead keep it in
`posts_725.json` as review and complete it before the final build.

### 8.3 Write `data/posts_725.json` and `data/posts.json`

`data/posts_725.json` should remain a list of 725 objects with the original
fields plus the OCR/log fields. `data/posts.json` is the scoreboard input and
should be a list of objects containing at least:

```json
{
  "uri": "at://...",
  "camera": "3000618_1",
  "at": "2025-...Z",
  "source": "log|ocr",
  "run": "optional",
  "index": "optional"
}
```

Build it only from posts that have a camera. If any of the 725 still lacks a
camera, abort the final build and resolve those posts; do not write a
725-entry `posts.json` with nulls. The validator will reject missing cameras,
and the scoreboard should not display a partial 725 as if it were complete.

Pseudo-code:

```python
posts = json.load(open('data/posts_725.json'))
known = json.load(open('data/log_known_105.json'))
known_by_uri = {r['uri']: r for r in known if r.get('uri') and r.get('camera')}
known_by_time = [(r.get('time'), r['camera']) for r in known
                 if not r.get('uri') and r.get('camera')]

matches = {m['postUri']: m for m in json.load(open('data/ocr_matches.json'))}

for p in posts:
    k = known_by_uri.get(p['uri'])
    if k:
        p['camera'] = k['camera']
        p['confirmed'] = True
        p['needs_review'] = False
        p['source'] = 'log'
        for key in ('run', 'index'):
            if key in k:
                p[key] = k[key]
        continue
    # log-time for the 5 log-only rows
    if not p.get('camera'):
        best = None
        for t, cam in known_by_time:
            delta = abs((parse(t) - parse(p['at'])).total_seconds())
            if best is None or delta < best[0]:
                best = (delta, cam)
        if best and best[0] <= 600:
            # verify with OCR if available; if OCR disagrees strongly, review
            p['camera'] = best[1]
            p['confirmed'] = True
            p['needs_review'] = False
            p['source'] = 'log-time'
    m = matches.get(p['uri'])
    if m and m.get('status') == 'confirmed' and not p.get('camera'):
        p['camera'] = m['camera']
        p['confirmed'] = True
        p['needs_review'] = False
        p['source'] = 'ocr'
        p['ocrScore'] = m.get('score')
        p['ocrRunnerUp'] = m.get('runnerUp')
        p['ocrMargin'] = m.get('margin')

json.dump(posts, open('data/posts_725.json', 'w'), ensure_ascii=False, indent=1)

final = [{k: p.get(k) for k in ('uri', 'camera', 'at', 'source', 'run', 'index')}
         for p in posts if p.get('camera')]
assert len(final) == 725, len(final)
json.dump(final, open('data/posts.json', 'w'), ensure_ascii=False, separators=(',', ':'))
```

Check:

* `len(posts_725) == 725`; `len(posts) == 725`; all `camera` non-empty.
* All cameras exist in `map_markers.geojson`.
* The 105 log-known cameras are unchanged; the 5 log-only rows are mapped
  once, not duplicated.
* No duplicate URIs; timestamps sorted/unique; date range still
  `2025-07-30` → `2026-12-30`.
* `posts_725` `needs_review` count is 0 (or an explicit review queue remains
  and the final build is withheld).

### 8.4 Rebuild the scoreboard data

`scripts/build_scoreboard_data.py` reads `data/posts.json` and
`data/map_markers.geojson`, writes `data/yellow_cars.geojson` and
`data/meta.json`. It does not use the Bluesky API.

Before the final build, update its `sources`/`coverageNote` so the public
description says OCR, not CLIP. The current script says “CLIP image matching”
for the 620. Replace those strings with something like:

```python
"sources": {
  "posts": "Bluesky getAuthorFeed full history (725 posts) + OCR of the top location strip from 929 webcam samples; 105 log-known from GitHub Actions logs",
  "mapMarkers": "Statens vegvesen OGC API Features datex_3_1:CctvSimple; committed in data/map_markers.geojson and refreshed by .github/workflows/update-map-markers.yml",
  "cameraIndex": "valid_webcam_ids.txt line N == run log index N; OCR matches use data/webcam_ocr.json; CLIP is optional tie-breaker"
},
"coverageNote": ("Complete 725-post history from 2025-07-30 to 2026-12-30. "
                 "Camera IDs come from the 105 archived Actions-log posts and OCR "
                 "of the 620 no-log posts; the 929 map markers are separate "
                 "Statens vegvesen OGC metadata refreshed by update-map-markers.yml, not Bluesky.")
```

Then:

```bash
python3 scripts/build_scoreboard_data.py
python3 scripts/validate_scoreboard_data.py \
  --data-dir data \
  --webcams-dir webcams \
  --min-lat 54 --max-lat 72 \
  --min-lon 3 --max-lon 32
```

Check `data/meta.json`:

* `posts: 725`
* `uniqueCameras` equals the number of unique cameras in `posts.json`
* `mapMarkers: 929`
* `dateRange.start/end` match the 725-post range
* `topCameras` matches the top 20 counts
* `sources.posts` mentions OCR and the 105 log-known; `sources.mapMarkers`
  still says OGC/committed/no Bluesky.

Check `data/yellow_cars.geojson`:

* one Point feature per camera with posts;
* `count` sums to 725;
* `firstPost`/`lastPost` match the events;
* coordinates are in Norway bounds;
* every camera exists in `map_markers.geojson` and `webcams/`.

Write `data/backfill_ocr_report.json` with the run summary, including:

```json
{
  "mode": "ocr-725",
  "generatedAt": "...",
  "posts": 725,
  "logKnown": 105,
  "ocrConfirmed": 620,
  "review": 0,
  "uniqueCameras": 0,
  "webcamOcrRecords": 929,
  "webcamOcrOk": 0,
  "ocrHoldoutTop1": 0.0,
  "ocrHoldoutTop3": 0.0,
  "topCameras": [],
  "reviewUris": [],
  "validation": "OK"
}
```

Use the real numbers; do not fabricate them.

---

## 9. QA and live verification

Run these before committing:

```bash
python3 scripts/validate_scoreboard_data.py \
  --data-dir data --webcams-dir webcams \
  --min-lat 54 --max-lat 72 --min-lon 3 --max-lon 32

python3 - <<'PY'
import json, collections
posts = json.load(open('data/posts.json'))
p725 = json.load(open('data/posts_725.json'))
markers = {f['properties']['cameraId'] for f in json.load(open('data/map_markers.geojson'))['features']}
print('posts', len(posts), 'unique', len({p['uri'] for p in posts}))
print('null cameras', sum(1 for p in posts if not p.get('camera')))
print('missing markers', sorted({p['camera'] for p in posts} - markers)[:10])
print('posts_725', len(p725), 'review', sum(1 for p in p725 if p.get('needs_review')))
print('counts sum', sum(1 for _ in posts))
print('date range', min(p['at'] for p in posts), max(p['at'] for p in posts))
print('sources', collections.Counter(p.get('source') for p in posts))
PY
```

Then check the live site after the Pages build:

```bash
curl -fsSL https://turbolego.github.io/gul-bil-bluesky/data/meta.json | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["posts"], d["uniqueCameras"], d["mapMarkers"])'
curl -fsSL https://turbolego.github.io/gul-bil-bluesky/data/posts.json | python3 -c 'import json,sys; d=json.load(sys.stdin); print(len(d), sum(1 for x in d if not x.get("camera")))'
```

Also load `https://turbolego.github.io/gul-bil-bluesky/` in a real browser and
check:

* the leaderboard shows the new counts (top camera may change);
* “All cameras” still shows 929 base markers plus the yellow overlays;
* a marker click opens a popup with the correct place/road/count;
* no console errors from missing data/Bluesky calls;
* mobile layout is still usable.

If Pages still shows 105/53, check the latest Pages build commit, hard-reload,
and confirm `data/posts.json` is the 725 version. GitHub Pages can lag briefly
after a push; rebuild/trigger if needed. Do not assume the old build is the
new data.

---

## 10. Commit and push

Recommended branch/PR flow:

```bash
git status --short
git add BACKFILL_OCR.md \
  data/posts_725.json data/posts.json \
  data/webcam_ocr.json data/ocr_matches.json \
  data/yellow_cars.geojson data/meta.json \
  data/backfill_ocr_report.json \
  scripts/build_scoreboard_data.py
git diff --cached --stat
git commit -m "Backfill 725 Gul Bil posts with OCR camera matches"
git push -u origin backfill/ocr-725
gh pr create --fill
```

If direct `main` is approved:

```bash
git checkout main
git pull --ff-only
git add ...
git commit -m "Backfill 725 Gul Bil posts with OCR camera matches"
git push origin main
```

Do **not** commit `work/`, downloaded images, `/tmp` files, browser reports, or
large caches. The repository already contains `webcams/` metadata and
`data/ref_clip_embeddings.json`; those are committed data/cache files, not the
OCR images. Add `work/` to `.gitignore` if it lives inside the repo, or keep it
outside.

After push:

* confirm the GitHub Actions/Pages build starts and succeeds;
* verify `data/meta.json` and `data/posts.json` on the live URL;
* report the commit SHA, PR/merge status, live counts, and any remaining review
  items.

If the push is rejected because of a concurrent commit:

```bash
git fetch origin
git rebase origin/main
# resolve any conflicts, preferring the new backfill data and preserving
# log-known/run-index fields; then:
git push
```

Do not force-push over shared main without explicit agreement.

---

## 11. Future posts: make new metadata automatic

The 725 backfill is one-time. For future posts, do not rely on manual OCR every
time if the bot can log the camera.

Best option: have the bot workflow emit a small manifest with the camera and
post identity. For example, in `post.yml` or the bot script, after a successful
post write JSONL/artifact rows like:

```json
{"uri": "at://...", "at": "2027-01-03T...Z", "camera": "3000618_1", "run": "...", "index": 123}
```

The bot already knows the webcam index from its processing loop; the missing
piece is the Bluesky URI/post time. Where the bot has the URI/handle, include
it; where it does not, use the post time and camera, then match to
`getAuthorFeed` by timestamp. Upload the manifest as a small artifact from the
bot job; do not upload images.

Then update `backfill-new.yml` so that when
`Yellow Car Bot - YOLO26 Powered` completes, it:

1. downloads the new manifest/artifact;
2. merges the new rows into `data/posts_725.json` (log-known/authoritative)
   and `data/posts.json`;
3. rebuilds `data/yellow_cars.geojson`/`data/meta.json`;
4. runs the validator;
5. commits/pushes only if data changed;
6. uploads the report.

If the manifest is unavailable, `backfill-new.yml` can run the same OCR pipeline
on only the new posts using `data/webcam_ocr.json`; do not re-run the full 725
OCR on every new post. Keep `backfill-new.yml` under `concurrency` so overlapping
runs do not fight over `data/posts.json`.

Current `backfill-new.yml` uses CLIP `--new`. Replace or augment that path with
the manifest/OCR logic. The `post.yml` workflow currently has only
`contents: read`; the data-committing workflow (`backfill-new.yml`) needs
`contents: write`. Keep the bot job focused on posting, and let the separate
data workflow commit the result.

For a new post that cannot be matched immediately, keep it `needs_review` and
report it; do not commit a guessed camera. The same acceptance rules apply:
every row in `posts.json` must have a camera before the final build.

---

## 12. Troubleshooting

### OCR quality

* Try crops 12%, 16.7%, 20%; the top line may sit at a different height.
* Try `eng`, then `nob`/`nor` if installed. Keep the result with the best
  confidence/word count, not the longest hallucinated text.
* Preprocess: grayscale + autocontrast; optional threshold. If thresholding
  removes the text, use the grayscale/RGB crop.
* The post image may have yellow annotation boxes over the top line. Try a
  slightly lower/higher crop, or OCR a narrow horizontal band; if still blocked,
  mark review.
* Norwegian characters may OCR as `ø`→`o`, `æ`→`ae`, `å`→`a`. Normalize both
  sides consistently, but keep the original text for audit.
* A timestamp-only OCR result is not a location. Require location-like tokens
  and enough words.
* If a webcam reference is unreadable, fix that camera or mark it `review`; do
  not use a placeholder location. If many references fail, the crop/engine is
  wrong; fix before matching the 620.

### Matching ambiguity

* Same place/road/direction for multiple cameras: use the full line, camera
  code, road number, and orientation; if still ambiguous, review.
* OCR variants: use fuzzy matching, but require a margin. A single best score
  with a tiny margin is not enough.
* CLIP/SIFT disagreement: prefer OCR when the holdout is strong; flag and
  review otherwise. Do not let CLIP guess.
* The 105 log-known are the ground truth for the matcher. If they fail, the
  620 will fail; stop and improve.

### Downloads / APIs

* `https://kamera.atlas.vegvesen.no/api/images/<cameraId>` returns the still;
  validate image magic bytes and size. Add retries/backoff for 429/5xx.
* `data/posts_725.json` has `fullsize`/`thumb` CDN URLs; prefer `fullsize`.
  If a CDN URL fails, retry; if still missing, fetch from Bluesky
  `getAuthorFeed`/PDS `listRecords` or mark review. Do not use `searchPosts`
  for history; it is only a newest-100 search index in this environment.
* `getAuthorPosts` is not implemented; `getAuthorFeed` paginated and PDS
  `listRecords` are the reliable history paths. But the 725 list already
  exists; only fetch missing items.
* Map markers must come from `data/map_markers.geojson`/Vegvesen OGC, not
  Bluesky. Do not add a runtime Bluesky marker call.

### Old Atom / browser harness

* Do not run the full 929 + 725 OCR on the 2 GB Atom; `rapidocr`/onnxruntime
  SIGILLs (no SSE4/AVX), and browser Tesseract.js batches can disconnect with
  “no close frame”.
* If you must use a browser, use 5–10 images per page, a fresh session, and a
  local static server; write results to disk after each batch. Prefer a CLI
  OCR script on Kveita.
* `manual.html` is optional and not authoritative. It has an All-filter bug
  (`if (filter === 'all' && false)`) and headless checks have shown zero cards
  even when the JSON is available; use the CLI/JSON data for the backfill and
  the manual page only as a last-resort visual review.

### Git / CI

* `git push` rejections usually mean a concurrent commit; `git fetch`,
  `git rebase origin/main`, resolve, push. Do not rewrite shared history.
* The validator requires every `data/posts.json` row to have a camera and
  requires `data/map_markers.geojson` IDs to match `webcams/` filenames. If it
  fails, fix the data, not the validator.
* Do not commit images; keep the repository reasonably sized. Commit the OCR
  JSON metadata and derived scoreboard data.
* If Pages still shows old data, check the build commit and `data/meta.json`;
  Pages can lag. Trigger/rebuild if needed.

---

## 13. Final report template

When the backfill is done, report:

* commit SHA / PR and merge status;
* live URL and the live `data/meta.json` counts;
* `posts_725` 725 / 0 review (or the exact review queue);
* `posts.json` 725 / 0 null cameras;
* `data/webcam_ocr.json` 929 records / `ok` count / `review` count;
* `data/ocr_matches.json` 725 records / confirmed / review;
* 105 log-known preserved (including the 5 log-only);
* OCR holdout top-1/top-3 on the 105;
* unique cameras and top 10 cameras;
* validator result;
* files changed;
* any unresolved/ambiguous items and the next manual step.

Do not claim the 725 are complete unless `data/posts.json` has 725 entries,
every camera is non-empty, all cameras exist in the marker file, and the
validator passes. If the review queue is non-empty, say so plainly and leave
the final build uncommitted or the review rows clearly marked.