"""Transitive near-duplicate dedup pass for outputs/labeling_1000/crops_bulk_2500.

Uses the same perceptual hash (16x16 grayscale, mean-threshold -> 256 bits) and
hamming distance <= 20 threshold that found the 1563 near-duplicate PAIRS during
diagnosis. This script builds the full similarity graph and finds connected
components (transitive clusters - if A~B and B~C, all three are one cluster of
3, not two separate pairs), matching Mohammed's explicit instruction that a
cluster can have 2, 3, 5+ members and must be grouped transitively.

Per cluster:
  - if ANY member is already in labels.json (labeled or excluded): that/those
    entries are left untouched (hard rule - never touch labeled data), and
    every OTHER (still-pending) member of the cluster is treated as a redundant
    duplicate of an already-answered plate and removed from the pending pool.
  - if NO member is labeled yet (fully pending cluster): keep exactly one
    survivor - the highest-quality one by the same sharpness metric used
    during crop generation (Laplacian variance) - and remove the rest.

"Remove" = move to outputs/labeling_1000/duplicates_removed_bulk_2500/, never
delete, so this is fully inspectable/reversible.

Usage:
    python ai_engine/dedup_bulk_batch.py             # dry run, report only
    python ai_engine/dedup_bulk_batch.py --apply      # actually move files
"""
import argparse
import json
import shutil
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(r"C:\Users\Ghost\Desktop\RaQeeb-System")
CROPS_DIR = ROOT / "outputs" / "labeling_1000" / "crops_bulk_2500"
LABELS_PATH = ROOT / "outputs" / "labeling_1000" / "labels.json"
REMOVED_DIR = ROOT / "outputs" / "labeling_1000" / "duplicates_removed_bulk_2500"
THRESHOLD = 20  # hamming distance out of 256 bits - same as diagnosis


def phash(path):
    img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return None
    small = cv2.resize(img, (16, 16), interpolation=cv2.INTER_AREA)
    mean = small.mean()
    return (small > mean).flatten()


def sharpness(path):
    img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return -1.0
    return cv2.Laplacian(img, cv2.CV_64F).var()


class UnionFind:
    def __init__(self, n):
        self.parent = list(range(n))

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="actually move duplicate files (default: dry run report only)")
    args = parser.parse_args()

    print("=== A. Load labeled keys (protected - never touched) ===")
    with open(LABELS_PATH, encoding="utf-8") as f:
        labeled_keys = set(json.load(f).keys())
    print(f"labels.json entries: {len(labeled_keys)}")

    print()
    print("=== B. Hash every image in the pending batch ===")
    files = sorted(CROPS_DIR.glob("*.jpg"))
    print(f"files in {CROPS_DIR.name}: {len(files)}")
    names = []
    hashes = []
    for p in files:
        h = phash(p)
        if h is not None:
            names.append(p.name)
            hashes.append(h)
    n = len(names)
    print(f"hashed OK: {n}")

    print()
    print("=== C. Build full similarity graph (vectorized hamming distance) + transitive clustering ===")
    S = np.stack(hashes).astype(np.int8)
    S = 2 * S - 1
    dot = S.astype(np.int32) @ S.T.astype(np.int32)
    dist = (256 - dot) // 2
    np.fill_diagonal(dist, 999)

    uf = UnionFind(n)
    ii, jj = np.where(dist <= THRESHOLD)
    n_edges = 0
    for i, j in zip(ii, jj):
        if i < j:
            uf.union(int(i), int(j))
            n_edges += 1
    print(f"edges (pairs with distance <= {THRESHOLD}): {n_edges}")

    clusters = {}
    for idx in range(n):
        root = uf.find(idx)
        clusters.setdefault(root, []).append(idx)
    multi_clusters = {r: members for r, members in clusters.items() if len(members) > 1}
    print(f"total images: {n}")
    print(f"singleton (no duplicate) images: {n - sum(len(m) for m in multi_clusters.values())}")
    print(f"duplicate clusters found (size >= 2, transitively grouped): {len(multi_clusters)}")

    sizes = sorted((len(m) for m in multi_clusters.values()), reverse=True)
    print(f"cluster size distribution (top 15): {sizes[:15]}")
    print(f"largest cluster size: {max(sizes) if sizes else 0}")

    print()
    print("=== D. Decide survivor per cluster ===")
    to_remove = []
    clusters_with_labeled_member = 0
    clusters_fully_pending = 0
    for root, members in multi_clusters.items():
        member_names = [names[m] for m in members]
        labeled_members = [nm for nm in member_names if nm in labeled_keys]
        pending_members = [nm for nm in member_names if nm not in labeled_keys]

        if labeled_members:
            clusters_with_labeled_member += 1
            # already-labeled member(s) stay untouched; every pending duplicate
            # of an already-answered plate is redundant -> remove
            to_remove.extend(pending_members)
        else:
            clusters_fully_pending += 1
            if len(pending_members) <= 1:
                continue
            scored = [(sharpness(CROPS_DIR / nm), nm) for nm in pending_members]
            scored.sort(reverse=True)
            survivor = scored[0][1]
            to_remove.extend(nm for _, nm in scored[1:])

    print(f"clusters containing an already-labeled member (labeled kept, pending dupes removed): {clusters_with_labeled_member}")
    print(f"clusters fully pending (best-quality survivor kept, rest removed): {clusters_fully_pending}")
    print(f"TOTAL images marked for removal from pending pool: {len(to_remove)}")
    print(f"TOTAL images that will remain in {CROPS_DIR.name}: {n - len(to_remove)}")

    print()
    print("=== E. Sanity checks before touching anything ===")
    assert all(nm not in labeled_keys for nm in to_remove), "BUG: about to remove an already-labeled file!"
    print("PASS: none of the files marked for removal are in labels.json")
    assert len(set(to_remove)) == len(to_remove), "BUG: duplicate entries in removal list"
    print("PASS: removal list has no duplicate filenames")

    if not args.apply:
        print()
        print("=== DRY RUN ONLY - no files moved. Re-run with --apply to execute. ===")
        return

    print()
    print("=== F. Applying: moving removed duplicates (never deleting) ===")
    REMOVED_DIR.mkdir(parents=True, exist_ok=True)
    moved = 0
    for nm in to_remove:
        src = CROPS_DIR / nm
        dst = REMOVED_DIR / nm
        if src.exists():
            shutil.move(str(src), str(dst))
            moved += 1
    print(f"moved {moved} files to {REMOVED_DIR}")

    remaining = sorted(CROPS_DIR.glob("*.jpg"))
    print(f"files remaining in {CROPS_DIR.name}: {len(remaining)}")
    print(f"expected remaining: {n - len(to_remove)}  match: {len(remaining) == n - len(to_remove)}")


if __name__ == "__main__":
    main()
