# CricScore ML – Ball & Stump Detection (LBW Review)

YOLOv8-based computer-vision pipeline for the CricScore app: detects the cricket
ball and stumps in delivery footage, tracks the ball with a Kalman filter, and
predicts its trajectory after impact.

See [training/README.md](training/README.md) for the full training pipeline and
[training/TRAJECTORY_README.md](training/TRAJECTORY_README.md) for trajectory prediction.

## Layout

```
ml/
├── Model1/                 # Roboflow "ball-tracking" export (ball, 573 images)   – data not committed
├── Model2/                 # Roboflow "cricket-dataset" export (ball+stump, 7450) – data not committed
└── training/
    ├── prepare_datasets.py # builds ball_detector/dataset and stump_detector/dataset
    ├── extract_frames.py   # pulls frames from Kaggle delivery videos
    ├── inference.py        # LBWDetector: dual-model inference + tracking + trajectory
    ├── trajectory_example.py
    ├── ball_detector/train.py
    └── */runs/*/           # args.yaml + results.csv from past training runs
```

## What is not in git

Datasets, model weights (`*.pt`), training images/plots and videos are excluded
(see `.gitignore`) because they are several GB and exceed GitHub's limits.

To reproduce:

1. Download the Roboflow exports into `Model1/` and `Model2/` (URLs in each `data.yaml`),
   in YOLOv8 format, keeping the `train/ valid/ test/` folders.
2. `cd training && pip install -r requirements.txt`
3. `python prepare_datasets.py`
4. `cd ball_detector && python train.py` (and likewise for the stump detector)

Trained weights are expected at `training/<model>_detector/runs/<model>_detect/weights/best.pt`.
