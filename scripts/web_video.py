"""Transcode each patrol clip to a small web MP4 (H.264, 1280 px wide, no audio, faststart), trimmed exactly like
perception (start_s, duration_s), so video time t matches perception time t."""
import pathlib, subprocess, sys
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
out = ROOT / "data/video"; out.mkdir(parents=True, exist_ok=True)
for c in yaml.safe_load(open(ROOT / "data/clips.yaml")):
    if len(sys.argv) > 1 and c["id"] not in sys.argv[1:]:
        continue
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-ss", str(c.get("start_s", 0))]
    if "duration_s" in c:
        cmd += ["-t", str(c["duration_s"])]
    cmd += ["-i", c["path"], "-vf", "scale=1280:-2,fps=30", "-an", "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "27", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out / f"{c['id']}.mp4")]
    subprocess.run(cmd, check=True)
    print(c["id"], round((out / f"{c['id']}.mp4").stat().st_size / 1e6, 1), "MB")
