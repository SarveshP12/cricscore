# LBW Review System – YOLO Training Pipeline

Two **separate** YOLOv8 object-detection models for cricket LBW review:

| Model | Class | Source Data |
|-------|-------|-------------|
| **Ball Detector** | `ball` (class 0) | Model1 (Roboflow) + Model2 ball annotations + Kaggle |
| **Stump Detector** | `stump` (class 0) | Model2 stump annotations (remapped) |

---

## Directory Structure

```
backend/training/
├── requirements.txt          # Python dependencies
├── prepare_datasets.py       # Split & prepare datasets from Model1 / Model2
├── extract_frames.py         # Extract frames from Kaggle cricket videos
├── inference.py              # Dual-model inference (FastAPI-ready)
├── README.md                 # This file
│
├── ball_detector/
│   ├── dataset/
│   │   ├── data.yaml         # nc=1, names=['ball']
│   │   ├── images/
│   │   │   ├── train/
│   │   │   └── val/
│   │   └── labels/
│   │       ├── train/
│   │       └── val/
│   ├── train.py              # Training script
│   └── runs/                 # (created by training)
│
├── stump_detector/
│   ├── dataset/
│   │   ├── data.yaml         # nc=1, names=['stump']
│   │   ├── images/
│   │   │   ├── train/
│   │   │   └── val/
│   │   └── labels/
│   │       ├── train/
│   │       └── val/
│   ├── train.py              # Training script
│   └── runs/                 # (created by training)
│
└── extracted_frames/         # (created by extract_frames.py)
```

---

## Quick Start

### 1. Install dependencies

```bash
cd backend/training
pip install -r requirements.txt
```

### 2. Prepare datasets

```bash
python prepare_datasets.py
```

This will:
- Copy **Model1** ball images → `ball_detector/dataset/`
- Extract ball annotations (class 0) from **Model2** → `ball_detector/dataset/`
- Extract stump annotations (class 1) from **Model2**, remap to class 0 → `stump_detector/dataset/`
- (Optional) Download extra ball images from Kaggle via `kagglehub`

### 3. Train Ball Detector

```bash
cd ball_detector
python train.py --epochs 100 --device 0
```

### 4. Train Stump Detector

```bash
cd ../stump_detector
python train.py --epochs 100 --device 0
```

### 5. Run Inference

```bash
cd ..
python inference.py --image path/to/frame.jpg --save
python inference.py --video path/to/delivery.mp4
```

---

## Training Options

Both `train.py` scripts accept:

| Flag | Default | Description |
|------|---------|-------------|
| `--model` | `yolov8n.pt` | Base YOLOv8 model |
| `--epochs` | `100` | Training epochs |
| `--imgsz` | `640` | Input image size |
| `--batch` | `16` | Batch size |
| `--device` | `0` | GPU device (`0`, `cpu`) |
| `--resume` | — | Resume from last checkpoint |
| `--workers` | `4` | Dataloader workers |

---

## FastAPI Integration

The `LBWDetector` class in `inference.py` is designed for direct use in FastAPI:

```python
from training.inference import LBWDetector

# Initialize once at startup
detector = LBWDetector(
    ball_model_path="training/ball_detector/runs/ball_detect/weights/best.pt",
    stump_model_path="training/stump_detector/runs/stump_detect/weights/best.pt",
    device="0",
)

# Per-request inference
@app.post("/analyze-frame")
async def analyze_frame(frame: np.ndarray):
    detections = detector.detect_all(frame)
    return detections  # {"ball": [...], "stump": [...]}
```

---

## Frame Extraction (Optional)

To extract frames from cricket delivery videos for additional annotation:

```bash
python extract_frames.py
```

Downloads videos from Kaggle (`shujaanazhar/cricket-videos-of-legal-wide-lbw-and-no-balls`),
extracts every 5th frame to `extracted_frames/`. These need manual annotation
before training.

---

## Data Sources

| Source | Type | Count | Classes |
|--------|------|-------|---------|
| Model1 (Roboflow) | Ball tracking | ~573 images | ball |
| Model2 (Roboflow) | Cricket dataset | ~7450 images | ball, stump |
| Kaggle (kushagra3204) | Ball images | variable | ball |
| Kaggle (shujaanazhar) | Delivery videos | variable | needs annotation |
