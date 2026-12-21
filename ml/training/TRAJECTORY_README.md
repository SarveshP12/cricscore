# Ball Detection with Trajectory Prediction

This enhanced system provides cricket ball detection with physics-based trajectory prediction after impact detection.

## Features

- **Ball Detection**: YOLO-based cricket ball detection in video frames
- **Impact Detection**: Automatically detects when ball impacts with objects (bat, ground, etc.)
- **Trajectory Prediction**: Physics-based prediction of ball path after impact using:
  - Gravitational force
  - Air resistance (drag)
  - Ground bouncing with energy loss
  - Magnus effect (when spin data is available)
- **Real-time Visualization**: Shows predicted trajectory overlaid on video

## Installation

Ensure you have the required dependencies:

```bash
pip install ultralytics opencv-python numpy filterpy matplotlib
```

## Quick Start

### Command Line Usage

**Process a video with trajectory prediction:**
```bash
python inference.py --video path/to/cricket_video.mp4 --save --trajectory --fps 30
```

**Process with ground level calibration:**
```bash
python inference.py --video cricket.mp4 --ground-level 400 --scale-calib 23 0.229 --save
```

**Disable trajectory prediction:**
```bash
python inference.py --video cricket.mp4 --no-trajectory --save
```

### Python API Usage

```python
from training.inference import LBWDetector

# Initialize detector with trajectory prediction
detector = LBWDetector(
    use_trajectory_prediction=True,
    fps=30.0,
    device="0"  # Use "cpu" for CPU-only
)

# Optional: Calibrate scale (pixels to meters)
detector.calibrate_scale(stump_width_pixels=23, stump_width_meters=0.229)

# Optional: Set ground level for bounce prediction  
detector.set_ground_level(ground_y_pixels=400)

# Process frame
result = detector.detect_all(frame, frame_time)

# Access results
ball_detections = result["ball"]["detections"]
trajectory_prediction = result["ball"]["trajectory_prediction"]
impact_detected = result["ball"]["impact_detected"]
```

## Configuration Parameters

### Command Line Arguments

- `--trajectory` / `--no-trajectory`: Enable/disable trajectory prediction
- `--fps`: Video frame rate for trajectory calculations (default: 30)
- `--ground-level`: Ground level in pixels for bounce prediction
- `--scale-calib PIXELS METERS`: Calibrate pixel-to-meter conversion
- `--show-trajectory`: Show trajectory visualization (default: True)
- `--trajectory-length`: Max trajectory points to display (default: 50)

### Calibration

For accurate trajectory prediction, you should calibrate the system:

1. **Scale Calibration**: Measure a known object in pixels and provide real-world dimensions
   ```bash
   --scale-calib 23 0.229  # 23 pixels = 0.229 meters (cricket stump width)
   ```

2. **Ground Level**: Set the y-coordinate of the ground in pixels
   ```bash
   --ground-level 400  # Ground is at y=400 pixels
   ```

## Physics Model

The trajectory predictor uses the following physics:

### Forces Modeled:
- **Gravity**: Constant downward acceleration (9.81 m/s²)
- **Air Resistance**: Quadratic drag force opposing motion
- **Ground Interaction**: Bouncing with coefficient of restitution

### Impact Detection:
- Monitors velocity changes between frames
- Detects significant direction/speed changes indicating collision
- Triggers trajectory prediction after impact

### Prediction Algorithm:
1. Detect impact using velocity analysis
2. Extract post-impact velocity vector
3. Simulate trajectory using numerical integration
4. Continue until ball reaches ground or energy dissipates

## Output Format

The enhanced detector returns:

```python
{
    "ball": {
        "detections": [...],           # Standard YOLO detections
        "trajectory_prediction": {     # Physics-based prediction
            "x_coords": [...],         # Predicted x positions
            "y_coords": [...],         # Predicted y positions  
            "times": [...],            # Time stamps
            "impact_detected": bool    # Whether impact was detected
        },
        "impact_detected": bool,       # Impact detection flag
        "impact_frame": int           # Frame number of impact
    },
    "stump": [...],                   # Stump detections
    "trajectory_active": bool,        # Whether prediction is active
    "impact_detected": bool          # Global impact flag
}
```

## Examples

### Example 1: Basic Video Processing
```python
from training.inference import LBWDetector
import cv2

detector = LBWDetector(use_trajectory_prediction=True)

cap = cv2.VideoCapture("cricket.mp4")
while cap.isOpened():
    ret, frame = cap.read()
    if not ret:
        break
        
    result = detector.detect_all(frame)
    
    if result["ball"]["impact_detected"]:
        print("Impact detected! Trajectory prediction active.")
```

### Example 2: Live Webcam Detection
```python
# Run the webcam demo
python trajectory_example.py webcam
```

### Example 3: Calibrated System
```python
detector = LBWDetector(use_trajectory_prediction=True)

# Calibrate using cricket stump as reference
detector.calibrate_scale(stump_pixels=23, stump_meters=0.229)
detector.set_ground_level(400)

# Now predictions will be in real-world coordinates
```

## Visualization

The system provides enhanced visualization:

- **Green boxes**: Ball detections
- **Red boxes**: Stump detections  
- **Cyan line/points**: Predicted trajectory path
- **Status text**: Impact detection and prediction status

## Performance Notes

- Trajectory prediction adds ~5-10ms per frame when active
- Impact detection uses sliding window of recent frames
- Prediction continues until ball hits ground or stops bouncing
- System automatically resets tracking between deliveries

## Troubleshooting

**Poor trajectory accuracy:**
- Ensure proper scale calibration using known reference objects
- Set accurate ground level
- Check that frame rate parameter matches actual video FPS

**No impact detection:**
- Lower `min_impact_velocity_change` threshold in TrajectoryPredictor
- Increase `impact_detection_frames` window size

**Trajectory doesn't show:**
- Verify `--show-trajectory` is enabled
- Check that impact was detected (printed in console)
- Ensure ball is successfully tracked before impact

## Future Enhancements

- Spin detection for Magnus effect modeling
- Multi-ball tracking
- Advanced bounce physics (surface friction, irregular bounces)
- Real-time parameter tuning UI
- Integration with LBW decision system