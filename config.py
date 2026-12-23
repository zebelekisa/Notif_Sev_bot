"""Настройки задаются через .env или переменные окружения."""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

VK_TOKEN = os.getenv("VK_TOKEN", "")
GROUP_ID = int(os.getenv("GROUP_ID", "0"))
VK_SERVICE_TOKEN = os.getenv("VK_SERVICE_TOKEN", "")
# Без ID администрирование групп отключено.
ADMIN_VK_ID = int(os.getenv("ADMIN_VK_ID") or "0")
SEVSU_NEWS_URL = os.getenv("SEVSU_NEWS_URL", "https://www.sevsu.ru/novosti/rss.php?section=0")
SEVSU_VK_DOMAIN = os.getenv("SEVSU_VK_DOMAIN", "sevsu")
GOVERNOR_DOMAIN = os.getenv("GOVERNOR_DOMAIN", "razvozhaev_m")
CHECK_INTERVAL_MINUTES = int(os.getenv("CHECK_INTERVAL_MINUTES", "2"))
NEWS_CHECK_INTERVAL_MINUTES = int(os.getenv("NEWS_CHECK_INTERVAL_MINUTES", "5"))
NEWS_MAX_AGE_HOURS = int(os.getenv("NEWS_MAX_AGE_HOURS", "60"))
DATA_DIR = Path(os.getenv("DATA_DIR", "."))
DB_PATH = DATA_DIR / "bot.db"
OCR_ENABLED = os.getenv("OCR_ENABLED", "1") == "1"
# Автоматическая пересылка гражданских оповещений отключена до проверки на тестовом сообществе.
ALERTS_ENABLED = os.getenv("ALERTS_ENABLED", "0") == "1"
# Только нейтральная ссылка на потенциально значимую публикацию, не статус.
ALERT_REVIEW_ENABLED = os.getenv("ALERT_REVIEW_ENABLED", "0") == "1"


def validate():
    if not VK_TOKEN or GROUP_ID <= 0 or not VK_SERVICE_TOKEN:
        raise RuntimeError("Укажите VK_TOKEN, GROUP_ID и VK_SERVICE_TOKEN в .env.")
    if min(CHECK_INTERVAL_MINUTES, NEWS_CHECK_INTERVAL_MINUTES, NEWS_MAX_AGE_HOURS) <= 0:
        raise RuntimeError("Интервалы и возраст новостей должны быть положительными.")
