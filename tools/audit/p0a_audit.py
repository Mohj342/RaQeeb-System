"""P0-A: Comprehensive dataset integrity audit — READ-ONLY.

This script does NOT modify, move, or delete any file.  It only reads images
and writes its own output files to a separate report directory.

What it checks
--------------
A) YOLO detection dataset  (datasets/plates/{train,valid,test}/images/)
   1. SHA-256 of every image  →  byte-identity map
   2. Verification: every (n)-suffixed filename — is the file truly
      byte-identical to the base name?  Count matches vs. mismatches.
   3. Perceptual hash (pHash, 16×16 grayscale, mean-threshold, 256 bits)
      of every image  →  near-duplicate clusters (hamming ≤ 20)
   4. Three-level leakage report:
        (a) literal copies WITHIN a single split
        (b) literal copies ACROSS splits
        (c) near-duplicate clusters (pHash) ACROSS splits

B) CRNN OCR crops  (all CROP_DIRS referenced by train_crnn_english_v2_full_data.py)
   1. SHA-256 of every crop
   2. Cross-reference with val_split.json (151 val) and labels.json (2 423 labeled)
   3. Same three-level leakage report for the train/val partition

Outputs  (all written to  tools/audit/report/)
-------
  yolo_hashes.csv        — filename, split, sha256, phash_hex
  crnn_hashes.csv        — filename, crop_dir, sha256, phash_hex, in_val, in_labeled
  audit_report.txt       — human-readable summary with all counts
  yolo_cross_literal.csv — pairs of byte-identical images across YOLO splits
  yolo_cross_phash.csv   — near-duplicate clusters across YOLO splits
  crnn_cross_literal.csv — byte-identical crops across CRNN train/val
  crnn_cross_phash.csv   — near-duplicate clusters across CRNN train/val

Usage
-----
    python tools/audit/p0a_audit.py                  # full audit
    python tools/audit/p0a_audit.py --yolo-only       # YOLO dataset only
    python tools/audit/p0a_audit.py --crnn-only       # CRNN crops only
"""
import argparse
import csv
import hashlib
import json
import os
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

# ---------------------------------------------------------------------------
# Try to import optional deps — fail loudly with install instructions
# ---------------------------------------------------------------------------
try:
    import cv2
except ImportError:
    sys.exit("ERROR: opencv-python is required.  pip install opencv-python")
try:
    import numpy as np
except ImportError:
    sys.exit("ERROR: numpy is required.  pip install numpy")


# ===== CONFIGURATION =====
ROOT = Path(r"C:\Users\Ghost\Desktop\RaQeeb-System")

# YOLO dataset
YOLO_BASE = ROOT / "datasets" / "plates"
YOLO_SPLITS = {
    "train": YOLO_BASE / "train" / "images",
    "valid": YOLO_BASE / "valid" / "images",
    "test":  YOLO_BASE / "test"  / "images",
}

# CRNN crops  (same list as train_crnn_english_v2_full_data.py)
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
VAL_SPLIT_PATH = ROOT / "outputs" / "crnn_english" / "val_split.json"

# pHash settings  (same as dedup_bulk_batch.py — proven on 2026-08-27)
PHASH_SIZE = 16          # resize to 16×16
PHASH_BITS = PHASH_SIZE * PHASH_SIZE  # 256
HAMMING_THRESHOLD = 20   # pairs with distance ≤ 20 are "near-duplicates"

# Output
REPORT_DIR = ROOT / "tools" / "audit" / "report"

# Image extensions to scan
IMG_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


# ===== HELPERS =====

def sha256_file(path):
    """Return hex SHA-256 digest of a file. Read in 64 KB chunks."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def phash(path):
    """Perceptual hash: 16×16 grayscale → mean-threshold → 256 bits.
    Returns a numpy bool array of shape (256,), or None on read failure."""
    img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return None
    small = cv2.resize(img, (PHASH_SIZE, PHASH_SIZE), interpolation=cv2.INTER_AREA)
    mean_val = small.mean()
    return (small > mean_val).flatten()


def phash_hex(bits):
    """Pack a 256-bit bool array into a 64-char hex string."""
    if bits is None:
        return ""
    byte_arr = np.packbits(bits.astype(np.uint8))
    return byte_arr.tobytes().hex()


def hamming(a, b):
    """Hamming distance between two 256-bit bool arrays."""
    return int(np.count_nonzero(a != b))


class UnionFind:
    """Weighted union-find with path compression."""
    def __init__(self, n):
        self.parent = list(range(n))
        self.rank = [0] * n

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if self.rank[ra] < self.rank[rb]:
            ra, rb = rb, ra
        self.parent[rb] = ra
        if self.rank[ra] == self.rank[rb]:
            self.rank[ra] += 1


# Roboflow naming: <original>_<ext>.rf.<32hex>.<ext>
RF_PATTERN = re.compile(
    r"^(.*?)_(?:jpg|jpeg|png|png_webp|webp)\.rf\.[0-9a-f]{32}",
    re.IGNORECASE,
)

# Windows (n) copy suffix, e.g. "name(1).jpg"
DUP_SUFFIX = re.compile(r"\((\d+)\)(\.[A-Za-z]+)$")


def strip_dup_suffix(name):
    """Remove Windows (n) copy suffix: 'foo(1).jpg' → 'foo.jpg'."""
    return DUP_SUFFIX.sub(r"\2", name)


def roboflow_source(name):
    """Extract the original filename from a Roboflow export name, or return
    the filename itself if it doesn't match the pattern."""
    m = RF_PATTERN.match(name)
    return m.group(1) if m else name


def list_images(directory):
    """List image files in a directory (non-recursive). Returns sorted list of Path."""
    if not directory.exists():
        return []
    return sorted(
        p for p in directory.iterdir()
        if p.is_file() and p.suffix.lower() in IMG_EXTS
    )


def elapsed(t0):
    """Human-readable elapsed time."""
    s = time.time() - t0
    if s < 60:
        return f"{s:.1f}s"
    return f"{s / 60:.1f}min"


# ===== YOLO AUDIT =====

def audit_yolo(log):
    """Audit the YOLO detection dataset. Returns dict of results."""
    log("=" * 70)
    log("SECTION A: YOLO DETECTION DATASET AUDIT")
    log("=" * 70)

    # --- A1. Collect SHA-256 and pHash for every image ---
    log("\n--- A1. Hashing every image (SHA-256 + pHash) ---")
    # records: list of (filename, split, sha256, phash_bits, phash_hex_str)
    records = []
    failed_reads = []
    for split_name, split_dir in YOLO_SPLITS.items():
        t0 = time.time()
        imgs = list_images(split_dir)
        log(f"  {split_name}: {len(imgs)} images found in {split_dir}")
        for img_path in imgs:
            sha = sha256_file(img_path)
            ph = phash(img_path)
            records.append((img_path.name, split_name, sha, ph, phash_hex(ph)))
            if ph is None:
                failed_reads.append((img_path.name, split_name))
        log(f"    hashed in {elapsed(t0)}")

    total = len(records)
    log(f"\n  Total images hashed: {total}")
    if failed_reads:
        log(f"  WARNING: {len(failed_reads)} images could not be read by OpenCV:")
        for fn, sp in failed_reads[:20]:
            log(f"    [{sp}] {fn}")

    # --- A2. (n)-suffix verification ---
    log("\n--- A2. Verifying (n)-suffix copies are byte-identical ---")
    sha_by_split = defaultdict(dict)  # split → {filename: sha256}
    for fn, split, sha, _, _ in records:
        sha_by_split[split][fn] = sha

    total_dup_suffix = 0
    dup_match = 0
    dup_mismatch = 0
    dup_base_missing = 0
    for split_name, file_map in sha_by_split.items():
        for fn in file_map:
            if DUP_SUFFIX.search(fn):
                total_dup_suffix += 1
                base = strip_dup_suffix(fn)
                if base in file_map:
                    if file_map[fn] == file_map[base]:
                        dup_match += 1
                    else:
                        dup_mismatch += 1
                else:
                    dup_base_missing += 1

    log(f"  Files with (n) suffix: {total_dup_suffix}")
    log(f"    Byte-identical to base name (same SHA-256): {dup_match}")
    log(f"    DIFFERENT from base name (SHA-256 mismatch): {dup_mismatch}")
    log(f"    Base name not found in same split: {dup_base_missing}")

    # --- A3. Literal duplicates (same SHA-256) ---
    log("\n--- A3. Literal duplicate analysis (byte-identical SHA-256) ---")

    # (a) Within each split
    log("\n  (a) Literal copies WITHIN each split:")
    for split_name in YOLO_SPLITS:
        sha_groups = defaultdict(list)
        for fn, sp, sha, _, _ in records:
            if sp == split_name:
                sha_groups[sha].append(fn)
        dup_groups = {sha: fns for sha, fns in sha_groups.items() if len(fns) > 1}
        dup_files = sum(len(fns) - 1 for fns in dup_groups.values())
        log(f"    {split_name}: {len(dup_groups)} SHA-256 hashes with >1 file "
            f"({dup_files} redundant copies)")

    # (b) Across splits
    log("\n  (b) Literal copies ACROSS splits:")
    sha_to_splits = defaultdict(lambda: defaultdict(list))
    for fn, split, sha, _, _ in records:
        sha_to_splits[sha][split].append(fn)
    cross_literal = {
        sha: split_map
        for sha, split_map in sha_to_splits.items()
        if len(split_map) > 1
    }
    log(f"    SHA-256 hashes appearing in >1 split: {len(cross_literal)}")

    cross_pairs_detail = []
    for sha, split_map in cross_literal.items():
        splits_involved = sorted(split_map.keys())
        for i, s1 in enumerate(splits_involved):
            for s2 in splits_involved[i + 1:]:
                for f1 in split_map[s1]:
                    for f2 in split_map[s2]:
                        cross_pairs_detail.append((f1, s1, f2, s2, sha))
    log(f"    Total cross-split byte-identical pairs: {len(cross_pairs_detail)}")

    # Break down by split-pair
    pair_counts = defaultdict(int)
    for _, s1, _, s2, _ in cross_pairs_detail:
        pair_counts[(s1, s2)] += 1
    for (s1, s2), cnt in sorted(pair_counts.items()):
        log(f"      {s1} ↔ {s2}: {cnt} pairs")

    # --- A4. pHash near-duplicate clustering across splits ---
    log("\n--- A4. Near-duplicate clusters (pHash, hamming ≤ 20) ACROSS splits ---")

    # Filter to records with valid pHash
    valid = [(i, fn, sp, sha, ph) for i, (fn, sp, sha, ph, _) in enumerate(records) if ph is not None]
    n = len(valid)
    log(f"  Images with valid pHash: {n}")

    t0 = time.time()
    # Vectorized hamming distance matrix
    hash_matrix = np.stack([v[4] for v in valid]).astype(np.int8)
    S = 2 * hash_matrix - 1
    dot = S.astype(np.int32) @ S.T.astype(np.int32)
    dist = (PHASH_BITS - dot) // 2
    np.fill_diagonal(dist, PHASH_BITS + 1)
    log(f"  Distance matrix computed in {elapsed(t0)}")

    # Union-Find clustering
    t0 = time.time()
    uf = UnionFind(n)
    ii, jj = np.where(dist <= HAMMING_THRESHOLD)
    edge_count = 0
    for i, j in zip(ii, jj):
        if i < j:
            uf.union(int(i), int(j))
            edge_count += 1
    log(f"  Edges (pairs with hamming ≤ {HAMMING_THRESHOLD}): {edge_count}")

    clusters = defaultdict(list)
    for idx in range(n):
        clusters[uf.find(idx)].append(idx)
    multi = {r: members for r, members in clusters.items() if len(members) > 1}
    log(f"  Clusters with ≥ 2 members: {len(multi)}")

    # Separate: clusters within a single split vs. crossing splits
    cross_split_clusters = []
    within_split_clusters = []
    for root, members in multi.items():
        splits_in_cluster = set(valid[m][2] for m in members)
        if len(splits_in_cluster) > 1:
            cross_split_clusters.append(members)
        else:
            within_split_clusters.append(members)

    log(f"    Clusters WITHIN a single split: {len(within_split_clusters)} "
        f"({sum(len(m) for m in within_split_clusters)} images)")
    log(f"    Clusters ACROSS splits: {len(cross_split_clusters)} "
        f"({sum(len(m) for m in cross_split_clusters)} images)")

    # Detail on cross-split clusters
    if cross_split_clusters:
        sizes = sorted((len(c) for c in cross_split_clusters), reverse=True)
        log(f"    Cross-split cluster sizes (top 20): {sizes[:20]}")

    # Source-level breakdown for cross-split
    log("\n  (c) Source-level leakage (Roboflow original name) across splits:")
    source_to_splits = defaultdict(set)
    for fn, split, sha, _, _ in records:
        src = roboflow_source(strip_dup_suffix(fn))
        if src and src != fn:  # identifiable Roboflow source
            source_to_splits[src].add(split)
    cross_sources = {src: splits for src, splits in source_to_splits.items() if len(splits) > 1}
    log(f"    Identifiable Roboflow sources total: {len(source_to_splits)}")
    log(f"    Sources appearing in >1 split: {len(cross_sources)}")

    # pHash cluster detail CSV data
    cross_phash_rows = []
    for cluster_id, members in enumerate(cross_split_clusters):
        for m in members:
            _, fn, sp, sha, ph = valid[m]
            cross_phash_rows.append({
                "cluster_id": cluster_id,
                "filename": fn,
                "split": sp,
                "sha256": sha,
                "phash": phash_hex(ph),
            })

    return {
        "records": records,
        "cross_literal_pairs": cross_pairs_detail,
        "cross_phash_rows": cross_phash_rows,
        "summary": {
            "total": total,
            "failed_reads": len(failed_reads),
            "dup_suffix_total": total_dup_suffix,
            "dup_suffix_match": dup_match,
            "dup_suffix_mismatch": dup_mismatch,
            "dup_suffix_base_missing": dup_base_missing,
            "cross_literal_hashes": len(cross_literal),
            "cross_literal_pairs": len(cross_pairs_detail),
            "phash_cross_clusters": len(cross_split_clusters),
            "phash_within_clusters": len(within_split_clusters),
            "cross_sources": len(cross_sources),
        },
    }


# ===== CRNN AUDIT =====

def audit_crnn(log):
    """Audit the CRNN OCR crop dataset. Returns dict of results."""
    log("\n" + "=" * 70)
    log("SECTION B: CRNN OCR CROPS AUDIT")
    log("=" * 70)

    # Load labels.json and val_split.json
    log("\n--- B0. Loading metadata ---")
    with open(LABELS_PATH, encoding="utf-8") as f:
        labels = json.load(f)
    labeled_keys = {k for k, v in labels.items() if v.get("status") == "labeled"}
    excluded_keys = {k for k, v in labels.items() if v.get("status") == "excluded"}
    log(f"  labels.json: {len(labels)} total, {len(labeled_keys)} labeled, "
        f"{len(excluded_keys)} excluded")

    with open(VAL_SPLIT_PATH, encoding="utf-8") as f:
        val_split = json.load(f)
    val_filenames = set(val_split["val_filenames"])
    log(f"  val_split.json: {len(val_filenames)} val filenames, "
        f"seed={val_split.get('seed')}, ratio={val_split.get('val_ratio')}")

    # Train = labeled AND not in val
    train_filenames = labeled_keys - val_filenames
    log(f"  Derived: train={len(train_filenames)}, val={len(val_filenames)}")

    # Verify val is subset of labeled
    val_not_labeled = val_filenames - labeled_keys
    if val_not_labeled:
        log(f"  WARNING: {len(val_not_labeled)} val filenames NOT in labeled set!")

    # --- B1. Hash every crop file ---
    log("\n--- B1. Hashing every crop file (SHA-256 + pHash) ---")
    # Find all crop files across all CROP_DIRS
    crop_records = []  # (filename, dir_name, full_path, sha256, phash_bits, phash_hex)
    failed_crops = []
    seen_files = {}  # filename → first dir_name (for collision detection)

    for crop_dir in CROP_DIRS:
        if not crop_dir.exists():
            log(f"  {crop_dir.name}: DIRECTORY NOT FOUND — skipping")
            continue
        t0 = time.time()
        imgs = list_images(crop_dir)
        log(f"  {crop_dir.name}: {len(imgs)} images found")
        for img_path in imgs:
            fn = img_path.name
            sha = sha256_file(img_path)
            ph = phash(img_path)
            dn = crop_dir.name

            # Track which partition this crop belongs to
            in_val = fn in val_filenames
            in_labeled = fn in labeled_keys
            in_train = fn in train_filenames

            crop_records.append({
                "filename": fn,
                "dir": dn,
                "path": str(img_path),
                "sha256": sha,
                "phash_bits": ph,
                "phash_hex": phash_hex(ph),
                "in_val": in_val,
                "in_labeled": in_labeled,
                "in_train": in_train,
            })

            if ph is None:
                failed_crops.append((fn, dn))

            # Collision tracking
            if fn in seen_files:
                pass  # same name in multiple dirs — normal
            else:
                seen_files[fn] = dn

        log(f"    hashed in {elapsed(t0)}")

    total_crops = len(crop_records)
    log(f"\n  Total crop files hashed: {total_crops}")
    if failed_crops:
        log(f"  WARNING: {len(failed_crops)} crops could not be read")

    # Build lookup: filename → list of records (a file can appear in multiple dirs)
    fn_to_records = defaultdict(list)
    for rec in crop_records:
        fn_to_records[rec["filename"]].append(rec)

    # --- B2. (n)-suffix verification for crops ---
    log("\n--- B2. Verifying (n)-suffix copies in crops ---")
    crop_dup_total = 0
    crop_dup_match = 0
    crop_dup_mismatch = 0
    crop_dup_base_missing = 0

    # Group by directory for within-dir checks
    by_dir = defaultdict(dict)
    for rec in crop_records:
        by_dir[rec["dir"]][rec["filename"]] = rec["sha256"]

    for dn, file_map in by_dir.items():
        for fn in file_map:
            if DUP_SUFFIX.search(fn):
                crop_dup_total += 1
                base = strip_dup_suffix(fn)
                if base in file_map:
                    if file_map[fn] == file_map[base]:
                        crop_dup_match += 1
                    else:
                        crop_dup_mismatch += 1
                else:
                    crop_dup_base_missing += 1

    log(f"  Crop files with (n) suffix: {crop_dup_total}")
    log(f"    Byte-identical to base (same SHA-256): {crop_dup_match}")
    log(f"    DIFFERENT from base: {crop_dup_mismatch}")
    log(f"    Base not found in same dir: {crop_dup_base_missing}")

    # --- B3. Literal duplicates across CRNN train/val ---
    log("\n--- B3. Literal duplicates (SHA-256) in CRNN train vs val ---")

    # For CRNN, "train" = labeled crops NOT in val; "val" = crops in val_filenames
    # We need to match filenames → SHA-256. A filename may exist in multiple dirs.
    # The training script finds the FIRST occurrence across CROP_DIRS.
    # Let's replicate that: first-occurrence wins.
    first_occurrence = {}
    for rec in crop_records:
        fn = rec["filename"]
        if fn not in first_occurrence:
            first_occurrence[fn] = rec

    val_shas = {}
    train_shas = {}
    for fn, rec in first_occurrence.items():
        if fn in val_filenames:
            val_shas[fn] = rec["sha256"]
        elif fn in train_filenames:
            train_shas[fn] = rec["sha256"]

    log(f"  CRNN val crops found on disk: {len(val_shas)} / {len(val_filenames)}")
    log(f"  CRNN train crops found on disk: {len(train_shas)} / {len(train_filenames)}")

    # Check: same SHA-256 appearing in both train and val
    val_sha_set = set(val_shas.values())
    train_sha_set = set(train_shas.values())
    shared_shas = val_sha_set & train_sha_set
    log(f"  SHA-256 hashes shared between train and val: {len(shared_shas)}")

    cross_crnn_literal = []
    if shared_shas:
        sha_to_val = defaultdict(list)
        sha_to_train = defaultdict(list)
        for fn, sha in val_shas.items():
            if sha in shared_shas:
                sha_to_val[sha].append(fn)
        for fn, sha in train_shas.items():
            if sha in shared_shas:
                sha_to_train[sha].append(fn)
        for sha in shared_shas:
            for vf in sha_to_val[sha]:
                for tf in sha_to_train[sha]:
                    cross_crnn_literal.append((vf, "val", tf, "train", sha))
        log(f"  Cross-partition byte-identical pairs: {len(cross_crnn_literal)}")

    # --- B4. pHash near-duplicates across CRNN train/val ---
    log("\n--- B4. Near-duplicate clusters (pHash) across CRNN train/val ---")

    # Build arrays for train+val crops with valid pHash
    crnn_valid = []
    for fn, rec in first_occurrence.items():
        if fn in val_filenames or fn in train_filenames:
            if rec["phash_bits"] is not None:
                partition = "val" if fn in val_filenames else "train"
                crnn_valid.append((fn, partition, rec["sha256"], rec["phash_bits"]))

    n_crnn = len(crnn_valid)
    log(f"  CRNN crops with valid pHash (train+val): {n_crnn}")

    if n_crnn > 0:
        t0 = time.time()
        hash_matrix = np.stack([v[3] for v in crnn_valid]).astype(np.int8)
        S = 2 * hash_matrix - 1
        dot = S.astype(np.int32) @ S.T.astype(np.int32)
        dist = (PHASH_BITS - dot) // 2
        np.fill_diagonal(dist, PHASH_BITS + 1)
        log(f"  Distance matrix ({n_crnn}×{n_crnn}) computed in {elapsed(t0)}")

        uf = UnionFind(n_crnn)
        ii, jj = np.where(dist <= HAMMING_THRESHOLD)
        edge_count = 0
        for i, j in zip(ii, jj):
            if i < j:
                uf.union(int(i), int(j))
                edge_count += 1
        log(f"  Edges (hamming ≤ {HAMMING_THRESHOLD}): {edge_count}")

        clusters = defaultdict(list)
        for idx in range(n_crnn):
            clusters[uf.find(idx)].append(idx)
        multi = {r: m for r, m in clusters.items() if len(m) > 1}

        cross_crnn_phash = []
        within_crnn_phash = []
        for root, members in multi.items():
            parts = set(crnn_valid[m][1] for m in members)
            if len(parts) > 1:
                cross_crnn_phash.append(members)
            else:
                within_crnn_phash.append(members)

        log(f"  Clusters ≥ 2 members: {len(multi)}")
        log(f"    Within same partition: {len(within_crnn_phash)}")
        log(f"    ACROSS train/val: {len(cross_crnn_phash)} "
            f"({sum(len(c) for c in cross_crnn_phash)} crops)")
    else:
        cross_crnn_phash = []
        within_crnn_phash = []

    # Build CSV rows for cross-partition clusters
    cross_crnn_phash_rows = []
    for cid, members in enumerate(cross_crnn_phash):
        for m in members:
            fn, part, sha, ph = crnn_valid[m]
            cross_crnn_phash_rows.append({
                "cluster_id": cid,
                "filename": fn,
                "partition": part,
                "sha256": sha,
                "phash": phash_hex(ph),
            })

    return {
        "crop_records": crop_records,
        "cross_literal": cross_crnn_literal,
        "cross_phash_rows": cross_crnn_phash_rows,
        "summary": {
            "total_crops": total_crops,
            "failed_crops": len(failed_crops),
            "val_found": len(val_shas),
            "train_found": len(train_shas),
            "shared_shas": len(shared_shas),
            "cross_literal_pairs": len(cross_crnn_literal),
            "cross_phash_clusters": len(cross_crnn_phash),
            "within_phash_clusters": len(within_crnn_phash),
            "crop_dup_suffix_total": crop_dup_total,
            "crop_dup_suffix_match": crop_dup_match,
            "crop_dup_suffix_mismatch": crop_dup_mismatch,
            "crop_dup_suffix_base_missing": crop_dup_base_missing,
        },
    }


# ===== CSV WRITERS =====

def write_yolo_hashes_csv(path, records):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["filename", "split", "sha256", "phash"])
        for fn, sp, sha, _, phex in records:
            w.writerow([fn, sp, sha, phex])


def write_crnn_hashes_csv(path, crop_records):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["filename", "dir", "sha256", "phash", "in_val", "in_labeled", "in_train"])
        for rec in crop_records:
            w.writerow([
                rec["filename"], rec["dir"], rec["sha256"], rec["phash_hex"],
                rec["in_val"], rec["in_labeled"], rec["in_train"],
            ])


def write_cross_literal_csv(path, pairs):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["file_1", "split_1", "file_2", "split_2", "sha256"])
        for row in pairs:
            w.writerow(row)


def write_cross_phash_csv(path, rows):
    if not rows:
        return
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)


# ===== MAIN =====

def main():
    parser = argparse.ArgumentParser(description="P0-A: Dataset integrity audit (READ-ONLY)")
    parser.add_argument("--yolo-only", action="store_true", help="audit only the YOLO dataset")
    parser.add_argument("--crnn-only", action="store_true", help="audit only the CRNN crops")
    args = parser.parse_args()

    do_yolo = not args.crnn_only
    do_crnn = not args.yolo_only

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORT_DIR / "audit_report.txt"
    report_lines = []

    def log(msg=""):
        print(msg)
        report_lines.append(msg)

    log(f"P0-A Dataset Integrity Audit — {time.strftime('%Y-%m-%d %H:%M:%S')}")
    log(f"Root: {ROOT}")
    log(f"Report dir: {REPORT_DIR}")
    log(f"pHash: {PHASH_SIZE}×{PHASH_SIZE}, threshold ≤ {HAMMING_THRESHOLD}")
    log(f"Mode: {'YOLO only' if args.yolo_only else 'CRNN only' if args.crnn_only else 'Full audit'}")

    yolo_result = None
    crnn_result = None

    if do_yolo:
        t_yolo = time.time()
        yolo_result = audit_yolo(log)
        log(f"\n  YOLO audit completed in {elapsed(t_yolo)}")

        # Write CSVs
        write_yolo_hashes_csv(REPORT_DIR / "yolo_hashes.csv", yolo_result["records"])
        log(f"  Wrote yolo_hashes.csv ({len(yolo_result['records'])} rows)")

        write_cross_literal_csv(
            REPORT_DIR / "yolo_cross_literal.csv",
            yolo_result["cross_literal_pairs"],
        )
        log(f"  Wrote yolo_cross_literal.csv ({len(yolo_result['cross_literal_pairs'])} rows)")

        write_cross_phash_csv(
            REPORT_DIR / "yolo_cross_phash.csv",
            yolo_result["cross_phash_rows"],
        )
        log(f"  Wrote yolo_cross_phash.csv ({len(yolo_result['cross_phash_rows'])} rows)")

    if do_crnn:
        t_crnn = time.time()
        crnn_result = audit_crnn(log)
        log(f"\n  CRNN audit completed in {elapsed(t_crnn)}")

        write_crnn_hashes_csv(REPORT_DIR / "crnn_hashes.csv", crnn_result["crop_records"])
        log(f"  Wrote crnn_hashes.csv ({len(crnn_result['crop_records'])} rows)")

        write_cross_literal_csv(
            REPORT_DIR / "crnn_cross_literal.csv",
            crnn_result["cross_literal"],
        )
        log(f"  Wrote crnn_cross_literal.csv ({len(crnn_result['cross_literal'])} rows)")

        write_cross_phash_csv(
            REPORT_DIR / "crnn_cross_phash.csv",
            crnn_result["cross_phash_rows"],
        )
        log(f"  Wrote crnn_cross_phash.csv ({len(crnn_result['cross_phash_rows'])} rows)")

    # --- Final summary ---
    log("\n" + "=" * 70)
    log("FINAL SUMMARY")
    log("=" * 70)

    if yolo_result:
        ys = yolo_result["summary"]
        log(f"\nYOLO Detection Dataset:")
        log(f"  Total images: {ys['total']}  (failed reads: {ys['failed_reads']})")
        log(f"  (n)-suffix files: {ys['dup_suffix_total']}")
        log(f"    byte-identical to base: {ys['dup_suffix_match']}")
        log(f"    DIFFERENT from base: {ys['dup_suffix_mismatch']}")
        log(f"    base not found: {ys['dup_suffix_base_missing']}")
        log(f"  Cross-split literal duplicates: {ys['cross_literal_hashes']} unique hashes, "
            f"{ys['cross_literal_pairs']} pairs")
        log(f"  pHash clusters within split: {ys['phash_within_clusters']}")
        log(f"  pHash clusters ACROSS splits: {ys['phash_cross_clusters']}")
        log(f"  Roboflow sources in >1 split: {ys['cross_sources']}")

    if crnn_result:
        cs = crnn_result["summary"]
        log(f"\nCRNN OCR Crops:")
        log(f"  Total crop files scanned: {cs['total_crops']}  (failed reads: {cs['failed_crops']})")
        log(f"  Val found on disk: {cs['val_found']}")
        log(f"  Train found on disk: {cs['train_found']}")
        log(f"  (n)-suffix crop files: {cs['crop_dup_suffix_total']}")
        log(f"    byte-identical to base: {cs['crop_dup_suffix_match']}")
        log(f"    DIFFERENT from base: {cs['crop_dup_suffix_mismatch']}")
        log(f"    base not found: {cs['crop_dup_suffix_base_missing']}")
        log(f"  SHA-256 hashes shared train↔val: {cs['shared_shas']}")
        log(f"  Cross-partition literal pairs: {cs['cross_literal_pairs']}")
        log(f"  pHash clusters within partition: {cs['within_phash_clusters']}")
        log(f"  pHash clusters ACROSS train/val: {cs['cross_phash_clusters']}")

    log(f"\nAudit completed at {time.strftime('%Y-%m-%d %H:%M:%S')}")

    # Write the text report
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(report_lines) + "\n")
    print(f"\nFull report saved to: {report_path}")


if __name__ == "__main__":
    main()
