from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import io
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from services import channel_handlers as ch
from services import media_extractor as me


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _gif_bytes(size=(100, 100)) -> bytes:
    buf = io.BytesIO()
    f1 = Image.new("RGB", size, (255, 0, 0))
    f2 = Image.new("RGB", size, (0, 0, 255))
    f1.save(buf, format="GIF", save_all=True, append_images=[f2], duration=100, loop=0)
    return buf.getvalue()


def _write_bytes(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as wf:
        wf.write(data)


def _thumb_pixels_96(im: Image.Image):
    """Mô phỏng bước lấy mẫu 96x96 của bộ lọc để kiểm chứng tỷ lệ nền của fixture."""
    thumb = im.convert("RGB").resize((96, 96))
    pixels = list(thumb.get_flattened_data() if hasattr(thumb, "get_flattened_data") else thumb.getdata())
    return pixels


def _discord_dark_ratio_96(im: Image.Image) -> float:
    pixels = _thumb_pixels_96(im)
    hit = sum(
        1
        for r, g, b in pixels
        if 24 <= r <= 62 and 25 <= g <= 65 and 28 <= b <= 72 and abs(r - g) <= 8 and abs(g - b) <= 10
    )
    return hit / len(pixels)


def _amoled_ratio_96(im: Image.Image) -> float:
    pixels = _thumb_pixels_96(im)
    return sum(1 for r, g, b in pixels if r <= 20 and g <= 20 and b <= 20) / len(pixels)


def _make_colorful_meme(size=(512, 512)) -> bytes:
    im = Image.new("RGB", size, (240, 180, 60))
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, size[0], size[1] // 3], fill=(40, 120, 210))
    d.ellipse([size[0] // 4, size[1] // 4, size[0] * 3 // 4, size[1] * 3 // 4], fill=(220, 60, 80))
    d.rectangle([size[0] // 3, size[1] // 2, size[0] * 2 // 3, size[1] * 7 // 8], fill=(30, 170, 90))
    return _png_bytes(im)


def _make_discord_dark_screenshot(size=(900, 600)) -> bytes:
    # Discord dark theme background (#313338) with a few thin text bars
    im = Image.new("RGB", size, (49, 51, 56))
    d = ImageDraw.Draw(im)
    for y in range(40, 560, 70):
        d.rectangle([80, y, 520, y + 14], fill=(219, 222, 225))
    return _png_bytes(im)


def _make_light_chat_screenshot(size=(850, 600)) -> bytes:
    im = Image.new("RGB", size, (255, 255, 255))
    d = ImageDraw.Draw(im)
    for y in range(50, 550, 80):
        d.rectangle([60, y, 420, y + 20], fill=(220, 232, 250))
    return _png_bytes(im)


def _make_resized_discord_dark_screenshot() -> Image.Image:
    """Discord dark (#313338) bị nén/resize: nền tối chỉ còn ~48% (dưới ngưỡng cũ 55%)."""
    im = Image.new("RGB", (640, 1024), (49, 51, 56))
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 640, 520], fill=(240, 241, 245))  # ~51% diện tích là bong bóng chat sáng
    for y in range(20, 500, 60):
        d.rectangle([40, y, 520, y + 18], fill=(88, 101, 242))
        d.rectangle([120, y + 26, 600, y + 44], fill=(228, 230, 235))
    return im


def _make_amoled_dark_screenshot() -> Image.Image:
    """Giao diện chat nền đen AMOLED (#000000-#0a0a0a) chiếm ~60% diện tích."""
    im = Image.new("RGB", (720, 1100), (0, 0, 0))  # tỷ lệ 1.53 -> chưa chạm tall_phone_screenshot
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 720, 660], fill=(6, 6, 6))  # ~60% nền gần đen tuyền
    d.rectangle([0, 660, 720, 1100], fill=(246, 247, 249))
    for y in range(690, 1080, 70):
        d.rectangle([40, y, 600, y + 30], fill=(88, 101, 242))
    return im


def _make_transparent_sticker(size=(736, 736)) -> Image.Image:
    """Sticker PNG nền trong suốt (>60% alpha=0) -> convert("RGB") sẽ thành màu đen tuyền."""
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse([180, 180, 556, 556], fill=(255, 120, 40, 255))
    d.ellipse([250, 250, 486, 486], fill=(255, 255, 255, 255))
    d.rectangle([300, 300, 436, 436], fill=(20, 20, 20, 255))
    return im


class TestMediaFilterAndDedup(unittest.TestCase):
    def test_rejects_tall_phone_screenshot(self):
        im = Image.new("RGB", (1080, 2340), (120, 80, 160))
        d = ImageDraw.Draw(im)
        d.rectangle([100, 200, 980, 1000], fill=(20, 180, 120))
        ok, cat, reason = me.evaluate_media_for_collection(_png_bytes(im), "image/png", "upload.png")
        self.assertFalse(ok)
        self.assertEqual(reason, "tall_phone_screenshot")

    def test_rejects_discord_dark_chat_ui(self):
        ok, cat, reason = me.evaluate_media_for_collection(
            _make_discord_dark_screenshot(), "image/png", "chat.png"
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "discord_dark_chat_ui")

    def test_rejects_light_chat_screenshot(self):
        ok, cat, reason = me.evaluate_media_for_collection(
            _make_light_chat_screenshot(), "image/png", "zalo.png"
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "light_chat_screenshot")

    def test_rejects_screenshot_filename(self):
        meme = _make_colorful_meme((400, 400))
        for bad_name in ("Screenshot_20261222.png", "chup_man_hinh_1.png", "SnippingTool.png"):
            ok, _, reason = me.evaluate_media_for_collection(meme, "image/png", bad_name)
            self.assertFalse(ok, msg=bad_name)
            self.assertTrue(reason.startswith("screenshot_filename:"))

    def test_accepts_meme_icon_sticker_gif_emoji(self):
        # Static colorful meme -> memes/
        ok, cat, _ = me.evaluate_media_for_collection(_make_colorful_meme((512, 512)), "image/png", "pepe.png")
        self.assertTrue(ok)
        self.assertEqual(cat, "memes")

        # Small icon -> icons/
        ok, cat, _ = me.evaluate_media_for_collection(_make_colorful_meme((128, 128)), "image/png", "icon.png")
        self.assertTrue(ok)
        self.assertEqual(cat, "icons")

        # Transparent sticker -> stickers/
        rgba = Image.new("RGBA", (320, 320), (0, 0, 0, 0))
        ImageDraw.Draw(rgba).ellipse([40, 40, 280, 280], fill=(255, 100, 50, 255))
        ok, cat, _ = me.evaluate_media_for_collection(_png_bytes(rgba), "image/png", "cute.png")
        self.assertTrue(ok)
        self.assertEqual(cat, "stickers")

        # Discord sticker flag -> stickers/
        ok, cat, _ = me.evaluate_media_for_collection(b"fake", "image/png", "st.png", is_sticker=True)
        self.assertTrue(ok)
        self.assertEqual(cat, "stickers")

        # Emoji flag -> icons/
        ok, cat, _ = me.evaluate_media_for_collection(b"fake", "image/png", "em.png", is_emoji=True)
        self.assertTrue(ok)
        self.assertEqual(cat, "icons")

        # Animated GIF -> gifs/
        buf = io.BytesIO()
        f1 = Image.new("RGB", (100, 100), (255, 0, 0))
        f2 = Image.new("RGB", (100, 100), (0, 0, 255))
        f1.save(buf, format="GIF", save_all=True, append_images=[f2], duration=100, loop=0)
        ok, cat, _ = me.evaluate_media_for_collection(buf.getvalue(), "image/gif", "laugh.gif")
        self.assertTrue(ok)
        self.assertEqual(cat, "gifs")

    def test_url_normalization_tenor_giphy_discord(self):
        self.assertEqual(
            me.normalize_media_url("https://tenor.com/view/happy-cat-gif-123456789?utm_source=discord"),
            me.normalize_media_url("http://tenor.com/view/other-slug-123456789/"),
        )
        self.assertEqual(
            me.normalize_media_url("https://media.giphy.com/media/abc123XYZ0/giphy.gif"),
            me.normalize_media_url("https://giphy.com/gifs/funny-abc123XYZ0"),
        )
        self.assertEqual(
            me.normalize_media_url("https://cdn.discordapp.com/attachments/1/2/a.png?ex=111&is=222&hm=333"),
            me.normalize_media_url("https://cdn.discordapp.com/attachments/1/2/a.png?ex=999&is=888&hm=777"),
        )

    def test_dhash_catches_resized_duplicate(self):
        orig_bytes = _make_colorful_meme((512, 512))
        resized = Image.open(io.BytesIO(orig_bytes)).resize((256, 256))
        resized_bytes = _png_bytes(resized)

        other = Image.new("RGB", (512, 512), (20, 20, 220))
        ImageDraw.Draw(other).polygon([(50, 450), (450, 450), (250, 60)], fill=(255, 255, 0))
        other_bytes = _png_bytes(other)

        h1 = me.compute_dhash(orig_bytes)
        h2 = me.compute_dhash(resized_bytes)
        h3 = me.compute_dhash(other_bytes)
        self.assertIsNotNone(h1)
        self.assertLessEqual(me.dhash_distance(h1, h2), 5)
        self.assertGreater(me.dhash_distance(h1, h3), 5)

    def test_global_hash_lookup_across_subfolders(self):
        with tempfile.TemporaryDirectory() as tmp:
            memes_dir = os.path.join(tmp, "memes")
            os.makedirs(memes_dir, exist_ok=True)
            with open(os.path.join(memes_dir, "happy_abcdef123456.png"), "wb") as wf:
                wf.write(b"x")
            with patch.object(ch, "CUSTOM_MEDIA_DIR", tmp):
                self.assertTrue(ch._custom_media_hash_exists(os.path.join(tmp, "stickers"), "abcdef123456"))
                self.assertFalse(ch._custom_media_hash_exists(os.path.join(tmp, "stickers"), "000000000000"))

    # ------------------------------------------------------------------
    # Siết bộ lọc: Discord dark < 55%, AMOLED, và bẫy sticker nền trong suốt
    # ------------------------------------------------------------------

    def test_rejects_resized_discord_dark_screenshot_under_55pct(self):
        im = _make_resized_discord_dark_screenshot()
        dark_ratio = _discord_dark_ratio_96(im)
        # Fixture phải nằm dưới ngưỡng cũ 0.55 nhưng trên ngưỡng mới 0.45
        self.assertGreaterEqual(dark_ratio, 0.45)
        self.assertLess(dark_ratio, 0.55)
        ok, _cat, reason = me.evaluate_media_for_collection(
            _png_bytes(im), "image/png", "tease_bf113e8307af.png"
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "discord_dark_chat_ui")

    def test_rejects_amoled_dark_chat_screenshot(self):
        im = _make_amoled_dark_screenshot()
        self.assertLess(1100 / 720, 1.75)  # chưa chạm tall_phone_screenshot
        self.assertGreaterEqual(_amoled_ratio_96(im), 0.50)
        ok, _cat, reason = me.evaluate_media_for_collection(
            _png_bytes(im), "image/png", "study_amoled_001.png"
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "amoled_dark_chat_ui")

    def test_accepts_transparent_sticker_with_black_rgb_background(self):
        im = _make_transparent_sticker()
        # Nền trong suốt biến thành đen tuyền sau convert("RGB") -> đếm AMOLED thô sẽ chặn nhầm
        self.assertGreaterEqual(_amoled_ratio_96(im.convert("RGB")), 0.60)
        ok, cat, reason = me.evaluate_media_for_collection(
            _png_bytes(im), "image/png", "love_22ba68c84f2c.png"
        )
        self.assertTrue(ok, msg=reason)
        self.assertNotEqual(reason, "amoled_dark_chat_ui")
        self.assertIn(cat, ("memes", "stickers"))

    # ------------------------------------------------------------------
    # Script đồng bộ kho ảnh cũ
    # ------------------------------------------------------------------

    def test_rebuild_media_index_filters_screenshots_and_truncated(self):
        from scripts import rebuild_media_index as rmi

        with tempfile.TemporaryDirectory() as tmp:
            media_dir = os.path.join(tmp, "custom_media")
            stickers = os.path.join(media_dir, "stickers")
            meme = _make_colorful_meme((512, 512))
            gif = _gif_bytes()
            shot = _png_bytes(_make_amoled_dark_screenshot())
            truncated = meme[: len(meme) // 2]
            _write_bytes(os.path.join(stickers, "happy_aaaaaaaaaaaa.png"), meme)
            _write_bytes(os.path.join(stickers, "happy_bbbbbbbbbbbb.png"), shot)
            _write_bytes(os.path.join(stickers, "happy_cccccccccccc.png"), truncated)
            _write_bytes(os.path.join(stickers, "happy_dddddddddddd.gif"), gif)

            emotion_file = os.path.join(tmp, "emotion_media.json")
            with open(emotion_file, "w", encoding="utf-8") as wf:
                json.dump(
                    {
                        "settings": {},
                        "emotions": {
                            "happy": {
                                "gifs": ["https://tenor.com/view/happy-cat-gif-123456789?utm_source=discord"],
                                "inline_emojis": ["<:Chohi:1581257366723109025>", "😆"],
                                "reactions": ["😆", "<a:Wiggle:1581256609462493264>"],
                            }
                        },
                    },
                    wf,
                    ensure_ascii=False,
                )

            out_path = os.path.join(media_dir, "media_index.json")
            shot_sha = me.compute_sha256_short(shot)
            # Index cũ: 1 sha mồ côi + sha của ảnh sẽ bị lọc + 1 emoji lạ
            _write_bytes(
                out_path,
                json.dumps(
                    {"sha256": ["aaaaaaaaaaaa", shot_sha], "dhash": [], "urls": [], "emojis": ["custom:999999999999999"]}
                ).encode("utf-8"),
            )

            report = rmi.rebuild_media_index(
                custom_media_dir=media_dir,
                emotion_media_file=emotion_file,
                output=out_path,
                filter_screenshots=True,
                skip_truncated=True,
            )

            with open(out_path, "r", encoding="utf-8") as rf:
                index = json.load(rf)

            self.assertEqual(set(index), {"sha256", "dhash", "urls", "emojis"})
            self.assertEqual(
                set(index["sha256"]),
                {"aaaaaaaaaaaa", me.compute_sha256_short(meme), me.compute_sha256_short(gif)},
            )
            self.assertNotIn(shot_sha, index["sha256"])
            self.assertEqual(index["dhash"], [me.compute_dhash(meme)])
            self.assertEqual(index["urls"], ["tenor:123456789"])
            self.assertEqual(
                set(index["emojis"]),
                {"custom:999999999999999", "custom:1581257366723109025", "😆", "custom:1581256609462493264"},
            )
            self.assertEqual(index, report["index"])

            self.assertEqual(report["filtered"], [("stickers/happy_bbbbbbbbbbbb.png", "amoled_dark_chat_ui")])
            self.assertEqual(
                [(rel, skipped) for rel, _why, skipped in report["truncated"]],
                [("stickers/happy_cccccccccccc.png", True)],
            )
            self.assertEqual(report["animated_skipped"], 1)
            self.assertTrue(report["written"])

    def test_rebuild_media_index_dry_run_and_quarantine_move(self):
        from scripts import rebuild_media_index as rmi

        with tempfile.TemporaryDirectory() as tmp:
            media_dir = os.path.join(tmp, "custom_media")
            stickers = os.path.join(media_dir, "stickers")
            meme = _make_colorful_meme((512, 512))
            shot = _png_bytes(_make_resized_discord_dark_screenshot())
            truncated = meme[: len(meme) // 2]
            _write_bytes(os.path.join(stickers, "happy_aaaaaaaaaaaa.png"), meme)
            _write_bytes(os.path.join(stickers, "happy_bbbbbbbbbbbb.png"), shot)
            _write_bytes(os.path.join(stickers, "happy_cccccccccccc.png"), truncated)
            out_path = os.path.join(media_dir, "media_index.json")
            quarantine = os.path.join(tmp, "quarantine")
            kwargs = dict(
                custom_media_dir=media_dir,
                emotion_media_file=os.path.join(tmp, "missing_emotion_media.json"),
                output=out_path,
                filter_screenshots=True,
                skip_truncated=True,
                quarantine_dir=quarantine,
                auto_delete_quarantine=False,
            )

            dry = rmi.rebuild_media_index(dry_run=True, **kwargs)
            self.assertFalse(os.path.exists(out_path))  # dry-run không ghi index
            self.assertFalse(os.path.exists(quarantine))  # dry-run không di chuyển tệp
            self.assertEqual(len(os.listdir(stickers)), 3)
            self.assertFalse(dry["written"])
            self.assertEqual({bucket for _rel, _target, bucket in dry["quarantined"]}, {"screenshots", "truncated"})

            real = rmi.rebuild_media_index(dry_run=False, **kwargs)
            self.assertTrue(real["written"])
            self.assertFalse(real["auto_delete_quarantine"])
            self.assertEqual(real["quarantine_deleted"], [])
            with open(out_path, "r", encoding="utf-8") as rf:
                index = json.load(rf)
            self.assertEqual(index["sha256"], [me.compute_sha256_short(meme)])
            self.assertEqual(sorted(os.listdir(stickers)), ["happy_aaaaaaaaaaaa.png"])
            self.assertTrue(os.path.isfile(os.path.join(quarantine, "screenshots", "happy_bbbbbbbbbbbb.png")))
            self.assertTrue(os.path.isfile(os.path.join(quarantine, "truncated", "happy_cccccccccccc.png")))

    def test_rebuild_media_index_quarantine_auto_deletes_by_default(self):
        from scripts import rebuild_media_index as rmi

        with tempfile.TemporaryDirectory() as tmp:
            media_dir = os.path.join(tmp, "custom_media")
            stickers = os.path.join(media_dir, "stickers")
            meme = _make_colorful_meme((512, 512))
            shot = _png_bytes(_make_resized_discord_dark_screenshot())
            truncated = meme[: len(meme) // 2]
            _write_bytes(os.path.join(stickers, "happy_aaaaaaaaaaaa.png"), meme)
            _write_bytes(os.path.join(stickers, "happy_bbbbbbbbbbbb.png"), shot)
            _write_bytes(os.path.join(stickers, "happy_cccccccccccc.png"), truncated)
            out_path = os.path.join(media_dir, "media_index.json")
            quarantine = os.path.join(tmp, "custom_media_quarantine")
            kwargs = dict(
                custom_media_dir=media_dir,
                emotion_media_file=os.path.join(tmp, "missing_emotion_media.json"),
                output=out_path,
                filter_screenshots=True,
                skip_truncated=True,
                quarantine_dir=quarantine,
            )

            dry = rmi.rebuild_media_index(dry_run=True, **kwargs)
            self.assertTrue(dry["auto_delete_quarantine"])
            self.assertEqual(dry["quarantine_deleted"], [])
            self.assertFalse(os.path.exists(quarantine))
            self.assertEqual(len(os.listdir(stickers)), 3)

            real = rmi.rebuild_media_index(dry_run=False, **kwargs)
            self.assertTrue(real["written"])
            self.assertTrue(real["auto_delete_quarantine"])
            self.assertEqual(len(real["quarantined"]), 2)
            self.assertEqual(len(real["quarantine_deleted"]), 2)
            self.assertEqual(real["quarantine_errors"], [])
            self.assertEqual(sorted(os.listdir(stickers)), ["happy_aaaaaaaaaaaa.png"])
            self.assertFalse(os.path.exists(os.path.join(quarantine, "screenshots", "happy_bbbbbbbbbbbb.png")))
            self.assertFalse(os.path.exists(os.path.join(quarantine, "truncated", "happy_cccccccccccc.png")))
            remaining_files = [
                os.path.join(root, name)
                for root, _dirs, files in os.walk(quarantine)
                for name in files
            ]
            self.assertEqual(remaining_files, [])

    def test_rebuild_media_index_quarantine_collision_io_error_and_cli_flag(self):
        import contextlib
        from pathlib import Path
        from scripts import rebuild_media_index as rmi

        with tempfile.TemporaryDirectory() as tmp:
            media_dir = os.path.join(tmp, "custom_media")
            stickers = os.path.join(media_dir, "stickers")
            quarantine = os.path.join(tmp, "custom_media_quarantine")
            shot = _png_bytes(_make_resized_discord_dark_screenshot())

            # Trùng tên: tệp cũ trong quarantine không bị ghi đè/xóa nhầm, tệp mới đổi tên _1 rồi tự xóa
            existing = os.path.join(quarantine, "screenshots", "happy_bbbbbbbbbbbb.png")
            _write_bytes(existing, b"preexisting")
            _write_bytes(os.path.join(stickers, "happy_bbbbbbbbbbbb.png"), shot)
            report = rmi.rebuild_media_index(
                custom_media_dir=media_dir,
                emotion_media_file=os.path.join(tmp, "missing.json"),
                output=os.path.join(media_dir, "media_index.json"),
                filter_screenshots=True,
                quarantine_dir=quarantine,
            )
            self.assertEqual(len(report["quarantine_deleted"]), 1)
            self.assertTrue(report["quarantine_deleted"][0][1].endswith("happy_bbbbbbbbbbbb_1.png"))
            self.assertFalse(os.path.exists(os.path.join(quarantine, "screenshots", "happy_bbbbbbbbbbbb_1.png")))
            self.assertEqual(Path(existing).read_bytes(), b"preexisting")

            # Lỗi I/O khi unlink được xử lý an toàn, không làm sập script và ghi vào quarantine_errors
            _write_bytes(os.path.join(stickers, "happy_dddddddddddd.png"), shot)
            stderr_buf = io.StringIO()
            with patch.object(Path, "unlink", side_effect=OSError("permission denied")), contextlib.redirect_stderr(stderr_buf):
                err_report = rmi.rebuild_media_index(
                    custom_media_dir=media_dir,
                    emotion_media_file=os.path.join(tmp, "missing.json"),
                    output=os.path.join(media_dir, "media_index.json"),
                    filter_screenshots=True,
                    quarantine_dir=quarantine,
                )
            self.assertEqual(len(err_report["quarantined"]), 1)
            self.assertEqual(err_report["quarantine_deleted"], [])
            self.assertEqual(len(err_report["quarantine_errors"]), 1)
            self.assertIn("permission denied", stderr_buf.getvalue())

            # Cờ CLI --keep-quarantine giữ lại tệp trong quarantine và in summary rõ ràng
            _write_bytes(os.path.join(stickers, "happy_eeeeeeeeeeee.png"), shot)
            stdout_buf = io.StringIO()
            with contextlib.redirect_stdout(stdout_buf):
                rc = rmi.main([
                    "--custom-media-dir", media_dir,
                    "--emotion-media-file", os.path.join(tmp, "missing.json"),
                    "--filter-screenshots",
                    "--quarantine-dir", quarantine,
                    "--keep-quarantine",
                ])
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.isfile(os.path.join(quarantine, "screenshots", "happy_eeeeeeeeeeee.png")))
            self.assertIn("đã tự động xóa: 0", stdout_buf.getvalue())

            # CLI mặc định (không --keep-quarantine) tự động xóa và in summary rõ số lượng
            _write_bytes(os.path.join(stickers, "happy_ffffffffffff.png"), shot)
            stdout_buf2 = io.StringIO()
            with contextlib.redirect_stdout(stdout_buf2):
                rc2 = rmi.main([
                    "--custom-media-dir", media_dir,
                    "--emotion-media-file", os.path.join(tmp, "missing.json"),
                    "--filter-screenshots",
                    "--quarantine-dir", quarantine,
                ])
            self.assertEqual(rc2, 0)
            self.assertFalse(os.path.exists(os.path.join(quarantine, "screenshots", "happy_ffffffffffff.png")))
            self.assertIn("đã tự động xóa: 1", stdout_buf2.getvalue())


if __name__ == "__main__":
    unittest.main()
