"""
Dataset Preparation Script for LBW Review System
=================================================
Prepares two SEPARATE datasets:
  1. Ball Detector   – class 0: ball
  2. Stump Detector  – class 0: stump

Data sources
------------
- Existing Roboflow exports in ../Model1 (ball only) and ../Model2 (ball + stump)
- Kagglehub: kushagra3204/cricket-ball-dataset-for-yolo  (extra ball images)

Model2 contains both classes (0=ball, 1=stump).  This script splits them:
  • Ball images  → ball_detector/dataset/
  • Stump labels → re-mapped to class 0 → stump_detector/dataset/

Fixes applied vs original:
  • Source-prefixed filenames (m1_/m2_/kag_) prevent silent filename collisions
    between Model1 and Model2 – every image is now counted.
  • Stump-only frames from Model2 are added to ball_detector as hard negatives
    (empty label files) so the model learns not to confuse stumps with balls.
  • Background images (empty label files) from Model1 are preserved correctly.
"""

import os
import shutil
import glob
import random
from pathlib import Path

# ── paths ───────────────────────────────────────────────────────────────────
BASE_DIR     = Path(__file__).resolve().parent
BACKEND_DIR  = BASE_DIR.parent

MODEL1_DIR   = BACKEND_DIR / "Model1"     # ball only  (nc=1, names=['ball'])
MODEL2_DIR   = BACKEND_DIR / "Model2"     # ball+stump (nc=2, names=['ball','stump'])

BALL_DATASET   = BASE_DIR / "ball_detector"   / "dataset"
STUMP_DATASET  = BASE_DIR / "stump_detector"  / "dataset"

RANDOM_SEED = 42
random.seed(RANDOM_SEED)


# ── helpers ─────────────────────────────────────────────────────────────────
def clean_and_create_dirs(dataset_root: Path):
    """Remove old data and (re-)create images/ and labels/ sub-folders."""
    if dataset_root.exists():
        shutil.rmtree(dataset_root)
    for split in ("train", "val"):
        (dataset_root / "images" / split).mkdir(parents=True, exist_ok=True)
        (dataset_root / "labels" / split).mkdir(parents=True, exist_ok=True)


def copy_pair(img_src: Path, lbl_src: Path, img_dst: Path, lbl_dst: Path,
              prefix: str = ""):
    """
    Copy an image and its label file to the destination folders.
    Optional prefix avoids filename collisions between sources.
    If label does not exist, writes an empty label file (background image).
    """
    dst_name = prefix + img_src.name
    shutil.copy2(str(img_src), str(img_dst / dst_name))
    lbl_dst_file = lbl_dst / (prefix + img_src.stem + ".txt")
    if lbl_src.exists():
        shutil.copy2(str(lbl_src), str(lbl_dst_file))
    else:
        # Background image – write empty label so YOLO counts it correctly
        lbl_dst_file.write_text("")


def remap_label(src_label: Path, dst_label: Path, keep_class: int, new_class: int = 0):
    """
    Read a YOLO label, keep only rows with `keep_class`, and write them
    back with the class id changed to `new_class`.
    Returns True if at least one line was kept.
    """
    kept = []
    with open(src_label, "r") as f:
        for line in f:
            parts = line.strip().split()
            if len(parts) >= 5 and int(parts[0]) == keep_class:
                parts[0] = str(new_class)
                kept.append(" ".join(parts))
    if kept:
        with open(dst_label, "w") as f:
            f.write("\n".join(kept) + "\n")
        return True
    return False


def image_for_label(label_path: Path, images_dir: Path) -> Path | None:
    """Find matching image for a given label file."""
    stem = label_path.stem
    for ext in (".jpg", ".jpeg", ".png", ".bmp", ".webp"):
        candidate = images_dir / (stem + ext)
        if candidate.exists():
            return candidate
    return None


def _find_image_label_dirs(root: Path):
    """Recursively find all (images_dir, labels_dir) pairs under root."""
    results = []
    for dirpath in sorted(root.rglob("images")):
        if dirpath.is_dir():
            lbl_dir = dirpath.parent / "labels"
            if lbl_dir.is_dir():
                results.append((dirpath, lbl_dir))
    return results


def create_data_yaml(dataset_root: Path, class_names: list, nc: int):
    """Create a dataset.yaml file for YOLOv8."""
    yaml_content = f"""path: {dataset_root.resolve().as_posix()}
train: images/train
val: images/val

nc: {nc}
names: {class_names}
"""
    with open(dataset_root / "dataset.yaml", "w") as f:
        f.write(yaml_content)
    # Also save as data.yaml for compatibility
    with open(dataset_root / "data.yaml", "w") as f:
        f.write(yaml_content)


# ── 1. Copy Model1 → ball_detector ─────────────────────────────────────────
def prepare_ball_from_model1():
    """Copy ALL Model1 images (ball-only Roboflow) into ball_detector/dataset.
    Prefix 'm1_' prevents filename collisions with Model2 images.
    Images without a label file are kept as background negatives.
    """
    print("\n[1/4] Copying Model1 → ball_detector ...")
    mapping = {"train": "train", "valid": "val", "test": "train"}  # merge test into train
    added_train = added_val = 0

    for src_split, dst_split in mapping.items():
        img_dir = MODEL1_DIR / src_split / "images"
        lbl_dir = MODEL1_DIR / src_split / "labels"
        if not img_dir.exists():
            continue

        dst_img = BALL_DATASET / "images" / dst_split
        dst_lbl = BALL_DATASET / "labels" / dst_split

        for img_path in img_dir.iterdir():
            if img_path.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp", ".webp"):
                lbl_path = lbl_dir / (img_path.stem + ".txt")
                copy_pair(img_path, lbl_path, dst_img, dst_lbl, prefix="m1_")
                if dst_split == "train":
                    added_train += 1
                else:
                    added_val += 1

    print(f"     Ball from Model1:  train={added_train}, val={added_val}")


# ── 2. Extract ball & stump-only labels from Model2 → ball_detector ────────
def prepare_ball_from_model2():
    """
    For every Model2 image:
      - Has ball annotation  → copy with ball labels (class 0) as positive.
      - Stump-only, no ball  → copy with EMPTY label as hard negative so the
                               model learns not to confuse stumps with balls.
    Prefix 'm2_' prevents any filename collision with Model1 images.
    """
    print("\n[2/4] Extracting ball/stump-negative annotations from Model2 ...")
    mapping = {"train": "train", "valid": "val", "test": "train"}

    added_ball = added_neg = 0
    for src_split, dst_split in mapping.items():
        img_dir = MODEL2_DIR / src_split / "images"
        lbl_dir = MODEL2_DIR / src_split / "labels"
        if not lbl_dir.exists():
            continue

        dst_img = BALL_DATASET / "images" / dst_split
        dst_lbl = BALL_DATASET / "labels" / dst_split

        for lbl_path in lbl_dir.glob("*.txt"):
            img_path = image_for_label(lbl_path, img_dir)
            if not img_path:
                continue

            dst_img_file = dst_img / ("m2_" + img_path.name)
            dst_lbl_file = dst_lbl / ("m2_" + lbl_path.name)

            # Try to extract ball (class 0) annotations
            has_ball = remap_label(lbl_path, dst_lbl_file, keep_class=0, new_class=0)

            if has_ball:
                # Positive: image has ball annotations
                shutil.copy2(str(img_path), str(dst_img_file))
                added_ball += 1
            else:
                # Hard negative: stump-only frame – write empty label
                shutil.copy2(str(img_path), str(dst_img_file))
                dst_lbl_file.write_text("")
                added_neg += 1

    print(f"     Added {added_ball} ball images + {added_neg} hard negatives from Model2")


# ── 3. Extract stump labels from Model2 → stump_detector ───────────────────
def prepare_stump_from_model2():
    """Extract class-1 (stump) annotations from Model2, remap to class 0.
    Prefix 'm2_' used for consistency (no other source feeds stump_detector).
    """
    print("\n[3/4] Extracting stump annotations from Model2 ...")
    mapping = {"train": "train", "valid": "val", "test": "train"}

    added = 0
    for src_split, dst_split in mapping.items():
        img_dir = MODEL2_DIR / src_split / "images"
        lbl_dir = MODEL2_DIR / src_split / "labels"
        if not lbl_dir.exists():
            continue

        dst_img = STUMP_DATASET / "images" / dst_split
        dst_lbl = STUMP_DATASET / "labels" / dst_split

        for lbl_path in lbl_dir.glob("*.txt"):
            tmp = dst_lbl / ("m2_" + lbl_path.name)
            if remap_label(lbl_path, tmp, keep_class=1, new_class=0):
                img_path = image_for_label(lbl_path, img_dir)
                if img_path:
                    shutil.copy2(str(img_path), str(dst_img / ("m2_" + img_path.name)))
                    added += 1
                else:
                    tmp.unlink(missing_ok=True)

    print(f"     Added {added} stump images from Model2")


# ── 4. (Optional) Download extra ball images from Kaggle ────────────────────
def prepare_ball_from_kaggle():
    """
    Download kushagra3204/cricket-ball-dataset-for-yolo via kagglehub.
    Skipped gracefully if kagglehub is not installed or auth fails.
    """
    print("\n[4/4] Attempting Kaggle ball dataset download ...")
    try:
        import kagglehub
        path = kagglehub.dataset_download("kushagra3204/cricket-ball-dataset-for-yolo")
        print(f"     Downloaded to: {path}")

        kaggle_root = Path(path)
        # Walk the download tree to find any images/ + labels/ pair
        found = False
        for candidate in _find_image_label_dirs(kaggle_root):
            img_dir, lbl_dir = candidate
            dst_img = BALL_DATASET / "images" / "train"
            dst_lbl = BALL_DATASET / "labels" / "train"
            added = 0
            for img_path in img_dir.iterdir():
                if img_path.suffix.lower() in (".jpg", ".jpeg", ".png"):
                    lbl = lbl_dir / (img_path.stem + ".txt")
                    if lbl.exists():
                        # Use 'kag_' prefix to avoid collisions with Model1/Model2
                        dst_name = "kag_" + img_path.name
                        if not (dst_img / dst_name).exists():
                            shutil.copy2(str(img_path), str(dst_img / dst_name))
                            shutil.copy2(str(lbl), str(dst_lbl / ("kag_" + lbl.name)))
                            added += 1
            if added:
                found = True
                print(f"     Added {added} extra ball images from Kaggle ({img_dir.parent.name})")
        if not found:
            print("     Could not locate images/labels inside Kaggle download")
    except ImportError:
        print("     kagglehub not installed – skipping Kaggle download")
    except Exception as e:
        print(f"     Kaggle download failed: {e}")


# ── main ────────────────────────────────────────────────────────────────────
def main():
    print("=" * 60)
    print("  LBW Review System – Dataset Preparation")
    print("=" * 60)

    clean_and_create_dirs(BALL_DATASET)
    clean_and_create_dirs(STUMP_DATASET)

    create_data_yaml(BALL_DATASET,  class_names=["ball"],  nc=1)
    create_data_yaml(STUMP_DATASET, class_names=["stump"], nc=1)

    prepare_ball_from_model1()
    prepare_ball_from_model2()
    prepare_stump_from_model2()
    prepare_ball_from_kaggle()

    # ── Summary ─────────────────────────────────────────────────────────────
    print("\n" + "=" * 60)
    print("  Dataset Summary")
    print("=" * 60)
    for name, root in [("Ball Detector", BALL_DATASET),
                        ("Stump Detector", STUMP_DATASET)]:
        for split in ("train", "val"):
            n_img = len(list((root / "images" / split).glob("*")))
            n_lbl = len(list((root / "labels" / split).glob("*")))
            print(f"  {name:16s}  {split:5s}:  {n_img:5d} images, {n_lbl:5d} labels")

    print("\nDone!  Datasets ready at:")
    print(f"  Ball   → {BALL_DATASET}")
    print(f"  Stump  → {STUMP_DATASET}")


if __name__ == "__main__":
    main()
