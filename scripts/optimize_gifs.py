"""Tự động backup và nén các tệp GIF lớn trong custom_media/gifs/ (max width 480px)."""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path


def get_base_dir() -> Path:
    env_dir = (os.getenv("BASE_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return Path(__file__).resolve().parents[1]


def find_large_gifs(gif_dir: Path, min_kb: int = 500) -> list[Path]:
    if not gif_dir.exists():
        return []
    threshold = max(0, int(min_kb)) * 1024
    return sorted(
        p for p in gif_dir.rglob("*.gif")
        if p.is_file() and p.stat().st_size >= threshold
    )


def optimize_gif_dir(
    gif_dir: Path | None = None,
    max_width: int = 480,
    fps: int = 12,
    min_kb: int = 500,
    dry_run: bool = False,
) -> dict[str, int]:
    root = get_base_dir()
    target_dir = (gif_dir or (root / "custom_media" / "gifs")).resolve()
    targets = find_large_gifs(target_dir, min_kb=min_kb)
    stats = {"found": len(targets), "optimized": 0, "skipped": 0, "saved_bytes": 0}
    if not targets or dry_run:
        return stats

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("Không tìm thấy ffmpeg. Cài đặt bằng: apt install -y ffmpeg")

    backup_dir = root / "backups" / f"gifs_orig_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    backup_dir.mkdir(parents=True, exist_ok=True)

    for src in targets:
        orig_size = src.stat().st_size
        rel_gif = src.relative_to(target_dir)
        bak_path = backup_dir / rel_gif
        bak_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, bak_path)
        tmp = src.with_suffix(".tmp.gif")
        vf = (
            rf"fps={int(fps)},scale=min({int(max_width)}\,iw):-1:flags=lanczos,"
            "split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse"
        )
        cmd = [ffmpeg_bin, "-y", "-i", str(src), "-vf", vf, str(tmp)]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=60)
        except subprocess.TimeoutExpired:
            if tmp.exists():
                tmp.unlink()
            stats["skipped"] += 1
            continue
        if res.returncode == 0 and tmp.exists() and tmp.stat().st_size < orig_size:
            new_size = tmp.stat().st_size
            os.replace(tmp, src)
            stats["optimized"] += 1
            stats["saved_bytes"] += (orig_size - new_size)
        else:
            if tmp.exists():
                tmp.unlink()
            stats["skipped"] += 1

    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Nén GIF lớn trong custom_media/gifs/")
    parser.add_argument("--max-width", type=int, default=480)
    parser.add_argument("--fps", type=int, default=12)
    parser.add_argument("--min-kb", type=int, default=500)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    result = optimize_gif_dir(
        max_width=args.max_width,
        fps=args.fps,
        min_kb=args.min_kb,
        dry_run=args.dry_run,
    )
    print(f"Found: {result['found']} | Optimized: {result['optimized']} | Skipped: {result['skipped']} | Saved: {result['saved_bytes']/1024:.1f} KB")


if __name__ == "__main__":
    main()
