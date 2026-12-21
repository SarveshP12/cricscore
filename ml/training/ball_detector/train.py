"""
Ball Detector – YOLOv8x Training Script
========================================
Trains a YOLOv8x (extra-large, 68.2M params) model to detect cricket balls.

Usage:
    python train.py                    # default settings
    python train.py --epochs 150       # custom epochs
    python train.py --resume           # resume from last checkpoint
"""

import os
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"

import argparse
from pathlib import Path
from ultralytics import YOLO

try:
    import torch
    CUDA_AVAILABLE = torch.cuda.is_available()
    DEFAULT_DEVICE = "0" if CUDA_AVAILABLE else "cpu"
    GPU_NAME = torch.cuda.get_device_name(0) if CUDA_AVAILABLE else None
except Exception:
    CUDA_AVAILABLE = False
    DEFAULT_DEVICE = "cpu"
    GPU_NAME = None


# ── Paths ───────────────────────────────────────────────────────────────────
SCRIPT_DIR  = Path(__file__).resolve().parent
DATA_YAML   = SCRIPT_DIR / "dataset" / "data.yaml"
PROJECT_DIR = SCRIPT_DIR / "runs"


def parse_args():
    parser = argparse.ArgumentParser(description="Train YOLOv8 Ball Detector")
    parser.add_argument("--model",   type=str,   default="yolov8x.pt",
                        help="Base model (yolov8x.pt best for small objects like cricket balls)")
    parser.add_argument("--epochs",  type=int,   default=250,
                        help="Number of training epochs (optimized for RTX 4050)")
    parser.add_argument("--imgsz",   type=int,   default=832,
                        help="Input image size (1280 optimal for RTX 4050 6GB VRAM)")
    parser.add_argument("--batch",   type=int,   default=4,
                        help="Batch size (2 optimal for RTX 4050)")
    parser.add_argument("--device",  type=str,   default="0",
                        help="Device: '0' for Nvidia GPU (forced default)")
    parser.add_argument("--resume",  action="store_true",
                        help="Resume training from last checkpoint")
    parser.add_argument("--workers", type=int,   default=4,
                        help="Number of data-loader workers")
    return parser.parse_args()


def main():
    args = parse_args()

    print("=" * 60)
    print("  Ball Detector – YOLOv8 Training")
    print("=" * 60)
    if CUDA_AVAILABLE:
        print(f"  GPU        : {GPU_NAME}")
    else:
        print("  GPU        : Not available (using CPU)")
    print(f"  Base model : {args.model}")
    print(f"  Data config: {DATA_YAML}")
    print(f"  Epochs     : {args.epochs}")
    print(f"  Image size : {args.imgsz}")
    print(f"  Batch size : {args.batch}")
    print(f"  Device     : {args.device}")
    print("=" * 60)

    # ── Load model ──────────────────────────────────────────────────────────
    if args.resume:
        last_ckpt = PROJECT_DIR / "ball_detect" / "weights" / "last.pt"
        if not last_ckpt.exists():
            raise FileNotFoundError(
                f"No checkpoint found at {last_ckpt}. "
                "Train from scratch first."
            )
        model = YOLO(str(last_ckpt))
        print(f"\nResuming from {last_ckpt}\n")
    else:
        model = YOLO(args.model)

    # ── Train ───────────────────────────────────────────────────────────────
    #   Ball is a tiny object — use aggressive augmentation and more epochs
    results = model.train(
        resume=args.resume,
        data=str(DATA_YAML),
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        device=args.device,
        workers=args.workers,
        project=str(PROJECT_DIR),
        name="ball_detect",
        exist_ok=True,
        pretrained=True,
        optimizer="AdamW",
        lr0=0.0005,            # Lower LR for larger model (YOLOv8x)
        lrf=0.005,             # Deeper final LR decay
        cos_lr=True,           # cosine annealing schedule
        warmup_epochs=5,       # Warmup for stability
        warmup_momentum=0.5,   # Gradual momentum increase
        patience=75,           # Increased patience for YOLOv8x convergence
        # Advanced optimization
        weight_decay=0.0005,   # L2 regularization
        momentum=0.937,        # SGD-style momentum
        save=True,
        save_period=10,
        plots=True,
        verbose=True,
        # ── Small Object Optimized Hyperparameters ────────────────────────
        cls=0.3,               # Lower cls loss for better small object classification
        box=10.0,              # Higher box loss for precise localization
        dfl=2.0,               # Distribution focal loss for better bbox regression
        # ── Enhanced Augmentation for Small Objects ──
        augment=True,
        mosaic=0.8,            # Slightly reduced mosaic (can hurt small objects)
        mixup=0.3,             # Moderate mixup for better generalization
        copy_paste=0.8,        # Increased copy-paste for more ball instances
        degrees=10.0,          # Reduced rotation to preserve ball shape
        translate=0.15,        # More conservative translation
        scale=0.5,             # More conservative scaling for small objects
        shear=2.0,             # Added shear augmentation
        perspective=0.0002,    # Small perspective changes
        fliplr=0.5,            # horizontal flip
        flipud=0.0,            # no vertical flip (cricket is upright)
        hsv_h=0.01,            # Reduced hue changes (ball color consistency)
        hsv_s=0.5,             # Moderate saturation changes
        hsv_v=0.3,             # Reduced brightness changes
        erasing=0.1,           # Reduced random erasing (preserve small objects)
    )

    # ── Validate ────────────────────────────────────────────────────────────
    print("\n" + "=" * 60)
    print("  Validation")
    print("=" * 60)
    metrics = model.val()
    print(f"  mAP50     : {metrics.box.map50:.4f}")
    print(f"  mAP50-95  : {metrics.box.map:.4f}")

    # ── Export best weights ─────────────────────────────────────────────────
    best_pt = PROJECT_DIR / "ball_detect" / "weights" / "best.pt"
    print(f"\n  Best weights saved to: {best_pt}")
    print("  To use in inference:  YOLO('{best_pt}')")

    return results


if __name__ == "__main__":
    main()
