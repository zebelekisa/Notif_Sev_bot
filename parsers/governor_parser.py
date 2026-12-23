"""Распознавание гражданских оповещений. Не определяет обстановку самостоятельно."""
import logging
import re
from io import BytesIO

from parsers.sevsu_parser import format_date

logger = logging.getLogger(__name__)


def classify(text):
    """Только однозначные заголовки, а не упоминания тревог в обычных новостях."""
    text = " ".join(text.casefold().replace("ё", "е").split()).strip("🚨⚠✅❗‼🔴🟢 !.")
    if re.fullmatch(r"(?:внимание всем[!:. ]+)?воздушная тревога[!.]*", text):
        return "ALERT"
    if re.fullmatch(r"отбой воздушной тревоги[!.]*", text):
        return "CLEAR"
    return None


class GovernorParser:
    def __init__(self, vk, domain, ocr_enabled=True):
        self.vk = vk
        self.domain = domain
        self.ocr_enabled = ocr_enabled

    @staticmethod
    def image_text(url):
        import requests
        import pytesseract
        from PIL import Image
        try:
            with requests.get(url, timeout=(5, 10), stream=True) as response:
                response.raise_for_status()
                data = bytearray()
                for chunk in response.iter_content(65536):
                    data.extend(chunk)
                    if len(data) > 5_000_000:
                        return ""
            with Image.open(BytesIO(data)) as img:
                img.thumbnail((1200, 1200))
                return pytesseract.image_to_string(img.convert("L"), lang="rus", timeout=10)
        except Exception:
            logger.warning("Не удалось распознать изображение оповещения.")
            return ""

    def fetch_posts(self, limit=30):
        result = self.vk.wall.get(domain=self.domain, count=limit, filter="owner")
        posts = [p for p in result["items"] if p.get("id") and p.get("owner_id") and p.get("date")]
        return sorted(posts, key=lambda p: (p["date"], p["id"]))

    def classify_post(self, post):
        kind = classify(post.get("text", ""))
        if kind:
            return kind, "text"
        # OCR только выявляет кандидатов для ручной проверки, не объявляет отбой.
        if self.ocr_enabled and not post.get("text", "").strip():
            for a in post.get("attachments", []):
                if a.get("type") == "photo":
                    sizes = a.get("photo", {}).get("sizes", [])
                    if sizes:
                        url = max(sizes, key=lambda s: s.get("width", 0)).get("url")
                        if url and classify(self.image_text(url)):
                            return "REVIEW", "ocr"
        return None, None


def post_url(post):
    return f"https://vk.com/wall{post['owner_id']}_{post['id']}"


def format_post(post, kind):
    titles = {
        "ALERT": "В официальном источнике опубликовано сообщение о тревоге.",
        "CLEAR": "В официальном источнике опубликовано сообщение об отбое.",
        "REVIEW": "В источнике обнаружена публикация для ручной проверки.",
    }
    return f"{titles[kind]}\n{format_date(post['date'])}\n{post_url(post)}\n\nПроверяйте актуальность по официальным каналам. Бот — дополнительный источник."
