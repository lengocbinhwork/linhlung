import io
import os
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from services import channel_handlers as ch
from services import media_extractor as me


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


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


if __name__ == "__main__":
    unittest.main()
