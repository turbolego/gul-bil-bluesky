#!/usr/bin/env python3
"""
Build/update the cached CLIP embeddings for all 929 Vegvesen webcam refs.

The cache is a JSON file mapping camera ID -> normalized CLIP image embedding.
It lets the one-time 725-post backfill and the new-post workflow avoid
re-embedding 929 refs on every run.  Run it in chunks (see
.github/workflows/clip-refs-cache.yml) so each GitHub job stays short.

Usage:
  python scripts/clip_refs_cache.py --start 0 --end 200
  python scripts/clip_refs_cache.py --update     # all missing refs
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import torch
from transformers import CLIPModel, CLIPProcessor

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backfill_match as bm

HERE = Path(__file__).resolve().parent.parent
CACHE = HERE / "data" / "ref_clip_embeddings.json"
MODEL = "openai/clip-vit-base-patch32"
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
TEMP = bm.TEMP / "cache_refs"


def log(msg):
    print(msg, flush=True)


def load_cache():
    if CACHE.exists():
        try:
            cache = json.loads(CACHE.read_text(encoding="utf-8"))
            if cache.get("model") == MODEL and isinstance(cache.get("vectors"), dict):
                return cache
        except Exception as exc:  # noqa: BLE001
            log(f"cache unreadable, rebuilding: {exc}")
    return {"model": MODEL, "dim": 512, "vectors": {}}


def embed_paths(paths, model, processor, batch_size=16):
    vectors = []
    t0 = time.time()
    for i in range(0, len(paths), batch_size):
        batch = []
        for p in paths[i:i + batch_size]:
            with Image.open(p) as im:
                batch.append(im.convert("RGB"))
        inputs = processor(images=batch, return_tensors="pt").to(DEVICE)
        with torch.no_grad():
            feats = model.get_image_features(pixel_values=inputs["pixel_values"])
            if not torch.is_tensor(feats):
                feats = getattr(feats, "image_embeds", None)
            if not torch.is_tensor(feats):
                vision = model.vision_model(pixel_values=inputs["pixel_values"])
                feats = model.visual_projection(vision[1])
            feats = torch.nn.functional.normalize(feats, dim=-1).cpu().numpy()
        vectors.append(feats)
        if (i // batch_size) % 5 == 0:
            log(f"embedded {min(i + batch_size, len(paths))}/{len(paths)} "
                f"elapsed {time.time()-t0:.1f}s")
    return np.concatenate(vectors, axis=0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--end", type=int, default=None)
    ap.add_argument("--update", action="store_true")
    args = ap.parse_args()

    global Image
    from PIL import Image

    markers = bm.load_markers()
    cams = list(markers.keys())
    start = max(0, args.start)
    end = len(cams) if args.end is None else min(len(cams), args.end)
    if args.update:
        start, end = 0, len(cams)
    log(f"markers {len(cams)}, range [{start}, {end})")

    cache = load_cache()
    vectors = cache["vectors"]
    todo = [c for c in cams[start:end] if c not in vectors]
    if not todo:
        log("nothing to do for this range")
        return 0

    TEMP.mkdir(parents=True, exist_ok=True)
    paths = []
    for cam in todo:
        p = TEMP / f"{cam}.jpg"
        if not (p.exists() and p.stat().st_size > 1000):
            bm.download_image(bm.IMAGES + cam, p)
        paths.append(p)

    log("loading CLIP...")
    model = CLIPModel.from_pretrained(MODEL).to(DEVICE).eval()
    processor = CLIPProcessor.from_pretrained(MODEL)
    log("embedding...")
    feats = embed_paths(paths, model, processor)
    for cam, vec in zip(todo, feats):
        vectors[cam] = [round(float(x), 6) for x in vec]
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, separators=(",", ":")),
                    encoding="utf-8")
    log(f"cache now has {len(vectors)}/{len(cams)} cameras; wrote {CACHE} "
        f"({CACHE.stat().st_size/1024/1024:.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())