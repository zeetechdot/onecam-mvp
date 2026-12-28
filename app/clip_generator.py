import os
import subprocess
from PIL import Image, ImageDraw, ImageFont

CLIPS_DIR = os.path.join("app", "static", "clips")
os.makedirs(CLIPS_DIR, exist_ok=True)


def generate_5min_preview(
    input_video_path: str,
    output_filename: str,
    start_sec: int = 0,
    duration_sec: int = 300,
    segment: str = "start",
    start_time: str = "00:00:00",
):
    """
    Extracts up to a 5-minute (300s) preview clip from a source video using FFmpeg.
    Supports segment: 'start', 'middle', 'end', or 'custom'.
    """
    output_path = os.path.join(CLIPS_DIR, output_filename)

    if segment == "end":
        cmd = [
            "ffmpeg", "-y",
            "-sseof", f"-{duration_sec}",
            "-i", input_video_path,
            "-c", "copy",
            "-movflags", "+faststart",
            output_path,
        ]
    elif segment == "middle":
        total_sec = get_video_duration(input_video_path)
        mid_start = max(0, int((total_sec / 2) - (duration_sec / 2))) if total_sec > 0 else 0
        cmd = [
            "ffmpeg", "-y",
            "-ss", str(mid_start),
            "-i", input_video_path,
            "-t", str(duration_sec),
            "-c", "copy",
            "-movflags", "+faststart",
            output_path,
        ]
    elif segment == "custom":
        safe_start = (start_time or "").strip() or "00:00:00"
        cmd = [
            "ffmpeg", "-y",
            "-ss", safe_start,
            "-i", input_video_path,
            "-t", str(duration_sec),
            "-c", "copy",
            "-movflags", "+faststart",
            output_path,
        ]
    else:
        cmd = [
            "ffmpeg", "-y",
            "-ss", str(start_sec),
            "-i", input_video_path,
            "-t", str(duration_sec),
            "-c", "copy",
            "-movflags", "+faststart",
            output_path,
        ]


    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return output_path


def generate_name_tag_video(client_name: str, event_title: str, event_time_gmt: str, output_filename: str, duration_sec: int = 4) -> str:
    """
    Creates a branded client name-tag card image with Pillow and converts it
    into a short fade-in/fade-out MP4 intro video using FFmpeg.
    """
    width, height = 1280, 720
    img = Image.new("RGB", (width, height), color=(15, 18, 25))
    draw = ImageDraw.Draw(img)

    # Gold/amber accent bar
    draw.rectangle([100, 220, 118, 500], fill=(245, 158, 11))

    # Load a clean system font if available, otherwise fall back to default
    try:
        font_large = ImageFont.truetype("arialbd.ttf", 64)
        font_med = ImageFont.truetype("arial.ttf", 36)
        font_small = ImageFont.truetype("arial.ttf", 26)
    except OSError:
        font_large = ImageFont.load_default()
        font_med = ImageFont.load_default()
        font_small = ImageFont.load_default()

    draw.text((150, 240), "ONECAM GLOBAL STUDIO", fill=(245, 158, 11), font=font_small)
    draw.text((150, 295), client_name.upper(), fill=(255, 255, 255), font=font_large)
    draw.text((150, 390), event_title, fill=(203, 213, 225), font=font_med)
    draw.text((150, 455), f"Schedule: {event_time_gmt}", fill=(148, 163, 184), font=font_small)

    temp_img = os.path.join(CLIPS_DIR, f"_tmp_{output_filename}.png")
    output_path = os.path.join(CLIPS_DIR, output_filename)
    img.save(temp_img)

    fade_out_start = max(0, duration_sec - 1)
    cmd = [
        "ffmpeg", "-y",
        "-loop", "1",
        "-i", temp_img,
        "-t", str(duration_sec),
        "-vf", f"fade=t=in:st=0:d=0.6,fade=t=out:st={fade_out_start}:d=0.8",
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-r", "25",
        output_path
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    if os.path.exists(temp_img):
        os.remove(temp_img)

    return output_path
