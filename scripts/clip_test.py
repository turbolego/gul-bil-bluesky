#!/usr/bin/env python3
"""
Evaluate a CLIP image-embedding matcher on the log-known Gul Bil posts.

The bot posts an annotated webcam image without the camera ID.  SIFT/64x36
correlation were ambiguous on the 100 log-known posts (top-1 ~11-33%).  This
test uses a pretrained CLIP image embedding: embed every webcam reference and
every candidate post, rank by cosine similarity, and report top-1/top-3.

Usage: python scripts/clip_test.py
"""
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import torch
from PIL import Image
from transformers import CLIPModel, CLIPProcessor

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backfill_match as bm

DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
MODEL = "openai/clip-vit-base-patch32"
TEMP = bm.TEMP
POSTS = TEMP / "clip_posts"
REFS = TEMP / "clip_refs"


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
            # Newer transformers returns a model output object.
            feats = getattr(feats, "image_embeds", None)
        if not torch.is_tensor(feats):
            vision = model.vision_model(pixel_values=inputs["pixel_values"])
            feats = model.visual_projection(vision[1])
        feats = torch.nn.functional.normalize(feats, dim=-1)
        vectors.append(feats.cpu())
        if (i // batch_size) % 10 == 0:
            print(f"embedded {min(i + batch_size, len(paths))}/{len(paths)} "
                  f"elapsed {time.time()-t0:.1f}s", flush=True)
    return torch.cat(vectors, dim=0)


def cached_ref_vectors(markers):
    path = Path("data/ref_clip_embeddings.json")
    if not path.exists():
        return None
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if cache.get("model") != MODEL:
        return None
    vecs = cache.get("vectors") or {}
    if not all(cam in vecs for cam in markers):
        return None
    return torch.tensor([vecs[cam] for cam in markers], dtype=torch.float32, device=DEVICE)


def main():
    TEMP.mkdir(parents=True, exist_ok=True)
    markers = bm.load_markers()
    print(f"markers: {len(markers)}", flush=True)
    known = bm.load_known()
    print(f"known URIs: {len(known)}", flush=True)

    feed = bm.fetch_feed()
    by_uri = {p["uri"]: p for p in feed}
    known_uris = [u for u in known if u in by_uri]
    print(f"feed posts: {len(feed)}; known in feed: {len(known_uris)}", flush=True)
    if not known_uris:
        print("no known posts in feed; aborting")
        return 2

    POSTS.mkdir(parents=True, exist_ok=True)
    post_paths = []
    for uri in known_uris:
        p = by_uri[uri]
        out = POSTS / f"{p['rkey']}.webp"
        bm.download_image(p["fullsize"], out)
        post_paths.append(out)

    print("loading CLIP...", flush=True)
    model = CLIPModel.from_pretrained(MODEL).to(DEVICE).eval()
    processor = CLIPProcessor.from_pretrained(MODEL)

    ref_vectors = cached_ref_vectors(list(markers))
    if ref_vectors is None:
        print("cache incomplete; downloading/embedding refs...", flush=True)
        ref_paths = bm.download_refs(markers, outdir=TEMP / "refs", force=False)
        print("embedding refs...", flush=True)
        ref_vectors = embed_paths([ref_paths[c] for c in markers], model, processor)
    else:
        print("using cached ref embeddings", flush=True)
    ref_cams = list(markers.keys())

    print("embedding posts...", flush=True)
    post_vectors = embed_paths(post_paths, model, processor)

    sims = post_vectors @ ref_vectors.T  # (posts, refs)
    scores, idx = torch.topk(sims, k=5, dim=1)
    rows = []
    top1 = top3 = 0
    for i, uri in enumerate(known_uris):
        preds = [ref_cams[j] for j in idx[i].tolist()]
        scores_i = scores[i].tolist()
        true = known[uri]
        ok = true in preds[:1]
        ok3 = true in preds[:3]
        top1 += ok
        top3 += ok3
        rows.append({
            "uri": uri, "true": true, "pred": preds[0] if preds else None,
            "score": scores_i[0] if scores_i else None,
            "top5": preds, "top5_scores": scores_i,
            "correct_top1": ok, "correct_top3": ok3,
        })
        if not ok:
            print(f"MISPREDICT {uri.rsplit('/',1)[-1]} pred={preds[0]} true={true} "
                  f"score={scores_i[0]:.4f} top5={preds}", flush=True)
    print(f"CLIP TEST top1={top1}/{len(rows)} top3={top3}/{len(rows)}", flush=True)
    report = {
        "model": MODEL, "device": DEVICE, "posts": len(rows),
        "top1": top1, "top3": top3,
        "results": rows,
    }
    out = Path("data/clip_report.json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())