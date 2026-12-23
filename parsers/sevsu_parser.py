"""Новости СевГУ: RSS, при ошибке или отсутствии свежих записей — официальная стена ВК."""
import calendar
import hashlib
import html
import logging
import re
import time
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse

logger = logging.getLogger(__name__)
MSK = timezone(timedelta(hours=3))


def strip_html(value):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", value or "")).split())


def format_date(timestamp):
    return datetime.fromtimestamp(timestamp, MSK).strftime("%d.%m.%Y %H:%M МСК")


def news_id(title):
    # Один заголовок из двух источников получает одинаковый идентификатор.
    normal = " ".join(re.sub(r"[^\w\s]", " ", title.casefold()).split())
    return hashlib.sha256(normal.encode()).hexdigest()


class SevSUParser:
    def __init__(self, rss_url, vk, domain="sevsu", max_age_hours=60, rss_loader=None):
        self.rss_url = rss_url
        self.vk = vk
        self.domain = domain
        self.max_age_hours = max_age_hours
        self.rss_loader = rss_loader or self.load_rss

    @staticmethod
    def load_rss(url):
        import requests
        import feedparser
        response = requests.get(url, timeout=(5, 15))
        response.raise_for_status()
        feed = feedparser.parse(response.content)
        if not feed.get("version") or (feed.bozo and not feed.entries):
            raise ValueError("Некорректная RSS-лента")
        return feed.entries

    def fresh(self, timestamp):
        return 0 <= time.time() - timestamp <= self.max_age_hours * 3600

    def item(self, title, description, link, timestamp, source):
        title = strip_html(title).strip()
        if not title or urlparse(link).scheme not in ("http", "https") or not self.fresh(timestamp):
            return None
        return dict(id=news_id(title), title=title[:250], description=strip_html(description)[:500],
                    link=link, timestamp=timestamp, date=format_date(timestamp), source=source)

    def from_rss(self):
        result = []
        for entry in self.rss_loader(self.rss_url):
            date = entry.get("published_parsed") or entry.get("updated_parsed")
            if not date:
                continue
            item = self.item(entry.get("title", ""), entry.get("description", ""),
                             entry.get("link", ""), calendar.timegm(date), "Сайт СевГУ")
            if item:
                result.append(item)
        return result

    def from_vk(self):
        result = []
        for post in self.vk.wall.get(domain=self.domain, count=30, filter="owner")["items"]:
            text = post.get("text", "").strip()
            if not text or not post.get("date") or not post.get("owner_id") or not post.get("id"):
                continue
            title = text.splitlines()[0].strip()
            # Ссылка на сайт, если пост содержит её, помогает убрать межисточниковые повторы.
            link = f"https://vk.com/wall{post['owner_id']}_{post['id']}"
            for a in post.get("attachments", []):
                if a.get("type") == "link":
                    candidate = a.get("link", {}).get("url", "")
                    if urlparse(candidate).hostname in ("sevsu.ru", "www.sevsu.ru"):
                        link = candidate
                        title = a["link"].get("title") or title
                        break
            item = self.item(title, text, link, post["date"], "ВК СевГУ")
            if item:
                result.append(item)
        return result

    def fetch_news(self):
        try:
            news = self.from_rss()
        except Exception:
            logger.warning("RSS недоступен. Используем резерв ВК.")
            news = []
        if not news:
            logger.info("В RSS нет доступных свежих новостей. Проверяем ВК.")
            news = self.from_vk()  # Ошибка резерва не выдаётся за отсутствие новостей.
            logger.info("ВК СевГУ: получено свежих новостей — %s.", len(news))
        else:
            logger.info("RSS СевГУ: получено свежих новостей — %s.", len(news))
        unique = {n["id"]: n for n in news}
        return sorted(unique.values(), key=lambda n: n["timestamp"])
