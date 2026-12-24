# parsers/vk_news_parser.py
import logging
from datetime import datetime, timedelta, timezone

import vk_api
from config import NEWS_MAX_AGE_HOURS

logger = logging.getLogger(__name__)


class VKNewsParser:
    """Получает свежие публикации официального сообщества СевГУ."""

    def __init__(self, token: str, group_domain: str = "sevsu"):
        self.vk = vk_api.VkApi(token=token).get_api() if token else None
        self.group_domain = group_domain

    def fetch_news(self, count: int = 20) -> list | None:
        if not self.vk:
            logger.warning("VK_SERVICE_TOKEN не задан: новости ВК недоступны.")
            return None

        try:
            response = self.vk.wall.get(
                domain=self.group_domain, count=count, filter="owner", v="5.199"
            )
        except Exception as e:
            logger.error("Ошибка получения новостей СевГУ из ВК: %s", e)
            return None

        msk = timezone(timedelta(hours=3))
        oldest = datetime.now(timezone.utc) - timedelta(hours=NEWS_MAX_AGE_HOURS)
        news = []
        for post in response.get("items", []):
            published = datetime.fromtimestamp(post["date"], tz=timezone.utc)
            if published < oldest:
                continue

            text = post.get("text", "").strip()
            link = f"https://vk.com/wall{post['owner_id']}_{post['id']}"
            news.append({
                "id": post["id"],
                "text": text,
                "link": link,
                "date": published.astimezone(msk).strftime("%d.%m.%Y %H:%M"),
                "timestamp": post["date"],
                "source": "СевГУ (VK)",
            })

        # Закреплённая запись может быть не самой новой.
        return sorted(news, key=lambda n: n["timestamp"], reverse=True)
