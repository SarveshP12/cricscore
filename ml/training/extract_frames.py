"""
Frame Extraction from Cricket Delivery Videos
==============================================
Downloads cricket delivery videos from Kaggle via kagglehub and extracts
every Nth frame for annotation / augmentation.

Kaggle dataset: shujaanazhar/cricket-videos-of-legal-wide-lbw-and-no-balls

Extracted frames are saved to:
  backend/training/extracted_frames/<video_name>/frame_XXXXX.jpg
"""

import os
import sys
from pathlib import Path

try:
    import cv2
except ImportError:
    sys.exit("opencv-python is required.  pip install opencv-python")


BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "extracted_frames"


def download_videos() -> Path:
    """Download cricket delivery videos from Kaggle."""
    try:
        import kagglehub
        path = kagglehub.dataset_download(
            "shujaanazhar/cricket-videos-of-legal-wide-lbw-and-no-balls"
        )
        print(f"Videos downloaded to: {path}")
        return Path(path)
    except ImportError:
        sys.exit("kagglehub is required.  pip install kagglehub")
    except Exception as e:
        sys.exit(f"Failed to download videos: {e}")


def extract_frames(video_path: Path, output_dir: Path,
                   every_n: int = 5, max_frames: int = 500) -> int:
    """
    Extract every Nth frame from a video file.

    Parameters
    ----------
    video_path : Path to the video file.
    output_dir : Directory for extracted frames.
    every_n    : Save every Nth frame (default 5).
    max_frames : Maximum frames to extract per video.

    Returns
    -------
    Number of frames extracted.
    """
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        print(f"  WARNING: Cannot open {video_path.name}")
        return 0

    output_dir.mkdir(parents=True, exist_ok=True)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = cap.get(cv2.CAP_PROP_FPS)
    print(f"  {video_path.name}: {total_frames} frames @ {fps:.1f} fps")

    count = 0
    frame_idx = 0
    while cap.isOpened() and count < max_frames:
        ret, frame = cap.read()
        if not ret:
            break
        if frame_idx % every_n == 0:
            out_path = output_dir / f"frame_{frame_idx:05d}.jpg"
            cv2.imwrite(str(out_path), frame)
            count += 1
        frame_idx += 1

    cap.release()
    return count


def find_videos(root: Path) -> list[Path]:
    """Recursively find video files."""
    extensions = {".mp4", ".avi", ".mov", ".mkv", ".webm", ".wmv"}
    videos = []
    for f in root.rglob("*"):
        if f.suffix.lower() in extensions:
            videos.append(f)
    return sorted(videos)


def main():
    print("=" * 60)
    print("  Cricket Delivery Video – Frame Extraction")
    print("=" * 60)

    # ── Download videos ─────────────────────────────────────────────────────
    videos_root = download_videos()

    # ── Find all video files ────────────────────────────────────────────────
    videos = find_videos(videos_root)
    print(f"\nFound {len(videos)} video file(s)\n")

    if not videos:
        print("No video files found in the downloaded dataset.")
        return

    # ── Extract frames ──────────────────────────────────────────────────────
    every_n = 5          # save every 5th frame
    max_per_video = 500  # cap per video

    total_extracted = 0
    for video in videos:
        vid_name = video.stem
        out_dir = OUTPUT_DIR / vid_name
        n = extract_frames(video, out_dir, every_n=every_n,
                           max_frames=max_per_video)
        total_extracted += n
        print(f"    → Extracted {n} frames to {out_dir}\n")

    print("=" * 60)
    print(f"  Total frames extracted: {total_extracted}")
    print(f"  Output directory: {OUTPUT_DIR}")
    print("=" * 60)
    print("\nThese frames need manual annotation (e.g., via Roboflow or CVAT)")
    print("before they can be used for training.")


if __name__ == "__main__":
    main()
