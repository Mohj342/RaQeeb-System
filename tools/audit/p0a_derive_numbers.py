#!/usr/bin/env python
"""
P0-A derived numbers — reproducible recomputation of the two headline tables.

Reads ONLY the CSVs produced by p0a_audit.py (tools/audit/report/*_hashes.csv).
Touches no dataset file.  Writes nothing; prints to stdout.

Table 1 — leakage measurement: for every held-out image, the minimum pHash
          hamming distance to ANY training image (full pairwise, no clustering).
Table 2 — effective dataset size: number of connected components at several
          distance thresholds.

Usage:
    python tools\\audit\\p0a_derive_numbers.py
"""

import csv
from pathlib import Path

import numpy as np

REPORT = Path(__file__).resolve().parent / "report"
PHASH_BITS = 256
THRESHOLDS = [0, 2, 5, 10, 15, 20, 25]


def phash_to_bits(hex_str):
    """64-hex-char pHash -> (256,) int8 array of +1/-1 for dot-product distance."""
    n = int(hex_str, 16)
    bits = np.array([(n >> (PHASH_BITS - 1 - i)) & 1 for i in range(PHASH_BITS)], dtype=np.int8)
    return bits * 2 - 1


def load(csv_name):
    with open(REPORT / csv_name, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def dedupe_by_filename(rows):
    """Keep the first row per filename.

    crnn_hashes.csv has one row per FILE across 7 crop dirs, and the same
    filename can exist in more than one dir.  The in_val / in_labeled / in_train
    flags are matched on filename, so filtering the raw rows double-counts those
    crops (val -> 152 instead of 151, labeled -> 2432 instead of 2423).  The
    training script and val_split.json both key on filename, so filename is the
    logical unit here.
    """
    seen, out = set(), []
    for r in rows:
        if r["filename"] not in seen:
            seen.add(r["filename"])
            out.append(r)
    return out


def bits_matrix(rows):
    return np.stack([phash_to_bits(r["phash"]) for r in rows]).astype(np.int16)


def min_dist_to_train(held_bits, train_bits, chunk=512):
    """Min hamming distance from each held-out row to any training row."""
    out = np.empty(len(held_bits), dtype=np.int32)
    for i in range(0, len(held_bits), chunk):
        block = held_bits[i:i + chunk]
        dist = (PHASH_BITS - block @ train_bits.T) // 2
        out[i:i + chunk] = dist.min(axis=1)
    return out


def components(bits, threshold, chunk=512):
    """Count connected components under `distance <= threshold` via union-find."""
    n = len(bits)
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for i in range(0, n, chunk):
        block = bits[i:i + chunk]
        dist = (PHASH_BITS - block @ bits.T) // 2
        for local, row in enumerate(dist):
            gi = i + local
            for gj in np.where(row <= threshold)[0]:
                if gj != gi:
                    union(gi, int(gj))
    return len({find(i) for i in range(n)})


def report_leakage(name, held_rows, train_rows):
    held = bits_matrix(held_rows)
    train = bits_matrix(train_rows)
    md = min_dist_to_train(held, train)
    total = len(md)
    cells = [f"{int((md <= t).sum())} ({(md <= t).mean() * 100:.1f}%)" for t in THRESHOLDS]
    print(f"  {name:12s} n={total:5d}  " + "  ".join(
        f"<={t}: {c}" for t, c in zip(THRESHOLDS, cells)))
    print(f"               median nearest-neighbour distance = {int(np.median(md))}, "
          f"max = {int(md.max())}, with no neighbour <=20: {int((md > 20).sum())}")


def main():
    yolo = load("yolo_hashes.csv")
    crnn = load("crnn_hashes.csv")

    y_train = [r for r in yolo if r["split"] == "train"]
    y_valid = [r for r in yolo if r["split"] == "valid"]
    y_test = [r for r in yolo if r["split"] == "test"]
    crnn_u = dedupe_by_filename(crnn)
    print(f"  (crnn_hashes.csv: {len(crnn)} file rows -> {len(crnn_u)} unique filenames)")
    c_labeled = [r for r in crnn_u if r["in_labeled"] == "True"]
    c_train = [r for r in crnn_u if r["in_train"] == "True"]
    c_val = [r for r in crnn_u if r["in_val"] == "True"]

    print("TABLE 1 — min pHash distance from each held-out image to ANY training image")
    print(f"  thresholds: {THRESHOLDS}")
    report_leakage("YOLO valid", y_valid, y_train)
    report_leakage("YOLO test", y_test, y_train)
    report_leakage("CRNN val", c_val, c_train)

    print()
    print("TABLE 2 — effective dataset size (connected components)")
    for label, rows in (("YOLO (all)", yolo), ("CRNN (labeled)", c_labeled)):
        bits = bits_matrix(rows)
        counts = {t: components(bits, t) for t in (0, 5, 10, 20)}
        print(f"  {label:16s} files={len(rows):5d}  " + "  ".join(
            f"<={t}: {c}" for t, c in counts.items()))


if __name__ == "__main__":
    main()
