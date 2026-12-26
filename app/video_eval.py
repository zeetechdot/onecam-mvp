import cv2

def evaluate_video_sample(video_path: str, sample_frames: int = 30) -> dict:
    """Evaluates a short video clip and returns clarity metrics + weighted score (0-100)."""
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise ValueError(f"Could not open video file: {video_path}")

    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
    step = max(1, total_frames // sample_frames)

    sharpness_vals = []
    brightness_vals = []

    for idx in range(0, total_frames, step):
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ret, frame = cap.read()
        if not ret:
            continue
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        # Laplacian variance measures focus/sharpness (higher = sharper)
        sharpness_vals.append(cv2.Laplacian(gray, cv2.CV_64F).var())
        brightness_vals.append(gray.mean())

    cap.release()

    if not sharpness_vals:
        raise ValueError("No readable frames found in the uploaded video.")

    avg_sharpness = sum(sharpness_vals) / len(sharpness_vals)
    avg_brightness = sum(brightness_vals) / len(brightness_vals)

    # Normalize each metric to a 0-100 scale
    res_score = min(100.0, ((width * height) / (1920 * 1080)) * 100.0)
    sharp_score = min(100.0, (avg_sharpness / 300.0) * 100.0)
    fps_score = min(100.0, (fps / 30.0) * 100.0)
    # Ideal mid-brightness sits around 128 on a 0-255 grayscale range
    bright_score = max(0.0, 100.0 - abs(avg_brightness - 128.0) * 0.78)

    clarity_score = round(
        0.35 * res_score +
        0.35 * sharp_score +
        0.15 * fps_score +
        0.15 * bright_score,
        2
    )

    return {
        "resolution": f"{width}x{height}",
        "fps": round(fps, 1),
        "sharpness_score": round(sharp_score, 2),
        "brightness_score": round(bright_score, 2),
        "clarity_score": clarity_score
    }


def assign_roles_by_clarity(samples: list[dict], top_n: int = 3) -> list[dict]:
    """Ranks camera samples highest-to-lowest and assigns top_n as 'on_site'."""
    ranked = sorted(samples, key=lambda s: s["clarity_score"], reverse=True)
    for i, item in enumerate(ranked):
        item["assigned_role"] = "on_site" if i < top_n else "remote"
    return ranked
