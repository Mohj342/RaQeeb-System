"""P0-A visual evidence — READ-ONLY on the dataset.

Renders the leakage found by p0a_audit.py as image grids that can be shown
directly to a reviewer.  Reads only the dataset images and the report CSVs;
writes only PNG files into tools/audit/report/.

Outputs
-------
  leak_yolo_pairs.png     — valid/test images at pHash distance 0 from a train
                            image, each shown next to its train twin
  leak_yolo_clusters.png  — the largest cross-split pHash clusters, one row per
                            cluster, border colour = split
  leak_crnn_pairs.png     — CRNN val crops at distance 0 from a train crop,
                            with both labels printed (governorate / number)

Usage
-----
    python tools/audit/p0a_visualize.py
"""
import csv
import json
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(r"C:\Users\Ghost\Desktop\RaQeeb-System")
REPORT = ROOT / "tools" / "audit" / "report"

YOLO_DIRS = {
    "train": ROOT / "datasets" / "plates" / "train" / "images",
    "valid": ROOT / "datasets" / "plates" / "valid" / "images",
    "test":  ROOT / "datasets" / "plates" / "test" / "images",
}
CROP_DIRS = [
    ROOT / "outputs" / "ocr_eval" / "crops",
    ROOT / "outputs" / "ocr_eval" / "crops_batch2",
    ROOT / "outputs" / "labeling_1000" / "crops_new",
    ROOT / "outputs" / "labeling_1000" / "crops_new_colleague",
    ROOT / "outputs" / "pilot_labeling" / "crops",
    ROOT / "outputs" / "labeling_1000" / "crops_bulk_2500",
    ROOT / "outputs" / "labeling_1000" / "duplicates_removed_bulk_2500",
]
LABELS_PATH = ROOT / "outputs" / "labeling_1000" / "labels.json"

# BGR border colour per split
SPLIT_COLOR = {"train": (200, 120, 0), "valid": (0, 0, 220), "test": (0, 170, 220)}
PARTITION_COLOR = {"train": (200, 120, 0), "val": (0, 0, 220)}

TILE = 150          # tile size for scene images
CROP_W, CROP_H = 260, 90
PAD = 6
LABEL_H = 22


def bits(hex_str):
    return np.unpackbits(np.frombuffer(bytes.fromhex(hex_str), dtype=np.uint8))


def tile_with_caption(img, caption, color, w, h):
    """Resize img to w×h, draw a coloured border and a caption strip below."""
    canvas = np.full((h + LABEL_H, w, 3), 255, np.uint8)
    if img is None:
        cv2.putText(canvas, "MISSING", (6, h // 2), cv2.FONT_HERSHEY_SIMPLEX,
                    0.5, (0, 0, 255), 1, cv2.LINE_AA)
    else:
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        canvas[:h] = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)
        cv2.rectangle(canvas, (0, 0), (w - 1, h - 1), color, 3)
    cv2.putText(canvas, caption[:40], (3, h + 16), cv2.FONT_HERSHEY_SIMPLEX,
                0.42, color, 1, cv2.LINE_AA)
    return canvas


def grid(rows, bg=235):
    """Stack a list of lists of equally-shaped tiles into one image."""
    if not rows:
        return None
    width = max(sum(t.shape[1] for t in r) + PAD * (len(r) + 1) for r in rows)
    height = sum(max(t.shape[0] for t in r) for r in rows) + PAD * (len(rows) + 1)
    out = np.full((height, width, 3), bg, np.uint8)
    y = PAD
    for r in rows:
        x = PAD
        rh = max(t.shape[0] for t in r)
        for t in r:
            out[y:y + t.shape[0], x:x + t.shape[1]] = t
            x += t.shape[1] + PAD
        y += rh + PAD
    return out


def banner(text, width, height=34):
    b = np.full((height, width, 3), 30, np.uint8)
    cv2.putText(b, text, (8, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                (255, 255, 255), 1, cv2.LINE_AA)
    return b


# ---------------------------------------------------------------- YOLO pairs
def yolo_pairs(max_rows=10, per_row=4):
    rows = list(csv.DictReader(open(REPORT / "yolo_hashes.csv", encoding="utf-8")))
    rows = [r for r in rows if r["phash"]]
    tr = [r for r in rows if r["split"] == "train"]
    others = [r for r in rows if r["split"] in ("valid", "test")]

    T = (2 * np.stack([bits(r["phash"]) for r in tr]).astype(np.int16) - 1).astype(np.int32)
    Q = (2 * np.stack([bits(r["phash"]) for r in others]).astype(np.int16) - 1).astype(np.int32)
    d = (256 - (Q @ T.T)) // 2
    nearest = d.argmin(axis=1)
    mind = d.min(axis=1)

    zero_idx = [i for i in range(len(others)) if mind[i] == 0]
    # spread the sample out instead of taking the first alphabetical ones
    step = max(1, len(zero_idx) // (max_rows * per_row))
    picked = zero_idx[::step][: max_rows * per_row]

    tiles = []
    for i in picked:
        q, t = others[i], tr[nearest[i]]
        qi = cv2.imread(str(YOLO_DIRS[q["split"]] / q["filename"]))
        ti = cv2.imread(str(YOLO_DIRS["train"] / t["filename"]))
        same_bytes = "SAME BYTES" if q["sha256"] == t["sha256"] else "re-encoded"
        tiles.append(tile_with_caption(qi, f"{q['split']}  d=0", SPLIT_COLOR[q["split"]], TILE, TILE))
        tiles.append(tile_with_caption(ti, f"train  {same_bytes}", SPLIT_COLOR["train"], TILE, TILE))

    grid_rows = [tiles[i:i + per_row * 2] for i in range(0, len(tiles), per_row * 2)]
    body = grid(grid_rows)
    if body is None:
        return
    head = banner(
        f"YOLO: valid/test images at pHash distance 0 from a TRAIN image "
        f"({len(zero_idx)} such images; showing {len(picked)}). Red/yellow = held-out, blue = train.",
        body.shape[1])
    cv2.imwrite(str(REPORT / "leak_yolo_pairs.png"), np.vstack([head, body]))
    print(f"wrote leak_yolo_pairs.png  ({len(zero_idx)} distance-0 held-out images total)")


# ------------------------------------------------------------- YOLO clusters
def yolo_clusters(top_n=8, max_members=9):
    rows = list(csv.DictReader(open(REPORT / "yolo_cross_phash.csv", encoding="utf-8")))
    cl = defaultdict(list)
    for r in rows:
        cl[r["cluster_id"]].append(r)
    # prefer clusters that are tight (small max pairwise distance), not just big
    scored = []
    for cid, members in cl.items():
        if len(members) < 3:
            continue
        M = (2 * np.stack([bits(m["phash"]) for m in members]).astype(np.int16) - 1).astype(np.int32)
        D = (256 - (M @ M.T)) // 2
        np.fill_diagonal(D, 0)
        scored.append((len(members), int(D.max()), cid, members))
    scored.sort(key=lambda s: (-s[0], s[1]))

    grid_rows = []
    for size, dmax, cid, members in scored[:top_n]:
        # always keep the held-out members visible — they are the whole point
        held = [m for m in members if m["split"] != "train"]
        trn = [m for m in members if m["split"] == "train"]
        keep = max_members - min(len(held), max_members - 2)
        members = trn[:keep] + held[: max_members - len(trn[:keep])]
        row = []
        for m in members:
            img = cv2.imread(str(YOLO_DIRS[m["split"]] / m["filename"]))
            row.append(tile_with_caption(img, m["split"], SPLIT_COLOR[m["split"]], 110, 110))
        row.insert(0, tile_with_caption(
            np.full((110, 110, 3), 245, np.uint8),
            f"n={size} maxd={dmax}", (40, 40, 40), 110, 110))
        grid_rows.append(row)

    body = grid(grid_rows)
    if body is None:
        return
    head = banner(
        "YOLO: largest cross-split pHash clusters (one row = one cluster). "
        "maxd = largest pairwise distance INSIDE the cluster - high maxd means the cluster is a union-find chain.",
        body.shape[1])
    cv2.imwrite(str(REPORT / "leak_yolo_clusters.png"), np.vstack([head, body]))
    print(f"wrote leak_yolo_clusters.png  ({len(cl)} cross-split clusters total)")


# ---------------------------------------------------------------- CRNN pairs
def crnn_pairs(max_pairs=14):
    labels = json.load(open(LABELS_PATH, encoding="utf-8"))
    rows = list(csv.DictReader(open(REPORT / "crnn_hashes.csv", encoding="utf-8")))
    first = {}
    for r in rows:
        first.setdefault(r["filename"], r)

    def locate(fn, dirname):
        for d in CROP_DIRS:
            if d.name == dirname and (d / fn).exists():
                return d / fn
        for d in CROP_DIRS:
            if (d / fn).exists():
                return d / fn
        return None

    val = [r for r in first.values() if r["in_val"] == "True" and r["phash"]]
    tr = [r for r in first.values() if r["in_train"] == "True" and r["phash"]]
    T = (2 * np.stack([bits(r["phash"]) for r in tr]).astype(np.int16) - 1).astype(np.int32)
    Q = (2 * np.stack([bits(r["phash"]) for r in val]).astype(np.int16) - 1).astype(np.int32)
    d = (256 - (Q @ T.T)) // 2
    nearest, mind = d.argmin(axis=1), d.min(axis=1)

    def lab(fn):
        v = labels.get(fn, {})
        return f"gov={v.get('governorate','?')} num={v.get('plate_number','?')}"

    grid_rows = []
    shown = 0
    for i in range(len(val)):
        if mind[i] != 0 or shown >= max_pairs:
            continue
        v, t = val[i], tr[nearest[i]]
        vi = cv2.imread(str(locate(v["filename"], v["dir"]) or ""), cv2.IMREAD_COLOR)
        ti = cv2.imread(str(locate(t["filename"], t["dir"]) or ""), cv2.IMREAD_COLOR)
        agree = "LABELS AGREE" if lab(v["filename"]) == lab(t["filename"]) else "LABELS DIFFER !"
        grid_rows.append([
            tile_with_caption(vi, f"VAL  {lab(v['filename'])}", PARTITION_COLOR["val"], CROP_W, CROP_H),
            tile_with_caption(ti, f"TRAIN {lab(t['filename'])}", PARTITION_COLOR["train"], CROP_W, CROP_H),
            tile_with_caption(np.full((CROP_H, 200, 3), 245, np.uint8), agree,
                              (0, 140, 0) if "AGREE" in agree else (0, 0, 255), 200, CROP_H),
        ])
        shown += 1

    body = grid(grid_rows)
    if body is None:
        return
    head = banner(
        f"CRNN: val crops at pHash distance 0 from a train crop "
        f"({int((mind == 0).sum())} of {len(val)} val crops; showing {shown}).",
        body.shape[1])
    cv2.imwrite(str(REPORT / "leak_crnn_pairs.png"), np.vstack([head, body]))
    print(f"wrote leak_crnn_pairs.png  ({int((mind == 0).sum())} of {len(val)} val crops at distance 0)")


if __name__ == "__main__":
    yolo_pairs()
    yolo_clusters()
    crnn_pairs()
    print(f"\nPNGs in: {REPORT}")
