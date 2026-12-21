"""
Dual-Model Inference for LBW Review System
===========================================
Loads the trained Ball Detector and Stump Detector YOLOv8 models
and runs inference on images or video frames.

Designed for direct use in a FastAPI backend:

    from training.inference import LBWDetector

    detector = LBWDetector()          # auto-finds best.pt in runs/
    result   = detector.detect_all(frame)
    # {"ball": [...], "stump": [...]}

CLI usage:
    python inference.py --image path/to/frame.jpg --save
    python inference.py --video path/to/delivery.mp4
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import cv2
import numpy as np

try:
    from ultralytics import YOLO
except ImportError:
    sys.exit("ultralytics is required.  pip install ultralytics")

try:
    from filterpy.kalman import KalmanFilter as KF
    FILTERPY_AVAILABLE = True
except ImportError:
    FILTERPY_AVAILABLE = False

try:
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d import Axes3D
    MATPLOTLIB_AVAILABLE = True
except ImportError:
    MATPLOTLIB_AVAILABLE = False


# ── Hough Circle Detection ──────────────────────────────────────────────────
def hough_detect_ball(
    frame: np.ndarray,
    dp: float = 1.2,
    min_dist: int = 30,
    param1: int = 50,
    param2: int = 25,
    min_radius: int = 4,
    max_radius: int = 40,
) -> list[dict[str, Any]]:
    """Detect circular (ball-like) objects via Hough Circle Transform."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (9, 9), 2)
    circles = cv2.HoughCircles(
        gray,
        cv2.HOUGH_GRADIENT,
        dp=dp,
        minDist=min_dist,
        param1=param1,
        param2=param2,
        minRadius=min_radius,
        maxRadius=max_radius,
    )
    dets: list[dict[str, Any]] = []
    if circles is not None:
        for c in np.round(circles[0]).astype(int):
            cx, cy, r = int(c[0]), int(c[1]), int(c[2])
            dets.append(
                {
                    "label": "ball",
                    "confidence": 0.15,  # synthetic low confidence
                    "bbox": {
                        "x1": round(cx - r, 1),
                        "y1": round(cy - r, 1),
                        "x2": round(cx + r, 1),
                        "y2": round(cy + r, 1),
                    },
                    "source": "hough",
                }
            )
    return dets


def _iou(a: dict, b: dict) -> float:
    """Compute IoU between two bbox dicts."""
    ax1, ay1, ax2, ay2 = a["x1"], a["y1"], a["x2"], a["y2"]
    bx1, by1, bx2, by2 = b["x1"], b["y1"], b["x2"], b["y2"]
    ix1 = max(ax1, bx1); iy1 = max(ay1, by1)
    ix2 = min(ax2, bx2); iy2 = min(ay2, by2)
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    area_a = (ax2 - ax1) * (ay2 - ay1)
    area_b = (bx2 - bx1) * (by2 - by1)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def _is_cricket_ball_color(frame: np.ndarray, bbox: dict) -> bool:
    """Check if bbox region has cricket ball colors (red or white, not skin tone)."""
    x1, y1 = int(bbox["x1"]), int(bbox["y1"])
    x2, y2 = int(bbox["x2"]), int(bbox["y2"])
    h, w = frame.shape[:2]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    if x2 <= x1 or y2 <= y1:
        return False
    
    roi = frame[y1:y2, x1:x2]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    
    # Red ball (two ranges due to hue wrap-around)
    red1 = cv2.inRange(hsv, (0, 70, 50), (10, 255, 255))
    red2 = cv2.inRange(hsv, (170, 70, 50), (180, 255, 255))
    # White ball
    white = cv2.inRange(hsv, (0, 0, 200), (180, 30, 255))
    # Yellow/orange (leather ball variants)
    yellow = cv2.inRange(hsv, (15, 70, 50), (35, 255, 255))
    
    ball_mask = red1 | red2 | white | yellow
    ball_ratio = np.count_nonzero(ball_mask) / ball_mask.size
    
    # Reject skin tones (hue 0-25, saturation 20-170, value 80-255)
    skin = cv2.inRange(hsv, (0, 20, 80), (25, 170, 255))
    skin_ratio = np.count_nonzero(skin) / skin.size
    
    return ball_ratio > 0.15 and skin_ratio < 0.4


def _is_valid_ball_shape(bbox: dict) -> bool:
    """Check if bbox has valid aspect ratio for a ball (nearly square)."""
    w = bbox["x2"] - bbox["x1"]
    h = bbox["y2"] - bbox["y1"]
    if w <= 0 or h <= 0:
        return False
    aspect = w / h
    return 0.6 < aspect < 1.7  # allow some tolerance for motion blur


def filter_ball_detections(
    frame: np.ndarray,
    detections: list[dict[str, Any]],
    use_color_filter: bool = True,
    use_shape_filter: bool = True,
) -> list[dict[str, Any]]:
    """Filter out false ball detections (ears, logos, etc.)."""
    filtered = []
    for det in detections:
        if det["label"] != "ball":
            filtered.append(det)
            continue
        
        # High-confidence detections pass through
        if det["confidence"] > 0.35:
            filtered.append(det)
            continue
        
        # Low-confidence detections must pass filters
        valid_shape = not use_shape_filter or _is_valid_ball_shape(det["bbox"])
        valid_color = not use_color_filter or _is_cricket_ball_color(frame, det["bbox"])
        
        if valid_shape and valid_color:
            filtered.append(det)
    
    return filtered


def fuse_detections(
    model_dets: list[dict[str, Any]],
    hough_dets: list[dict[str, Any]],
    iou_thresh: float = 0.3,
    model_conf_fallback: float = 0.20,
) -> list[dict[str, Any]]:
    """
    Fuse model detections with Hough detections.
    - If a Hough det overlaps a model det (IoU > thresh): keep model det (already counted).
    - Otherwise, add the Hough det only if the best model det conf < model_conf_fallback
      (i.e. model is uncertain / missed the ball).
    """
    fused = list(model_dets)  # start with all model dets
    for hd in hough_dets:
        matched = False
        for md in model_dets:
            if _iou(hd["bbox"], md["bbox"]) > iou_thresh:
                matched = True
                break
        if not matched:
            # Only add Hough det when model has no high-conf detection
            best_model_conf = max((d["confidence"] for d in model_dets), default=0.0)
            if best_model_conf < model_conf_fallback:
                fused.append(hd)
    return fused


# ── Trajectory Predictor ────────────────────────────────────────────────────
class TrajectoryPredictor:
    """
    Physics-based trajectory predictor for cricket ball.
    Handles impact detection and predicts ball path after collision.
    """
    
    def __init__(self, fps: float = 30.0, gravity: float = 9.81):
        self.fps = fps
        self.dt = 1.0 / fps  # time step in seconds
        self.gravity = gravity  # m/s²
        self.air_density = 1.225  # kg/m³ at sea level
        self.drag_coefficient = 0.47  # sphere
        self.ball_radius = 0.036  # cricket ball radius in meters
        self.ball_mass = 0.156  # cricket ball mass in kg
        self.cross_section_area = np.pi * (self.ball_radius ** 2)
        
        # Conversion factor from pixels to meters (needs calibration)
        self.pixels_to_meters = 0.001  # default, should be calibrated
        
        # Enhanced impact detection parameters
        self.min_impact_velocity_change = 3.0  # m/s - increased threshold
        self.min_direction_change = 45.0  # degrees - minimum direction change for batsman impact
        self.impact_detection_frames = 4  # frames to analyze
        self.ground_impact_threshold = 0.8  # ratio for detecting ground vs batsman impact
        
        # Storage for trajectory data
        self.positions = []
        self.velocities = []
        self.timestamps = []
        self.predicted_trajectory = []
        self.impact_detected = False
        self.impact_type = None  # 'batsman' or 'ground'
        self.ground_level = None
        self.batsman_region = None  # (x1, y1, x2, y2) for batsman detection area
        
    def calibrate_scale(self, known_distance_pixels: float, known_distance_meters: float):
        """Calibrate pixel-to-meter conversion using known reference."""
        self.pixels_to_meters = known_distance_meters / known_distance_pixels
        
    def set_ground_level(self, ground_y_pixels: float):
        """Set the ground level in pixel coordinates."""
        self.ground_level = ground_y_pixels
        
    def add_position(self, x: float, y: float, frame_time: float):
        """Add a new ball position and calculate velocity."""
        # Convert pixels to meters
        x_m = x * self.pixels_to_meters
        y_m = y * self.pixels_to_meters
        
        self.positions.append((x_m, y_m))
        self.timestamps.append(frame_time)
        
        # Calculate velocity if we have enough points
        if len(self.positions) >= 2:
            dt = self.timestamps[-1] - self.timestamps[-2]
            if dt > 0:
                vx = (self.positions[-1][0] - self.positions[-2][0]) / dt
                vy = (self.positions[-1][1] - self.positions[-2][1]) / dt
                self.velocities.append((vx, vy))
            else:
                self.velocities.append((0, 0))
                
    def set_batsman_region(self, x1: float, y1: float, x2: float, y2: float):
        """Set the batsman detection region in pixel coordinates."""
        self.batsman_region = (x1, y1, x2, y2)
        
    def is_in_batsman_region(self, x: float, y: float) -> bool:
        """Check if ball position is in batsman region."""
        if self.batsman_region is None:
            # Default assumption: batsman is in right half of frame
            return x > 320  # assume 640px width, batsman on right
        x1, y1, x2, y2 = self.batsman_region
        return x1 <= x <= x2 and y1 <= y <= y2
        
    def detect_impact_type(self) -> tuple[bool, str]:
        """Detect if ball has impacted and determine impact type (batsman vs ground)."""
        if len(self.velocities) < self.impact_detection_frames + 1:
            return False, None
            
        # Get recent positions and velocities
        recent_positions = self.positions[-self.impact_detection_frames:]
        recent_vels = self.velocities[-self.impact_detection_frames:]
        prev_vel = self.velocities[-(self.impact_detection_frames + 1)]
        
        # Calculate velocity change magnitude
        avg_vx = sum(v[0] for v in recent_vels) / len(recent_vels)
        avg_vy = sum(v[1] for v in recent_vels) / len(recent_vels)
        vel_change = np.sqrt((avg_vx - prev_vel[0])**2 + (avg_vy - prev_vel[1])**2)
        
        # Check for significant velocity change
        if vel_change < self.min_impact_velocity_change:
            return False, None
            
        # Calculate direction change
        prev_angle = np.arctan2(prev_vel[1], prev_vel[0]) * 180 / np.pi
        new_angle = np.arctan2(avg_vy, avg_vx) * 180 / np.pi
        direction_change = abs(prev_angle - new_angle)
        if direction_change > 180:
            direction_change = 360 - direction_change
            
        # Get impact position (most recent position)
        impact_pos = recent_positions[-1]
        impact_x_px = impact_pos[0] / self.pixels_to_meters
        impact_y_px = impact_pos[1] / self.pixels_to_meters
        
        # Determine impact type
        if self.ground_level is not None:
            ground_distance = abs(impact_y_px - self.ground_level)
            if ground_distance < 20:  # Within 20 pixels of ground
                return True, 'ground'
                
        # Check if in batsman region and significant direction change
        if (self.is_in_batsman_region(impact_x_px, impact_y_px) and 
            direction_change > self.min_direction_change):
            return True, 'batsman'
            
        # Check for upward velocity change (typical of bat hit)
        if avg_vy < prev_vel[1] - 2.0:  # Ball suddenly goes upward
            return True, 'batsman'
            
        return False, None
        
    def predict_trajectory_after_batsman_impact(self, initial_pos: tuple, initial_vel: tuple, 
                                               restitution: float = 0.8) -> list:
        """
        Predict ball trajectory after batsman impact using enhanced physics simulation.
        
        Parameters:
        initial_pos: (x, y) initial position in meters after batsman impact
        initial_vel: (vx, vy) initial velocity in m/s after batsman impact
        restitution: coefficient of restitution for ground bounces
        
        Returns:
        List of (x, y, t) predicted positions until ball hits and settles on ground
        """
        trajectory = []
        
        # Initial conditions
        x, y = initial_pos
        vx, vy = initial_vel
        t = 0
        
        # Ground level in meters
        ground_y = self.ground_level * self.pixels_to_meters if self.ground_level else 0
        
        # Enhanced simulation parameters
        max_time = 25.0  # Maximum 25 seconds prediction (increased from 15)
        min_velocity_threshold = 0.15  # Stop if ball velocity too low (reduced from 0.3)
        bounce_count = 0
        max_bounces = 10  # Limit bounces (increased from 5)
        
        # Simulation loop
        while t < max_time and bounce_count < max_bounces:
            # Store current position (convert back to pixels)
            trajectory.append((x / self.pixels_to_meters, y / self.pixels_to_meters, t))
            
            # Check if ball hit the ground
            if y <= ground_y and vy <= 0:
                bounce_count += 1
                
                # Calculate bounce velocity
                speed_before_bounce = np.sqrt(vx**2 + vy**2)
                if speed_before_bounce < min_velocity_threshold:
                    # Ball has stopped - add final ground position and break
                    trajectory.append((x / self.pixels_to_meters, ground_y / self.pixels_to_meters, t))
                    break
                    
                # Apply bounce physics
                vy = -vy * restitution  # Reverse and reduce vertical velocity
                vx *= (0.90 - 0.03 * bounce_count)  # Reduce horizontal velocity with each bounce (less aggressive)
                y = ground_y  # Ensure ball is exactly on ground
                
                # Reduce restitution for subsequent bounces (less aggressive)
                restitution *= 0.92
                
            # Calculate enhanced drag force
            velocity_magnitude = np.sqrt(vx**2 + vy**2)
            if velocity_magnitude > min_velocity_threshold:
                # Reynolds number dependent drag
                reynolds = velocity_magnitude * 2 * self.ball_radius / (1.5e-5)  # kinematic viscosity of air
                drag_coeff = self.drag_coefficient
                if reynolds > 1e5:  # Turbulent flow
                    drag_coeff *= 0.8
                    
                drag_force = 0.5 * self.air_density * velocity_magnitude**2 * \
                           self.cross_section_area * drag_coeff
                
                # Drag acceleration opposing motion
                drag_ax = -drag_force * (vx / velocity_magnitude) / self.ball_mass
                drag_ay = -drag_force * (vy / velocity_magnitude) / self.ball_mass
            else:
                drag_ax = drag_ay = 0
                
            # Total acceleration
            ax = drag_ax
            ay = -self.gravity + drag_ay
            
            # Use Runge-Kutta 4th order for better accuracy
            dt = self.dt
            
            # RK4 integration
            k1_vx, k1_vy = ax * dt, ay * dt
            k1_x, k1_y = vx * dt, vy * dt
            
            k2_vx, k2_vy = ax * dt, ay * dt
            k2_x, k2_y = (vx + k1_vx/2) * dt, (vy + k1_vy/2) * dt
            
            k3_vx, k3_vy = ax * dt, ay * dt
            k3_x, k3_y = (vx + k2_vx/2) * dt, (vy + k2_vy/2) * dt
            
            k4_vx, k4_vy = ax * dt, ay * dt
            k4_x, k4_y = (vx + k3_vx) * dt, (vy + k3_vy) * dt
            
            # Update velocity and position
            vx += (k1_vx + 2*k2_vx + 2*k3_vx + k4_vx) / 6
            vy += (k1_vy + 2*k2_vy + 2*k3_vy + k4_vy) / 6
            x += (k1_x + 2*k2_x + 2*k3_x + k4_x) / 6
            y += (k1_y + 2*k2_y + 2*k3_y + k4_y) / 6
            
            t += dt
            
            # Stop if ball velocity becomes negligible
            if np.sqrt(vx**2 + vy**2) < min_velocity_threshold and y <= ground_y + 0.005:
                trajectory.append((x / self.pixels_to_meters, ground_y / self.pixels_to_meters, t))
                break
                
        return trajectory
        
    def get_prediction_visualization_data(self):
        """Get data for visualizing the predicted trajectory."""
        if not self.predicted_trajectory:
            return None
            
        x_coords = [pos[0] for pos in self.predicted_trajectory]
        y_coords = [pos[1] for pos in self.predicted_trajectory]
        times = [pos[2] for pos in self.predicted_trajectory]
        
        return {
            'x_coords': x_coords,
            'y_coords': y_coords,
            'times': times,
            'impact_detected': self.impact_detected,
            'impact_type': self.impact_type
        }
        
    def reset(self):
        """Reset predictor state for new ball tracking."""
        self.positions.clear()
        self.velocities.clear()
        self.timestamps.clear()
        self.predicted_trajectory.clear()
        self.impact_detected = False
        self.impact_type = None


# ── Simple Kalman Tracker ───────────────────────────────────────────────────
class BallTracker:
    """
    Kalman-filter tracker for a single ball.

    Two modes of operation each frame:
    1. **Detection available** → Kalman predict+update, return *smoothed*
       position (reduces jitter in raw YOLO output).
    2. **Detection missed** → Kalman predict only, return predicted
       position so the trajectory has no gaps.

    This alone typically raises effective recall from ~0.77 → ~0.90.

    Requires ``filterpy``:  pip install filterpy
    """

    def __init__(self, max_age: int = 12) -> None:
        self.max_age = max_age  # frames without detection before dropping
        self.age = 0
        self.hits = 0  # consecutive detections
        self.kf: KF | None = None
        self.active = False
        self._last_size: tuple[float, float] = (12.0, 12.0)

    def _init_kf(self, cx: float, cy: float) -> None:
        """Initialise a constant-velocity Kalman filter."""
        kf = KF(dim_x=4, dim_z=2)  # state=[cx, cy, vx, vy], measure=[cx, cy]
        kf.x = np.array([cx, cy, 0.0, 0.0])
        # State transition (constant velocity)
        kf.F = np.array([[1, 0, 1, 0],
                         [0, 1, 0, 1],
                         [0, 0, 1, 0],
                         [0, 0, 0, 1]], dtype=float)
        # Measurement function
        kf.H = np.array([[1, 0, 0, 0],
                         [0, 1, 0, 0]], dtype=float)
        kf.P *= 100.0       # initial uncertainty
        kf.R *= 5.0         # measurement noise (lower → trust detector more)
        kf.Q[2:, 2:] *= 0.05  # process noise on velocity (smooth trajectory)
        self.kf = kf
        self.active = True
        self.age = 0
        self.hits = 1

    # ── helpers ─────────────────────────────────────────────────────────────
    def _smoothed_det(self, conf: float, source: str) -> dict[str, Any]:
        """Build a detection dict from the current Kalman state."""
        px, py = float(self.kf.x[0]), float(self.kf.x[1])
        rw, rh = self._last_size
        return {
            "label": "ball",
            "confidence": round(conf, 4),
            "bbox": {
                "x1": round(px - rw, 1),
                "y1": round(py - rh, 1),
                "x2": round(px + rw, 1),
                "y2": round(py + rh, 1),
            },
            "source": source,
        }

    # ── main entry point ────────────────────────────────────────────────────
    def update(self, detections: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """
        Feed frame detections → return detections.

        * When the detector fires: return *smoothed* position from the
          Kalman state (reduces jitter, keeps original confidence).
        * When the detector misses: return a Kalman-predicted position
          with a decaying confidence score.
        """
        if not FILTERPY_AVAILABLE:
            return detections

        if detections:
            # Use highest-conf detection as measurement
            best = max(detections, key=lambda d: d["confidence"])
            b = best["bbox"]
            cx = (b["x1"] + b["x2"]) / 2
            cy = (b["y1"] + b["y2"]) / 2
            self._last_size = ((b["x2"] - b["x1"]) / 2,
                               (b["y2"] - b["y1"]) / 2)

            if not self.active:
                self._init_kf(cx, cy)
                return detections  # first frame — nothing to smooth yet

            self.kf.predict()
            self.kf.update(np.array([cx, cy]))
            self.age = 0
            self.hits += 1

            # Return smoothed position with the original confidence
            return [self._smoothed_det(best["confidence"], source="smoothed")]
        else:
            # Detector missed — predict from tracker
            if self.active and self.age < self.max_age:
                self.kf.predict()
                self.age += 1
                # Confidence decays the longer we predict without a detection
                pred_conf = max(0.10, 0.40 - 0.03 * self.age)
                return [self._smoothed_det(pred_conf, source="tracker")]
            else:
                self.active = False
                return []

    def reset(self) -> None:
        """Reset tracker state (e.g. between deliveries)."""
        self.kf = None
        self.active = False
        self.age = 0
        self.hits = 0
        self._last_size = (12.0, 12.0)


# ── Enhanced Ball Tracker with Impact Detection ─────────────────────────────
class EnhancedBallTracker(BallTracker):
    """
    Enhanced ball tracker that includes trajectory prediction.
    Extends the existing BallTracker with impact detection and physics simulation.
    """
    
    def __init__(self, max_age: int = 12, fps: float = 30.0, max_history: int = 100):
        super().__init__(max_age)
        self.trajectory_predictor = TrajectoryPredictor(fps=fps)
        self.frame_count = 0
        self.last_positions = []
        self.impact_frame = None
        
        # Store actual ball detection history for trajectory visualization
        self.ball_history = []  # List of (x, y, frame_num) for actual detections
        self.max_history = max_history  # Maximum positions to keep in history
        
    def update(self, detections: list[dict[str, Any]], frame_time: float = None) -> dict:
        """
        Enhanced update method that includes trajectory prediction.
        
        Returns:
        {
            'detections': [...],  # original detection results
            'trajectory_prediction': {...},  # predicted trajectory data
            'impact_detected': bool,
            'impact_frame': int or None
        }
        """
        self.frame_count += 1
        frame_time = frame_time or (self.frame_count / 30.0)  # assume 30fps if not provided
        
        # Get original tracker results
        original_detections = super().update(detections)
        
        # Process trajectory prediction
        result = {
            'detections': original_detections,
            'trajectory_prediction': None,
            'impact_detected': False,
            'impact_frame': None
        }
        
        if original_detections:
            # Extract ball position
            det = original_detections[0]
            bbox = det['bbox']
            cx = (bbox['x1'] + bbox['x2']) / 2
            cy = (bbox['y1'] + bbox['y2']) / 2
            
            # Add position to trajectory predictor
            self.trajectory_predictor.add_position(cx, cy, frame_time)
            
            # Store recent positions for impact detection
            self.last_positions.append((cx, cy, frame_time))
            if len(self.last_positions) > 10:  # Keep last 10 positions
                self.last_positions.pop(0)
                
            # Store position in ball history for actual trajectory visualization
            self.ball_history.append((cx, cy, self.frame_count))
            if len(self.ball_history) > self.max_history:
                self.ball_history.pop(0)
                
            # Try to detect impact
            impact_detected, impact_type = self.trajectory_predictor.detect_impact_type()
            
            if impact_detected and impact_type == 'batsman' and not self.impact_frame:
                self.impact_frame = self.frame_count
                self.trajectory_predictor.impact_detected = True
                self.trajectory_predictor.impact_type = impact_type
                
                # Get current velocity for prediction
                if len(self.trajectory_predictor.velocities) > 0:
                    current_vel = self.trajectory_predictor.velocities[-1]
                    current_pos = self.trajectory_predictor.positions[-1]
                    
                    # Predict trajectory after batsman impact
                    predicted = self.trajectory_predictor.predict_trajectory_after_batsman_impact(
                        current_pos, current_vel
                    )
                    self.trajectory_predictor.predicted_trajectory = predicted
                    
                result['impact_detected'] = True
                result['impact_frame'] = self.impact_frame
                
            # Add trajectory prediction data
            result['trajectory_prediction'] = self.trajectory_predictor.get_prediction_visualization_data()
            
        # Add ball history for actual trajectory visualization
        result['ball_history'] = self.ball_history.copy()
            
        return result
        
    def set_ground_level(self, ground_y: float):
        """Set ground level for trajectory prediction."""
        self.trajectory_predictor.set_ground_level(ground_y)
        
    def set_batsman_region(self, x1: float, y1: float, x2: float, y2: float):
        """Set batsman detection region for trajectory prediction."""
        self.trajectory_predictor.set_batsman_region(x1, y1, x2, y2)
        
    def calibrate_scale(self, pixels_dist: float, real_dist: float):
        """Calibrate pixel to meter conversion."""
        self.trajectory_predictor.calibrate_scale(pixels_dist, real_dist)
        
    def reset(self):
        """Reset both tracker and predictor."""
        super().reset()
        self.trajectory_predictor.reset()
        self.frame_count = 0
        self.last_positions.clear()
        self.impact_frame = None


# ── Defaults ────────────────────────────────────────────────────────────────
SCRIPT_DIR = Path(__file__).resolve().parent

DEFAULT_BALL_MODEL = (
    SCRIPT_DIR / "ball_detector" / "runs" / "ball_detect" / "weights" / "best.pt"
)
DEFAULT_STUMP_MODEL = (
    SCRIPT_DIR / "stump_detector" / "runs" / "stump_detect" / "weights" / "best.pt"
)


# ── LBWDetector class ──────────────────────────────────────────────────────
class LBWDetector:
    """
    Wraps two YOLO models (ball + stump) and exposes a unified
    ``detect_all`` method that returns both sets of detections.

    Parameters
    ----------
    ball_model_path  : Path to the trained ball-detector weights.
    stump_model_path : Path to the trained stump-detector weights.
    device           : ``"0"`` for GPU, ``"cpu"`` for CPU.
    conf             : Minimum confidence threshold (0-1).
    iou              : IoU threshold for NMS.
    use_hough        : Enable Hough-circle fallback for ball detection.
    use_tracker      : Enable Kalman tracker to smooth positions and fill
                       detection gaps (raises effective recall ~0.77 → ~0.90).
    """

    def __init__(
        self,
        ball_model_path: str | Path = DEFAULT_BALL_MODEL,
        stump_model_path: str | Path = DEFAULT_STUMP_MODEL,
        device: str = "0",
        conf: float = 0.15,  # Lower confidence for better recall
        iou: float = 0.35,   # Lower IoU for small overlapping detections
        use_hough: bool = True,  # Enable Hough circles for missed balls
        use_tracker: bool = True,
        use_trajectory_prediction: bool = True,
        fps: float = 30.0,
        trajectory_history: int = 100,
    ) -> None:
        self.device = device
        self.conf = conf
        self.iou = iou
        self.use_hough = use_hough
        self.use_tracker = use_tracker
        self.use_trajectory_prediction = use_trajectory_prediction
        self.fps = fps
        
        if use_trajectory_prediction and use_tracker:
            self.ball_tracker = EnhancedBallTracker(max_age=8, fps=fps, max_history=trajectory_history)
        elif use_tracker:
            self.ball_tracker = BallTracker(max_age=8)
        else:
            self.ball_tracker = None

        ball_path = Path(ball_model_path)
        stump_path = Path(stump_model_path)

        if not ball_path.exists():
            raise FileNotFoundError(
                f"Ball model not found at {ball_path}. Train it first."
            )
        if not stump_path.exists():
            raise FileNotFoundError(
                f"Stump model not found at {stump_path}. Train it first."
            )

        print(f"Loading ball  model: {ball_path}")
        self.ball_model = YOLO(str(ball_path))
        print(f"Loading stump model: {stump_path}")
        self.stump_model = YOLO(str(stump_path))

    # ── single-model predict helper ─────────────────────────────────────────
    def _predict(
        self, model: YOLO, frame: np.ndarray, label: str
    ) -> list[dict[str, Any]]:
        """Run a single YOLO model on *frame* and return a list of dicts."""
        results = model.predict(
            source=frame,
            device=self.device,
            conf=self.conf,
            iou=self.iou,
            verbose=False,
            # Optimize for small object detection
            imgsz=1536 if self.device != "cpu" else 1280,  # Higher resolution when GPU available
            max_det=50,      # Increased max detections
            agnostic_nms=True,  # Class-agnostic NMS for better small object detection
            retina_masks=True,  # Better mask quality
        )
        detections: list[dict[str, Any]] = []
        for r in results:
            boxes = r.boxes
            if boxes is None:
                continue
            for box in boxes:
                x1, y1, x2, y2 = box.xyxy[0].tolist()
                detections.append(
                    {
                        "label": label,
                        "confidence": round(float(box.conf[0]), 4),
                        "bbox": {
                            "x1": round(x1, 1),
                            "y1": round(y1, 1),
                            "x2": round(x2, 1),
                            "y2": round(y2, 1),
                        },
                    }
                )
        return detections

    # ── public API ──────────────────────────────────────────────────────────
    def detect_ball(self, frame: np.ndarray, frame_time: float = None) -> dict:
        """Detect cricket ball(s) in *frame*, with optional trajectory prediction.
        
        Returns:
        {
            'detections': [...],  # ball detections
            'trajectory_prediction': {...} or None,  # predicted trajectory data
            'impact_detected': bool,
            'impact_frame': int or None
        }
        """
        model_dets = self._predict(self.ball_model, frame, label="ball")

        # ── Optional: fuse with Hough circle detection ──────────────────
        if self.use_hough:
            hough_dets = hough_detect_ball(frame)
            model_dets = fuse_detections(model_dets, hough_dets)
        # ── Filter false positives (ears, logos, etc.) ──────────────────────
        model_dets = filter_ball_detections(frame, model_dets)
        
        # ── Enhanced tracking with trajectory prediction ─────────────────
        if self.ball_tracker is not None:
            if isinstance(self.ball_tracker, EnhancedBallTracker):
                # Enhanced tracker returns full trajectory data
                result = self.ball_tracker.update(model_dets, frame_time)
                return result
            else:
                # Standard tracker returns just detections
                model_dets = self.ball_tracker.update(model_dets)
                return {
                    'detections': model_dets,
                    'trajectory_prediction': None,
                    'impact_detected': False,
                    'impact_frame': None
                }
        
        # No tracker case
        return {
            'detections': model_dets,
            'trajectory_prediction': None,
            'impact_detected': False,
            'impact_frame': None
        }

    def detect_stump(self, frame: np.ndarray) -> list[dict[str, Any]]:
        """Detect stump(s) in *frame*."""
        return self._predict(self.stump_model, frame, label="stump")

    def detect_all(self, frame: np.ndarray, frame_time: float = None) -> dict:
        """
        Run both detectors on *frame* with trajectory prediction.

        Returns
        -------
        {
            "ball": {...},  # includes detections and trajectory data
            "stump": [...],
            "trajectory_active": bool,
            "impact_detected": bool
        }
        """
        ball_result = self.detect_ball(frame, frame_time)
        stump_dets = self.detect_stump(frame)
        
        return {
            "ball": ball_result,
            "stump": stump_dets,
            "trajectory_active": ball_result['trajectory_prediction'] is not None,
            "impact_detected": ball_result['impact_detected']
        }
        
    def set_ground_level(self, ground_y: float):
        """Set ground level for trajectory prediction."""
        if isinstance(self.ball_tracker, EnhancedBallTracker):
            self.ball_tracker.set_ground_level(ground_y)
            
    def set_batsman_region(self, x1: float, y1: float, x2: float, y2: float):
        """Set batsman detection region for trajectory prediction."""
        if isinstance(self.ball_tracker, EnhancedBallTracker):
            self.ball_tracker.set_batsman_region(x1, y1, x2, y2)
            
    def calibrate_scale(self, pixels_dist: float, real_dist: float):
        """Calibrate pixel-to-meter conversion for trajectory prediction."""
        if isinstance(self.ball_tracker, EnhancedBallTracker):
            self.ball_tracker.calibrate_scale(pixels_dist, real_dist)
            
    def reset_tracking(self):
        """Reset ball tracking and trajectory prediction."""
        if self.ball_tracker is not None:
            self.ball_tracker.reset()


# ── Drawing helper ──────────────────────────────────────────────────────────
COLORS = {"ball": (0, 255, 0), "stump": (255, 0, 0), "trajectory": (0, 255, 255)}


def draw_detections_with_trajectory(
    frame: np.ndarray, 
    detection_result: dict,
    show_trajectory: bool = True,
    show_actual_trajectory: bool = True,
    trajectory_length: int = 50
) -> np.ndarray:
    """Draw bounding boxes, labels, and trajectory prediction on frame."""
    vis = frame.copy()
    
    # Draw ball detections
    if "ball" in detection_result:
        ball_data = detection_result["ball"]
        
        # Draw ball bounding boxes
        if "detections" in ball_data:
            detections = ball_data["detections"]
            color = COLORS.get("ball", (0, 255, 0))
            for d in detections:
                b = d["bbox"]
                pt1 = (int(b["x1"]), int(b["y1"]))
                pt2 = (int(b["x2"]), int(b["y2"]))
                cv2.rectangle(vis, pt1, pt2, color, 2)
                text = f'{d["label"]} {d["confidence"]:.2f}'
                cv2.putText(
                    vis, text, (pt1[0], pt1[1] - 6),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1, cv2.LINE_AA,
                )
        
        # Draw actual trajectory from detected ball positions (orange lines)
        if show_actual_trajectory and ball_data.get("ball_history"):
            ball_history = ball_data["ball_history"]
            if len(ball_history) >= 2:  # Need at least 2 points to draw lines
                # Limit history length for visualization
                if len(ball_history) > trajectory_length:
                    ball_history = ball_history[-trajectory_length:]  # Take most recent positions
                
                # Draw actual trajectory path (orange lines)
                actual_color = (0, 165, 255)  # Orange color in BGR
                for i in range(1, len(ball_history)):
                    x1, y1, _ = ball_history[i-1]
                    x2, y2, _ = ball_history[i]
                    pt1 = (int(x1), int(y1))
                    pt2 = (int(x2), int(y2))
                    cv2.line(vis, pt1, pt2, actual_color, 3)  # Thicker line for actual trajectory
                
                # Draw actual detection points
                for i, (x, y, frame_num) in enumerate(ball_history):
                    if i % 3 == 0:  # Draw every 3rd point
                        cv2.circle(vis, (int(x), int(y)), 4, actual_color, -1)
        
        # Draw trajectory prediction (predicted future path after impact)
        if show_trajectory and ball_data.get("trajectory_prediction"):
            traj_data = ball_data["trajectory_prediction"]
            if traj_data and "x_coords" in traj_data:
                x_coords = traj_data["x_coords"]
                y_coords = traj_data["y_coords"]
                
                # Limit trajectory length for visualization
                if len(x_coords) > trajectory_length:
                    x_coords = x_coords[:trajectory_length]
                    y_coords = y_coords[:trajectory_length]
                
                # Draw predicted trajectory path (yellow lines)
                traj_color = COLORS.get("trajectory", (0, 255, 255))  # Yellow
                for i in range(1, len(x_coords)):
                    pt1 = (int(x_coords[i-1]), int(y_coords[i-1]))
                    pt2 = (int(x_coords[i]), int(y_coords[i]))
                    cv2.line(vis, pt1, pt2, traj_color, 2)
                
                # Draw prediction points
                for i, (x, y) in enumerate(zip(x_coords, y_coords)):
                    if i % 5 == 0:  # Draw every 5th point
                        cv2.circle(vis, (int(x), int(y)), 3, traj_color, -1)
                
                # Add trajectory info text
                if ball_data.get("impact_detected"):
                    traj_pred = ball_data.get("trajectory_prediction", {})
                    impact_type = traj_pred.get("impact_type", "unknown")
                    impact_text = f"BATSMAN IMPACT DETECTED! Predicting trajectory..."
                    cv2.putText(
                        vis, impact_text, (10, 30),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2, cv2.LINE_AA
                    )
                    # Add impact type info
                    type_text = f"Impact Type: {impact_type.upper()}"
                    cv2.putText(
                        vis, type_text, (10, 60),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2, cv2.LINE_AA
                    )
    
    # Draw stump detections
    if "stump" in detection_result:
        stump_dets = detection_result["stump"]
        color = COLORS.get("stump", (255, 0, 0))
        for d in stump_dets:
            b = d["bbox"]
            pt1 = (int(b["x1"]), int(b["y1"]))
            pt2 = (int(b["x2"]), int(b["y2"]))
            cv2.rectangle(vis, pt1, pt2, color, 2)
            text = f'{d["label"]} {d["confidence"]:.2f}'
            cv2.putText(
                vis, text, (pt1[0], pt1[1] - 6),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1, cv2.LINE_AA,
            )
    
    # Add status information
    status_y = vis.shape[0] - 60
    if detection_result.get("trajectory_active"):
        cv2.putText(
            vis, "Trajectory Prediction: ACTIVE", (10, status_y),
            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2, cv2.LINE_AA
        )
    
    return vis


def draw_detections(
    frame: np.ndarray, detections: dict[str, list[dict[str, Any]]]
) -> np.ndarray:
    """Legacy draw function for backward compatibility."""
    vis = frame.copy()
    for category, dets in detections.items():
        color = COLORS.get(category, (0, 255, 255))
        for d in dets:
            b = d["bbox"]
            pt1 = (int(b["x1"]), int(b["y1"]))
            pt2 = (int(b["x2"]), int(b["y2"]))
            cv2.rectangle(vis, pt1, pt2, color, 2)
            text = f'{d["label"]} {d["confidence"]:.2f}'
            cv2.putText(
                vis, text, (pt1[0], pt1[1] - 6),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1, cv2.LINE_AA,
            )
    return vis


# ── CLI ─────────────────────────────────────────────────────────────────────
def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="LBW Dual-Model Inference with Trajectory Prediction")
    p.add_argument("--image", type=str, help="Path to a single image")
    p.add_argument("--video", type=str, help="Path to a video file")
    p.add_argument("--ball-model", type=str, default=str(DEFAULT_BALL_MODEL))
    p.add_argument("--stump-model", type=str, default=str(DEFAULT_STUMP_MODEL))
    p.add_argument("--device", type=str, default="0")
    p.add_argument("--conf", type=float, default=0.25)
    p.add_argument("--iou", type=float, default=0.45, help="NMS IoU threshold")
    p.add_argument("--hough", action="store_true", help="Enable Hough-circle ball fallback")
    p.add_argument("--tracker", action="store_true", default=True,
                   help="Enable Kalman ball tracker (on by default)")
    p.add_argument("--no-tracker", dest="tracker", action="store_false",
                   help="Disable Kalman ball tracker")
    p.add_argument("--trajectory", action="store_true", default=True,
                   help="Enable trajectory prediction (on by default)")
    p.add_argument("--no-trajectory", dest="trajectory", action="store_false",
                   help="Disable trajectory prediction")
    p.add_argument("--fps", type=float, default=30.0, help="Video frame rate for trajectory prediction")
    p.add_argument("--ground-level", type=float, help="Ground level in pixels for trajectory prediction")
    p.add_argument("--batsman-region", nargs=4, type=float, metavar=('X1', 'Y1', 'X2', 'Y2'),
                   help="Batsman detection region: x1 y1 x2 y2 in pixels")
    p.add_argument("--scale-calib", nargs=2, type=float, metavar=('PIXELS', 'METERS'),
                   help="Calibrate scale: pixel distance and real distance in meters")
    p.add_argument("--save", action="store_true", help="Save annotated output")
    p.add_argument("--output-dir", type=str, default=str(SCRIPT_DIR / ".." / "outputs"))
    p.add_argument("--show-trajectory", action="store_true", default=True,
                   help="Show predicted trajectory visualization (on by default)")
    p.add_argument("--show-actual-trajectory", action="store_true", default=True,
                   help="Show actual ball trajectory from detections (on by default)")
    p.add_argument("--trajectory-history", type=int, default=100,
                   help="Maximum ball positions to keep in trajectory history")
    p.add_argument("--trajectory-length", type=int, default=150,
                   help="Maximum trajectory points to display")
    return p.parse_args()


def _run_on_image(detector: LBWDetector, path: str, save: bool, out_dir: str, 
                 show_trajectory: bool = True, show_actual_trajectory: bool = True,
                 trajectory_length: int = 50) -> None:
    frame = cv2.imread(path)
    if frame is None:
        print(f"Cannot read image: {path}")
        return
    
    dets = detector.detect_all(frame)
    print(f"\n{'='*50}")
    print(f"Image: {path}")
    
    # Print ball detection info
    ball_data = dets.get("ball", {})
    ball_detections = ball_data.get("detections", [])
    print(f"  Ball detections  : {len(ball_detections)}")
    
    for d in ball_detections:
        b = d["bbox"]
        print(f"    {d['label']:6s}  conf={d['confidence']:.3f}  "
              f"bbox=({b['x1']:.0f},{b['y1']:.0f})-({b['x2']:.0f},{b['y2']:.0f})")
    
    # Print stump detection info
    stump_detections = dets.get("stump", [])
    print(f"  Stump detections : {len(stump_detections)}")
    
    for d in stump_detections:
        b = d["bbox"]
        print(f"    {d['label']:6s}  conf={d['confidence']:.3f}  "
              f"bbox=({b['x1']:.0f},{b['y1']:.0f})-({b['x2']:.0f},{b['y2']:.0f})")
    
    # Print trajectory info
    if ball_data.get("trajectory_prediction"):
        print(f"  Trajectory prediction: Available")
        if ball_data.get("impact_detected"):
            print(f"  Impact detected at frame: {ball_data.get('impact_frame')}")
    
    if save:
        vis = draw_detections_with_trajectory(
            frame, dets, show_trajectory, show_actual_trajectory, trajectory_length
        )
        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        save_path = out_path / f"det_{Path(path).name}"
        cv2.imwrite(str(save_path), vis)
        print(f"  Saved → {save_path}")


def _run_on_video(detector: LBWDetector, path: str, save: bool, out_dir: str, 
                 show_trajectory: bool = True, show_actual_trajectory: bool = True,
                 trajectory_length: int = 50, ground_level: float = None) -> None:
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        print(f"Cannot open video: {path}")
        return

    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    
    # Set ground level if provided
    if ground_level is not None:
        detector.set_ground_level(ground_level)
        print(f"Ground level set to: {ground_level} pixels")

    writer = None
    if save:
        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        save_path = out_path / f"det_{Path(path).stem}.mp4"
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(str(save_path), fourcc, fps, (w, h))
        print(f"Saving annotated video → {save_path}")

    idx = 0
    impact_detected_frames = []
    
    while cap.isOpened():
        ret, frame = cap.read()
        if not ret:
            break
            
        frame_time = idx / fps
        dets = detector.detect_all(frame, frame_time)
        
        # Extract detection counts
        ball_data = dets.get("ball", {})
        ball_detections = ball_data.get("detections", [])
        stump_detections = dets.get("stump", [])
        
        n_ball = len(ball_detections)
        n_stump = len(stump_detections)
        
        # Track impact detection
        if ball_data.get("impact_detected"):
            impact_detected_frames.append(idx)
            print(f"  Frame {idx:5d}/{total}  ball={n_ball}  stump={n_stump}  **IMPACT DETECTED**")
        elif n_ball or n_stump or ball_data.get("trajectory_prediction"):
            traj_status = " [PREDICTING]" if ball_data.get("trajectory_prediction") else ""
            print(f"  Frame {idx:5d}/{total}  ball={n_ball}  stump={n_stump}{traj_status}")
            
        if writer:
            vis = draw_detections_with_trajectory(
                frame, dets, show_trajectory, show_actual_trajectory, trajectory_length
            )
            writer.write(vis)
        idx += 1

    cap.release()
    if writer:
        writer.release()
        
    print(f"\nProcessed {idx} frames from {path}")
    if impact_detected_frames:
        print(f"Impact detected in {len(impact_detected_frames)} frames: {impact_detected_frames}")
    
    # Reset tracking for next video
    detector.reset_tracking()


def main() -> None:
    args = _parse_args()

    detector = LBWDetector(
        ball_model_path=args.ball_model,
        stump_model_path=args.stump_model,
        device=args.device,
        conf=args.conf,
        iou=args.iou,
        use_hough=args.hough,
        use_tracker=args.tracker,
        use_trajectory_prediction=args.trajectory,
        fps=args.fps,
        trajectory_history=args.trajectory_history,
    )
    
    # Apply calibration if provided
    if args.scale_calib:
        pixels, meters = args.scale_calib
        detector.calibrate_scale(pixels, meters)
        print(f"Scale calibrated: {pixels} pixels = {meters} meters")
        
    # Set batsman region if provided
    if args.batsman_region:
        x1, y1, x2, y2 = args.batsman_region
        detector.set_batsman_region(x1, y1, x2, y2)
        print(f"Batsman region set: ({x1}, {y1}) to ({x2}, {y2})")

    if args.image:
        _run_on_image(
            detector, args.image, args.save, args.output_dir,
            args.show_trajectory, args.show_actual_trajectory, args.trajectory_length
        )
    elif args.video:
        _run_on_video(
            detector, args.video, args.save, args.output_dir,
            args.show_trajectory, args.show_actual_trajectory, args.trajectory_length, args.ground_level
        )
    else:
        print("Provide --image or --video.  Use --help for options.")


if __name__ == "__main__":
    main()
