#!/usr/bin/env python3
"""Đồng bộ lại `data/custom_media/media_index.json` với kho ảnh cũ.

Script tái sử dụng trực tiếp các hàm của `services/media_extractor.py` để:
- Bổ sung `sha256` / `dhash` cho toàn bộ ảnh tĩnh đang có (bỏ qua ảnh động).
- Đồng bộ `urls` (từ `emotion_media.json` -> `emotions[*].gifs`) và
  `emojis` (từ `inline_emojis` / `reactions`, chuẩn hóa `custom:<id>`).
- (Tùy chọn) loại ảnh chụp màn hình chat / ảnh tĩnh quá lớn khỏi index.
- (Tùy chọn) bỏ qua ảnh bị cắt cụt (`OSError: image file is truncated`).
- (Tùy chọn) báo cáo nhóm trùng SHA-256 và cặp gần giống theo dHash.

Mặc định KHÔNG xóa/không di chuyển tệp khi chưa bật `--quarantine-dir`. Khi bật
`--quarantine-dir`, tệp bị loại được chuyển vào `<path>/screenshots/` hoặc
`<path>/truncated/` rồi tự động xóa ngay để không tích tụ media lỗi (dùng
`--keep-quarantine` nếu cần giữ lại tệp để debug).

Cách dùng:
    python3 scripts/rebuild_media_index.py --dry-run --filter-screenshots --skip-truncated --report-dups
    python3 scripts/rebuild_media_index.py --report-dups
    python3 scripts/rebuild_media_index.py --filter-screenshots --skip-truncated --quarantine-dir data/custom_media_quarantine
    python3 scripts/rebuild_media_index.py --filter-screenshots --skip-truncated --quarantine-dir data/custom_media_quarantine --keep-quarantine
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    # Cho phép chạy trực tiếp `python3 scripts/rebuild_media_index.py` từ thư mục gốc repo
    sys.path.insert(0, BASE_DIR)

from services.media_extractor import (  # noqa: E402
    _is_animated_image_bytes,
    compute_dhash,
    compute_sha256_short,
    dhash_distance,
    evaluate_media_for_collection,
    normalize_media_url,
)

DEFAULT_CUSTOM_MEDIA_DIR = os.path.join("data", "custom_media")
DEFAULT_EMOTION_MEDIA_FILE = os.path.join("data", "emotion_media.json")
DEFAULT_MAX_DISTANCE = 5

MEDIA_SUBFOLDERS = ("gifs", "stickers", "memes", "icons")
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".apng", ".bmp")

INDEX_KEYS = ("sha256", "dhash", "urls", "emojis")

# Lý do loại chuẩn từ `evaluate_media_for_collection`: ảnh chụp màn hình chat hoặc
# ảnh tĩnh quá lớn/không giống biểu cảm. `too_small` / `unreadable_static_image` /
# `empty_bytes` không nằm ở đây vì không phải dấu hiệu "ảnh chụp màn hình".
SCREENSHOT_REASONS = frozenset(
    {
        "tall_phone_screenshot",
        "desktop_screenshot_size",
        "oversized_static_image",
        "discord_dark_chat_ui",
        "amoled_dark_chat_ui",
        "light_chat_screenshot",
        "flat_ui_screenshot",
    }
)
SCREENSHOT_REASON_PREFIXES = ("screenshot_filename:",)

_CUSTOM_EMOJI_RE = re.compile(r"^<(a?):([A-Za-z0-9_]+):(\d+)>$")

_MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".apng": "image/png",
    ".bmp": "image/bmp",
}


def _dedup(items) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for it in items or []:
        val = str(it or "").strip()
        if val and val not in seen:
            seen.add(val)
            out.append(val)
    return out


def _load_json(path: str, default):
    if not path or not os.path.isfile(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as rf:
            data = json.load(rf)
    except (OSError, ValueError):
        return default
    return data if isinstance(data, type(default)) else default


def _load_old_index(path: str) -> dict:
    data = _load_json(path, {})
    out = {}
    for key in INDEX_KEYS:
        vals = data.get(key) if isinstance(data, dict) else None
        out[key] = _dedup(vals if isinstance(vals, list) else [])
    return out


def _write_json_atomic(path: str, data: dict) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as wf:
        json.dump(data, wf, ensure_ascii=False, indent=2)
        wf.write("\n")
    os.replace(tmp_path, path)


def _normalize_emoji_key(token: str) -> str:
    """`<:name:id>` / `<a:name:id>` -> `custom:<id>`, emoji Unicode giữ nguyên."""
    val = str(token or "").strip()
    if not val:
        return ""
    m = _CUSTOM_EMOJI_RE.match(val)
    return f"custom:{m.group(3)}" if m else val


def _collect_emotions_from_file(emotion_media_file: str) -> tuple[list[str], list[str]]:
    """Trả về (urls, emojis) suy ra từ `emotion_media.json`."""
    data = _load_json(emotion_media_file, {})
    emotions = data.get("emotions") if isinstance(data, dict) else None
    urls: list[str] = []
    emojis: list[str] = []
    if not isinstance(emotions, dict):
        return urls, emojis
    for entry in emotions.values():
        if not isinstance(entry, dict):
            continue
        for gif_url in entry.get("gifs") or []:
            norm_u = normalize_media_url(str(gif_url))
            if norm_u:
                urls.append(norm_u)
        for field in ("inline_emojis", "reactions"):
            for token in entry.get(field) or []:
                key = _normalize_emoji_key(token)
                if key:
                    emojis.append(key)
    return _dedup(urls), _dedup(emojis)


def _iter_media_files(custom_media_dir: str) -> list[str]:
    """Liệt kê tệp media (đường dẫn tuyệt đối) trong các thư mục con chuẩn + thư mục gốc."""
    found: list[str] = []
    scan_dirs = [os.path.join(custom_media_dir, sub) for sub in MEDIA_SUBFOLDERS]
    scan_dirs.append(custom_media_dir)
    for d in scan_dirs:
        if not os.path.isdir(d):
            continue
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for name in names:
            path = os.path.join(d, name)
            if not os.path.isfile(path):
                continue
            if os.path.splitext(name)[1].lower() not in IMAGE_EXTENSIONS:
                continue
            if path not in found:
                found.append(path)
    return found


def _is_screenshot_reason(reason: str) -> bool:
    return bool(reason) and (
        reason in SCREENSHOT_REASONS or reason.startswith(SCREENSHOT_REASON_PREFIXES)
    )


def _move_to_quarantine(
    path: str,
    quarantine_dir: str,
    bucket: str,
    dry_run: bool,
    delete_after_move: bool = True,
) -> str:
    """Di chuyển tệp bị loại vào `<quarantine_dir>/<bucket>/` (không ghi đè).

    Nếu `delete_after_move=True` (mặc định), tệp vừa chuyển sẽ được xóa ngay
    bằng `unlink(missing_ok=True)` để không giữ lại media lỗi trên ổ đĩa.
    """
    target_dir = os.path.join(quarantine_dir, bucket)
    base = os.path.basename(path)
    target = os.path.join(target_dir, base)
    stem, ext = os.path.splitext(base)
    idx = 1
    while os.path.lexists(target):
        target = os.path.join(target_dir, f"{stem}_{idx}{ext}")
        idx += 1
    if not dry_run:
        os.makedirs(target_dir, exist_ok=True)
        shutil.move(path, target)
        if delete_after_move:
            try:
                Path(target).unlink(missing_ok=True)
            except OSError as del_err:
                print(
                    f"[WARN] Không thể tự động xóa tệp quarantine {target}: {del_err}",
                    file=sys.stderr,
                )
    return target


def rebuild_media_index(
    custom_media_dir: str = DEFAULT_CUSTOM_MEDIA_DIR,
    emotion_media_file: str = DEFAULT_EMOTION_MEDIA_FILE,
    output: str | None = None,
    *,
    dry_run: bool = False,
    report_dups: bool = False,
    filter_screenshots: bool = False,
    skip_truncated: bool = False,
    quarantine_dir: str | None = None,
    auto_delete_quarantine: bool = True,
    max_distance: int = DEFAULT_MAX_DISTANCE,
) -> dict:
    """Dựng lại media_index.json từ kho ảnh cũ và trả về báo cáo chi tiết.

    Khi không truyền `quarantine_dir`, script không di chuyển hay xóa tệp ảnh gốc.
    Khi truyền `quarantine_dir`, tệp bị loại sẽ được chuyển vào quarantine rồi
    tự động xóa nếu `auto_delete_quarantine=True` (mặc định).
    """
    custom_media_dir = custom_media_dir or DEFAULT_CUSTOM_MEDIA_DIR
    emotion_media_file = emotion_media_file or DEFAULT_EMOTION_MEDIA_FILE
    out_path = output or os.path.join(custom_media_dir, "media_index.json")

    old_index = _load_old_index(out_path)
    emotion_urls, emotion_emojis = _collect_emotions_from_file(emotion_media_file)

    kept: list[dict] = []
    removed: list[dict] = []          # tệp bị loại khỏi index (screenshot / truncated)
    filtered: list[tuple[str, str]] = []
    truncated: list[tuple[str, str, bool]] = []  # (rel, lý do, có bị bỏ qua hay không)
    animated_skipped = 0
    quarantined: list[tuple[str, str, str]] = []
    quarantine_deleted: list[tuple[str, str, str]] = []
    quarantine_errors: list[tuple[str, str, str]] = []

    def _drop(path: str, rel: str, sha: str, dhash_val: str | None, bucket: str) -> None:
        removed.append({"rel": rel, "sha256": sha, "dhash": dhash_val})
        if quarantine_dir:
            try:
                target = _move_to_quarantine(
                    path,
                    quarantine_dir,
                    bucket,
                    dry_run,
                    delete_after_move=auto_delete_quarantine,
                )
            except OSError as move_err:
                quarantine_errors.append((rel, str(move_err), bucket))
                print(
                    f"[WARN] Không thể di chuyển tệp vào quarantine {rel}: {move_err}",
                    file=sys.stderr,
                )
                return
            quarantined.append((rel, target, bucket))
            if not dry_run and auto_delete_quarantine:
                if os.path.lexists(target):
                    quarantine_errors.append((rel, f"delete_failed: {target}", bucket))
                else:
                    quarantine_deleted.append((rel, target, bucket))

    for path in _iter_media_files(custom_media_dir):
        rel = os.path.relpath(path, custom_media_dir).replace(os.sep, "/")
        ext = os.path.splitext(path)[1].lower()
        try:
            with open(path, "rb") as rf:
                raw = rf.read()
        except OSError as read_err:
            truncated.append((rel, f"read_error: {read_err}", True))
            _drop(path, rel, "", None, "truncated")
            continue

        if not raw:
            truncated.append((rel, "empty_bytes", True))
            _drop(path, rel, "", None, "truncated")
            continue

        sha = compute_sha256_short(raw)
        mime = _MIME_BY_EXT.get(ext, "image/png")
        is_animated = _is_animated_image_bytes(raw, mime, rel)
        dhash_val = None
        if is_animated:
            # Ảnh động (gifs/, .gif, .apng, webp động) không tính dHash
            animated_skipped += 1
        else:
            dhash_val = compute_dhash(raw)
            if dhash_val is None:
                # Chỉ ảnh tĩnh mới có thể bị cắt cụt / không giải mã được
                truncated.append((rel, "OSError: image file is truncated / không tính được dHash", skip_truncated))
                if skip_truncated:
                    _drop(path, rel, sha, None, "truncated")
                    continue
            elif filter_screenshots:
                accepted, _cat, reason = evaluate_media_for_collection(raw, mime, os.path.basename(path))
                if not accepted and _is_screenshot_reason(reason):
                    filtered.append((rel, reason))
                    _drop(path, rel, sha, dhash_val, "screenshots")
                    continue

        kept.append({"rel": rel, "sha256": sha, "dhash": dhash_val, "animated": is_animated})

    # Gỡ khỏi index cũ hash của tệp bị loại, nhưng giữ lại nếu vẫn còn tệp hợp lệ trùng hash.
    kept_shas = {item["sha256"] for item in kept}
    kept_dhashes = {item["dhash"] for item in kept if item["dhash"]}
    drop_shas = {item["sha256"] for item in removed if item["sha256"]} - kept_shas
    drop_dhashes = {item["dhash"] for item in removed if item["dhash"]} - kept_dhashes

    new_sha = [h for h in old_index["sha256"] if h not in drop_shas]
    for item in kept:
        if item["sha256"] not in new_sha:
            new_sha.append(item["sha256"])
    new_dhash = [h for h in old_index["dhash"] if h not in drop_dhashes]
    for item in kept:
        h = item["dhash"]
        if h and h not in new_dhash:
            new_dhash.append(h)

    new_urls = _dedup([normalize_media_url(u) for u in old_index["urls"]] + emotion_urls)
    new_emojis = _dedup([_normalize_emoji_key(e) for e in old_index["emojis"]] + emotion_emojis)

    new_index = {
        "sha256": new_sha,
        "dhash": new_dhash,
        "urls": new_urls,
        "emojis": new_emojis,
    }

    written = False
    if not dry_run:
        _write_json_atomic(out_path, new_index)
        written = True

    report: dict = {
        "custom_media_dir": custom_media_dir,
        "emotion_media_file": emotion_media_file,
        "output": out_path,
        "dry_run": dry_run,
        "written": written,
        "index": new_index,
        "old_index": old_index,
        "kept": kept,
        "filtered": filtered,
        "truncated": truncated,
        "quarantined": quarantined,
        "auto_delete_quarantine": auto_delete_quarantine,
        "quarantine_deleted": quarantine_deleted,
        "quarantine_errors": quarantine_errors,
        "animated_skipped": animated_skipped,
        "max_distance": max_distance,
    }
    if report_dups:
        report["sha_groups"] = _find_sha_groups(kept)
        report["near_pairs"] = _find_near_pairs(kept, max_distance)
    return report


def _find_sha_groups(items: list[dict]) -> list[tuple[str, list[str]]]:
    groups: dict[str, list[str]] = {}
    for item in items:
        groups.setdefault(item["sha256"], []).append(item["rel"])
    return sorted(((h, sorted(paths)) for h, paths in groups.items() if len(paths) > 1))


def _find_near_pairs(items: list[dict], max_distance: int) -> list[tuple[str, str, int]]:
    hashed = [item for item in items if item.get("dhash")]
    pairs: list[tuple[str, str, int]] = []
    for i in range(len(hashed)):
        for j in range(i + 1, len(hashed)):
            dist = dhash_distance(hashed[i]["dhash"], hashed[j]["dhash"])
            if dist <= max_distance:
                pairs.append((hashed[i]["rel"], hashed[j]["rel"], dist))
    return sorted(pairs, key=lambda p: (p[2], p[0], p[1]))


def _print_report(report: dict) -> None:
    prefix = "[DRY-RUN] " if report["dry_run"] else ""
    kept = report["kept"]
    static_kept = [k for k in kept if not k["animated"]]
    truncated_skipped = [t for t in report["truncated"] if t[2]]
    print(f"{prefix}Thư mục: {report['custom_media_dir']}")
    print(f"{prefix}Emotion media: {report['emotion_media_file']}")
    print(f"{prefix}Index: {report['output']}")
    print(
        f"{prefix}Tệp quét được: {len(kept) + len(report['filtered']) + len(truncated_skipped)} | "
        f"giữ lại: {len(kept)} (ảnh tĩnh {len(static_kept)}, ảnh động {report['animated_skipped']}) | "
        f"lọc screenshot: {len(report['filtered'])} | truncated bỏ qua: {len(truncated_skipped)}"
    )
    print(
        f"{prefix}Index mới: sha256={len(report['index']['sha256'])} "
        f"dhash={len(report['index']['dhash'])} urls={len(report['index']['urls'])} "
        f"emojis={len(report['index']['emojis'])}"
    )
    print(
        f"{prefix}Index cũ: sha256={len(report['old_index']['sha256'])} "
        f"dhash={len(report['old_index']['dhash'])} urls={len(report['old_index']['urls'])} "
        f"emojis={len(report['old_index']['emojis'])}"
    )
    if report["filtered"]:
        print(f"{prefix}Đã loại {len(report['filtered'])} ảnh chụp màn hình / quá lớn:")
        for rel, reason in report["filtered"]:
            print(f"  - {rel} :: {reason}")
    if report["truncated"]:
        print(f"{prefix}Ảnh tĩnh lỗi cắt cụt / không giải mã được ({len(report['truncated'])}):")
        for rel, why, skipped in report["truncated"]:
            tag = "bỏ qua" if skipped else "vẫn giữ sha256, không có dHash"
            print(f"  - {rel} :: {why} [{tag}]")
    if report["quarantined"]:
        auto_del = report.get("auto_delete_quarantine", True)
        deleted_list = report.get("quarantine_deleted", [])
        if report["dry_run"]:
            suffix = " và tự động xóa" if auto_del else " (giữ lại bằng --keep-quarantine)"
            print(f"{prefix}sẽ di chuyển {len(report['quarantined'])} tệp vào quarantine{suffix}:")
        elif auto_del:
            print(
                f"{prefix}đã di chuyển {len(report['quarantined'])} tệp vào quarantine | "
                f"đã tự động xóa: {len(deleted_list)}:"
            )
        else:
            print(
                f"{prefix}đã di chuyển {len(report['quarantined'])} tệp vào quarantine | "
                f"đã tự động xóa: 0 (giữ lại bằng --keep-quarantine):"
            )
        deleted_targets = {target for _rel, target, _bucket in deleted_list}
        for rel, target, bucket in report["quarantined"]:
            status_tag = ""
            if not report["dry_run"] and auto_del:
                status_tag = " [đã xóa]" if target in deleted_targets else " [chưa xóa]"
            print(f"  - {rel} -> {target} ({bucket}){status_tag}")
    if report.get("quarantine_errors"):
        print(f"{prefix}Lỗi quarantine/tự động xóa ({len(report['quarantine_errors'])}):")
        for rel, detail, bucket in report["quarantine_errors"]:
            print(f"  ! {rel} ({bucket}): {detail}")
    if "sha_groups" in report:
        groups = report["sha_groups"]
        print(f"{prefix}Nhóm trùng SHA-256: {len(groups)}")
        for sha, paths in groups:
            print(f"  = {sha}: {', '.join(paths)}")
    if "near_pairs" in report:
        pairs = report["near_pairs"]
        print(f"{prefix}Cặp gần giống (dHash <= {report['max_distance']}): {len(pairs)}")
        for a, b, dist in pairs:
            print(f"  ~ {dist}: {a} <> {b}")
    print(f"{prefix}Đã ghi index: {'có' if report['written'] else 'không (dry-run hoặc lỗi)'}")


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Đồng bộ lại media_index.json của kho ảnh Linh Lung "
            "(mặc định tự động xóa tệp sau khi đưa vào quarantine)."
        ),
    )
    parser.add_argument("--dry-run", action="store_true", help="Chỉ báo cáo, không ghi file và không di chuyển tệp.")
    parser.add_argument("--report-dups", action="store_true", help="Liệt kê nhóm trùng SHA-256 và cặp gần giống dHash.")
    parser.add_argument(
        "--filter-screenshots",
        action="store_true",
        help="Loại khỏi index các ảnh tĩnh bị evaluate_media_for_collection đánh dấu screenshot/quá lớn.",
    )
    parser.add_argument(
        "--skip-truncated",
        action="store_true",
        help="Bỏ qua ảnh tĩnh bị cắt cụt / không tính được dHash.",
    )
    parser.add_argument(
        "--quarantine-dir",
        default=None,
        help="Di chuyển tệp bị loại vào <path>/screenshots/ và <path>/truncated/ rồi tự động xóa (mặc định không bật).",
    )
    parser.add_argument(
        "--keep-quarantine",
        action="store_true",
        help="Giữ lại tệp trong thư mục quarantine thay vì tự động xóa (mặc định tắt = tự động xóa).",
    )
    parser.add_argument("--custom-media-dir", default=DEFAULT_CUSTOM_MEDIA_DIR, help="Mặc định data/custom_media.")
    parser.add_argument("--emotion-media-file", default=DEFAULT_EMOTION_MEDIA_FILE, help="Mặc định data/emotion_media.json.")
    parser.add_argument("--output", default=None, help="Mặc định <custom_media_dir>/media_index.json.")
    parser.add_argument(
        "--max-distance",
        type=int,
        default=DEFAULT_MAX_DISTANCE,
        help=f"Ngưỡng dHash coi là gần giống (mặc định {DEFAULT_MAX_DISTANCE}).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    report = rebuild_media_index(
        custom_media_dir=args.custom_media_dir,
        emotion_media_file=args.emotion_media_file,
        output=args.output,
        dry_run=args.dry_run,
        report_dups=args.report_dups,
        filter_screenshots=args.filter_screenshots,
        skip_truncated=args.skip_truncated,
        quarantine_dir=args.quarantine_dir,
        auto_delete_quarantine=not args.keep_quarantine,
        max_distance=args.max_distance,
    )
    _print_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
