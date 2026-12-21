#!/usr/bin/env python3
"""
Example usage of the enhanced ball detection with trajectory prediction.
This script demonstrates how to use the LBWDetector with impact detection 
and physics-based trajectory prediction.
"""

import cv2
import numpy as np
from pathlib import Path
from inference import LBWDetector, draw_detections_with_trajectory

def main():
    """Example of using trajectory prediction with ball detection."""
    
    # Initialize the detector with trajectory prediction enabled
    detector = LBWDetector(
        device="0",  # Use "cpu" if no GPU available
        use_trajectory_prediction=True,
        fps=30.0,  # Video frame rate
        conf=0.25  # Detection confidence threshold
    )
    
    # Example: Process a video file
    video_path = "path/to/your/cricket_video.mp4"  # Replace with actual video path
    
    if not Path(video_path).exists():
        print(f"Video file not found: {video_path}")
        print("Please update the video_path variable with a valid video file.")
        return
    
    # Optional: Calibrate the scale (pixels to meters conversion)
    # If you know a reference distance in your video
    stump_width_pixels = 22.9  # Example: measured stump width in pixels
    stump_width_meters = 0.229  # Actual cricket stump width in meters
    detector.calibrate_scale(stump_width_pixels, stump_width_meters)
    print(f"Scale calibrated using stump width")
    
    # Optional: Set ground level for accurate trajectory prediction
    ground_level_y = 400  # Example: ground level in pixel coordinates (y-axis)
    detector.set_ground_level(ground_level_y)
    print(f"Ground level set to {ground_level_y} pixels")
    
    # Process video
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f"Cannot open video: {video_path}")
        return
    
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    
    print(f"Processing video: {video_path}")
    print(f"  Frames: {total_frames}, FPS: {fps}")
    print(f"  Press 'q' to quit, 'space' to pause")
    
    frame_idx = 0
    paused = False
    
    while cap.isOpened():
        if not paused:
            ret, frame = cap.read()
            if not ret:
                break
            frame_idx += 1
        
        # Calculate frame time for trajectory prediction
        frame_time = frame_idx / fps
        
        # Run detection with trajectory prediction
        result = detector.detect_all(frame, frame_time)
        
        # Extract results
        ball_data = result.get("ball", {})
        ball_detections = ball_data.get("detections", [])
        stump_detections = result.get("stump", [])
        
        # Print status for significant events
        if ball_data.get("impact_detected"):
            print(f"Frame {frame_idx:5d}: IMPACT DETECTED! Starting trajectory prediction...")
        elif ball_data.get("trajectory_prediction") and len(ball_detections) == 0:
            print(f"Frame {frame_idx:5d}: Ball lost, using predicted trajectory")
        
        # Draw detections and trajectory
        vis_frame = draw_detections_with_trajectory(
            frame, result, 
            show_trajectory=True, 
            trajectory_length=50
        )
        
        # Add frame info
        info_text = f"Frame: {frame_idx}/{total_frames} | Time: {frame_time:.2f}s"
        cv2.putText(vis_frame, info_text, (10, vis_frame.shape[0] - 10),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        
        # Display the frame
        cv2.imshow("Ball Detection with Trajectory Prediction", vis_frame)
        
        # Handle keyboard input
        key = cv2.waitKey(1 if not paused else 0) & 0xFF
        if key == ord('q'):
            break
        elif key == ord(' '):  # Space bar to pause/resume
            paused = not paused
            print("Paused" if paused else "Resumed")
        elif key == ord('r'):  # 'r' to reset tracking
            detector.reset_tracking()
            print("Tracking reset")
    
    cap.release()
    cv2.destroyAllWindows()
    print(f"Finished processing {frame_idx} frames")


def webcam_demo():
    """Demo using webcam feed instead of video file."""
    
    detector = LBWDetector(
        device="cpu",  # Use CPU for webcam demo
        use_trajectory_prediction=True,
        fps=30.0
    )
    
    # Set a default ground level (can be adjusted)
    detector.set_ground_level(400)
    
    cap = cv2.VideoCapture(0)  # Webcam
    if not cap.isOpened():
        print("Cannot open webcam")
        return
    
    print("Webcam demo started. Press 'q' to quit.")
    
    frame_count = 0
    
    while True:
        ret, frame = cap.read()
        if not ret:
            break
            
        frame_count += 1
        frame_time = frame_count / 30.0  # Assume 30 FPS
        
        result = detector.detect_all(frame, frame_time)
        vis_frame = draw_detections_with_trajectory(frame, result)
        
        cv2.imshow("Webcam Ball Detection", vis_frame)
        
        if cv2.waitKey(1) & 0xFF == ord('q'):
            break
    
    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    import sys
    
    if len(sys.argv) > 1 and sys.argv[1] == "webcam":
        webcam_demo()
    else:
        main()