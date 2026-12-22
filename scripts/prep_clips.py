"""Trim + compress clips to 720p H.264 for the app, and make a 6-frame contact sheet of each.
Usage: python scripts/prep_clips.py --src data/raw --dst data/clips [--max-seconds 90]
Needs ffmpeg and ffprobe on PATH."""
import argparse, json, pathlib, subprocess

def duration(p):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(p)],
                         capture_output=True, text=True, check=True).stdout
    return float(json.loads(out)["format"]["duration"])

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="data/raw"); ap.add_argument("--dst", default="data/clips")
    ap.add_argument("--max-seconds", type=float, default=90); ap.add_argument("--start", type=float, default=0)
    a = ap.parse_args()
    dst = pathlib.Path(a.dst); (dst / "thumbs").mkdir(parents=True, exist_ok=True)
    for p in sorted(pathlib.Path(a.src).rglob("*")):
        if p.suffix.lower() not in (".mp4", ".mov", ".avi", ".mkv"): continue
        out = dst / (p.stem + "_720p.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(a.start), "-i", str(p), "-t", str(a.max_seconds),
                        "-vf", "scale=-2:720", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-an", str(out)], check=True)
        d = duration(out)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(out), "-vf", f"fps=6/{d},scale=480:-2,tile=3x2",
                        "-frames:v", "1", str(dst / "thumbs" / (p.stem + ".jpg"))], check=True)
        print(f"{out.name}: {d:.1f} s, {out.stat().st_size / 1e6:.1f} MB")

if __name__ == "__main__":
    main()
