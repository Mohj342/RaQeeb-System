"""One-time migration: consolidate all prior labeling work into a single
dual-field label store (outputs/labeling_1000/labels.json) with ONE
consistent schema, ready for ai_engine/labeling_tool.py.

Sources merged:
  - outputs/ocr_eval/labels.json    (333 entries, old "gov-plate" string
                                      format, e.g. "2-154459" or "" for
                                      excluded)
  - outputs/pilot_labeling/labels.json (15 entries, already dual-field -
                                         copied through unchanged)

Every migrated record gets a "source" tag so its origin stays traceable:
  "legacy_v1v2v3"  - from the 73-image V1/V2/V3 evaluation batch
  "legacy_batch2"  - from the 279-image second labeling batch
  "pilot"          - from the 15-image multi-user pilot test

Takes a timestamped backup of both source files (and of any pre-existing
outputs/labeling_1000/labels.json) into outputs/labeling_1000/backups/
before writing anything.

Usage:
    python ai_engine/migrate_labels_to_dual_field.py
"""
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(r"C:\Users\Ghost\Desktop\RaQeeb-System")
OLD_LABELS = ROOT / "outputs" / "ocr_eval" / "labels.json"
PILOT_LABELS = ROOT / "outputs" / "pilot_labeling" / "labels.json"
OUT_DIR = ROOT / "outputs" / "labeling_1000"
OUT_LABELS = OUT_DIR / "labels.json"
BACKUP_DIR = OUT_DIR / "backups"

# filenames present in crops_batch2/ but not used in the original 73-image
# V1/V2/V3 batch are the "batch2" source; everything else with a value in
# outputs/ocr_eval/labels.json came from the first batch.
CROPS_V1 = ROOT / "outputs" / "ocr_eval" / "crops"
CROPS_BATCH2 = ROOT / "outputs" / "ocr_eval" / "crops_batch2"

ARABIC_INDIC = "٠١٢٣٤٥٦٧٨٩"
WESTERN = "0123456789"
AR2EN = str.maketrans(ARABIC_INDIC, WESTERN)


def timestamp():
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def backup(path: Path, tag: str):
    if not path.exists():
        return
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    dst = BACKUP_DIR / f"{tag}_{timestamp()}.json"
    shutil.copy(path, dst)
    print(f"backed up {path} -> {dst}")


def source_for(filename):
    if (CROPS_V1 / filename).exists():
        return "legacy_v1v2v3"
    if (CROPS_BATCH2 / filename).exists():
        return "legacy_batch2"
    return "legacy_unknown"


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    backup(OLD_LABELS, "ocr_eval_labels_pre_migration")
    backup(PILOT_LABELS, "pilot_labels_pre_migration")
    backup(OUT_LABELS, "labeling_1000_labels_pre_migration")

    consolidated = {}

    if OLD_LABELS.exists():
        with open(OLD_LABELS, encoding="utf-8") as f:
            old = json.load(f)
        n_labeled, n_excluded, n_unparseable = 0, 0, 0
        for filename, value in old.items():
            src = source_for(filename)
            if value and "-" not in value:
                print(f"  WARNING: unparseable value {value!r} for {filename}, treating as excluded")
                consolidated[filename] = {
                    "governorate": None,
                    "plate_number": None,
                    "annotator": "legacy_migration",
                    "status": "excluded",
                    "timestamp": None,
                    "source": src,
                }
                n_unparseable += 1
            elif value:  # "gov-plate" string
                gov, plate = value.split("-", 1)
                consolidated[filename] = {
                    "governorate": re.sub(r"[^0-9]", "", gov.translate(AR2EN)),
                    "plate_number": re.sub(r"[^0-9]", "", plate.translate(AR2EN)),
                    "annotator": "legacy_migration",
                    "status": "labeled",
                    "timestamp": None,
                    "source": src,
                }
                n_labeled += 1
            else:  # excluded / no visible plate
                consolidated[filename] = {
                    "governorate": None,
                    "plate_number": None,
                    "annotator": "legacy_migration",
                    "status": "excluded",
                    "timestamp": None,
                    "source": src,
                }
                n_excluded += 1
        print(f"migrated from outputs/ocr_eval/labels.json: {n_labeled} labeled, {n_excluded} excluded, {n_unparseable} unparseable (treated as excluded)")

    if PILOT_LABELS.exists():
        with open(PILOT_LABELS, encoding="utf-8") as f:
            pilot = json.load(f)
        for filename, record in pilot.items():
            record = dict(record)
            record["source"] = "pilot"
            consolidated[filename] = record
        print(f"merged from outputs/pilot_labeling/labels.json: {len(pilot)} entries")

    with open(OUT_LABELS, "w", encoding="utf-8") as f:
        json.dump(consolidated, f, ensure_ascii=False, indent=2)

    n_total = len(consolidated)
    n_labeled_total = sum(1 for r in consolidated.values() if r["status"] == "labeled")
    n_excluded_total = sum(1 for r in consolidated.values() if r["status"] == "excluded")
    print(f"\nconsolidated store: {OUT_LABELS}")
    print(f"total: {n_total}, labeled: {n_labeled_total}, excluded: {n_excluded_total}")


if __name__ == "__main__":
    main()
