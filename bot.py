"""Главное меню, подписки и доставка новостей."""
import hashlib
import logging
import threading
import time
from datetime import datetime, timezone

import config
from parsers.sevsu_parser import SevSUParser
from parsers.governor_parser import GovernorParser, format_post, post_url
from storage.db import Storage
from group_commands import GroupCommands, GROUP_MENU, SAFE, NEED_HELP, SUMMARY

logger = logging.getLogger(__name__)

START = "Начать"
STATUS = "🚨 Статус тревоги"
NEWS = "📰 Новости"
MEMO = "📋 Памятка"
SETTINGS = "⚙️ Настройки"
TEST = "🧪 Тест тревог"
TEST_NEWS = "🧪 Тест источников новостей"
TEST_NOTIFICATION = "🔔 Тест уведомления"
CLEAR_NEWS = "🗑 Очистить новости"
BACK = "⬅️ Назад"


def main_keyboard():
    from vk_api.keyboard import VkKeyboard, VkKeyboardColor
    k = VkKeyboard(one_time=False)
    k.add_button(STATUS, color=VkKeyboardColor.PRIMARY)
    k.add_button(NEWS)
    k.add_line()
    k.add_button(MEMO)
    k.add_button(SETTINGS)
    k.add_line()
    k.add_button(GROUP_MENU)
    return k.get_keyboard()


def group_keyboard():
    from vk_api.keyboard import VkKeyboard, VkKeyboardColor
    k = VkKeyboard(one_time=False)
    k.add_button(SAFE, color=VkKeyboardColor.POSITIVE)
    k.add_button(NEED_HELP, color=VkKeyboardColor.NEGATIVE)
    k.add_line()
    k.add_button(SUMMARY)
    k.add_line()
    k.add_button(BACK)
    return k.get_keyboard()


def settings_keyboard(prefs):
    from vk_api.keyboard import VkKeyboard, VkKeyboardColor
    k = VkKeyboard(one_time=False)
    for label, enabled in zip(("Тревоги", "Новости"), prefs):
        k.add_button(f"{label}: {'вкл ✅' if enabled else 'выкл ❌'}",
                     color=VkKeyboardColor.POSITIVE if enabled else VkKeyboardColor.NEGATIVE)
        k.add_line()
    k.add_button(TEST)
    k.add_button(TEST_NEWS)
    k.add_line()
    k.add_button(TEST_NOTIFICATION)
    k.add_line()
    k.add_button(CLEAR_NEWS)
    k.add_line()
    k.add_button(BACK)
    return k.get_keyboard()


def format_news(n):
    return f"📰 {n['source']}\n{n['date']}\n\n{n['title']}\n\n{n['description']}\n\n{n['link']}"


def random_id(peer, kind, item):
    raw = hashlib.sha256(f"{peer}:{kind}:{item}".encode()).digest()
    return int.from_bytes(raw[:4], "big") % 2147483646 + 1


class NotificationBot:
    def __init__(self, vk, source_vk, storage, news=None, governor=None):
        self.vk = vk
        self.storage = storage
        self.group_commands = GroupCommands(storage, self.send_message)
        self.sevsu_site = news or SevSUParser(config.SEVSU_NEWS_URL, source_vk,
                                              config.SEVSU_VK_DOMAIN, config.NEWS_MAX_AGE_HOURS)
        self.governor_parser = governor or GovernorParser(source_vk, config.GOVERNOR_DOMAIN,
                                                           config.OCR_ENABLED)
        self.news_lock = threading.Lock()
        self.alert_lock = threading.Lock()

    def send_message(self, peer, text, keyboard=None, message_id=0):
        params = dict(peer_id=peer, message=text, random_id=message_id)
        if keyboard is not None:
            params["keyboard"] = keyboard
        try:
            self.vk.messages.send(**params)
            return True
        except Exception:
            logger.warning("Не удалось отправить сообщение ВК.")
            return False

    def deliver(self, peer, kind, item_id, message):
        if self.storage.was_delivered(peer, kind, item_id):
            return False
        epoch = (self.storage.get_setting(f"news_epoch:{peer}") or "0") if kind == "news" else "0"
        if not self.send_message(peer, message, message_id=random_id(peer, kind, f"{epoch}:{item_id}")):
            return False
        self.storage.mark_delivered(peer, kind, item_id)
        return True

    def send_news(self, peers, manual=False):
        with self.news_lock:
            try:
                news = self.sevsu_site.fetch_news()
            except Exception:
                logger.warning("Оба источника новостей недоступны.")
                if manual:
                    self.send_message(peers[0], "Не удалось получить новости. Попробуйте позже.")
                return
            for peer in peers:
                unread = [n for n in news if not self.storage.was_delivered(peer, "news", n["id"])]
                if manual and not unread:
                    self.send_message(peer, "Новых новостей пока нет.")
                for n in unread[:8] if manual else unread:
                    self.deliver(peer, "news", n["id"], format_news(n))

    def process_news(self):
        peers = self.storage.get_subscribers("news")
        if peers:
            logger.info("Проверка новостей: подписчиков — %s.", len(peers))
            self.send_news(peers)

    def test_news(self, peer):
        lines = ["ТЕСТ источников новостей (без рассылки):"]
        for name, fetch in (("RSS СевГУ", self.sevsu_site.from_rss),
                            ("ВК СевГУ", self.sevsu_site.from_vk)):
            try:
                items = fetch()
                lines.append(f"{name}: доступен, свежих записей — {len(items)}.")
            except Exception:
                lines.append(f"{name}: недоступен. Проверьте настройки источника.")
        self.send_message(peer, "\n".join(lines))

    def test_notification(self, peer):
        # Только запросившему пользователю: не меняет историю и не имитирует тревогу.
        self.send_message(peer, "ТЕСТ УВЕДОМЛЕНИЯ. Если вы видите сообщение, доставка в ВК работает. "
                                "Это техническая проверка, не гражданское оповещение.")

    def process_alerts(self):
        # Не отправляем старые сообщения при первом включении.
        if not config.ALERTS_ENABLED:
            return
        with self.alert_lock:
            try:
                posts = self.governor_parser.fetch_posts()
            except Exception:
                logger.warning("Источник гражданских оповещений недоступен.")
                return
            logger.info("Проверка источника оповещений: получено публикаций — %s.", len(posts))
            start = self.storage.get_setting("alerts_since")
            if start is None:
                self.storage.set_setting("alerts_since", int(time.time()))
                return
            # При возобновлении работы не пересылаем архивные оповещения.
            for p in posts:
                if p["date"] <= int(start) or not 0 <= time.time() - p["date"] <= 600:
                    continue
                item = f"{p['owner_id']}_{p['id']}" if p.get("owner_id") and p.get("id") else None
                if not item:
                    continue
                peers = [peer for peer in self.storage.get_subscribers("alerts")
                         if not self.storage.was_delivered(peer, "alerts", item)]
                if not peers:
                    continue
                kind, method = self.governor_parser.classify_post(p)
                if method != "text" and not (kind == "REVIEW" and config.ALERT_REVIEW_ENABLED):
                    continue
                for peer in peers:
                    self.deliver(peer, "alerts", item, format_post(p, kind))

    def show_status(self, peer):
        # Выводится последняя публикация, а не неподтверждённое состояние города.
        try:
            posts = self.governor_parser.fetch_posts()
            for p in reversed(posts):
                kind, method = self.governor_parser.classify_post(p)
                if kind == "REVIEW":
                    self.send_message(peer, "Актуальный статус неизвестен. " + format_post(p, kind))
                    return
                if method == "text":
                    self.send_message(peer, "Актуальный статус неизвестен. Последнее распознанное сообщение:\n" + format_post(p, kind))
                    return
            self.send_message(peer, "Актуальный статус неизвестен. Проверьте официальные каналы.")
        except Exception:
            self.send_message(peer, "Источник недоступен. Актуальный статус неизвестен.")

    def test_alerts(self, peer):
        try:
            posts = self.governor_parser.fetch_posts(limit=30)
            candidates = []
            for p in reversed(posts):
                kind, method = self.governor_parser.classify_post(p)
                if kind:
                    candidates.append(f"{'Нужна проверка' if kind == 'REVIEW' else 'Текст: найден заголовок'} — {post_url(p)}")
            self.send_message(peer, f"ТЕСТ (без рассылки): проверено публикаций — {len(posts)}, "
                                    f"распознано кандидатов — {len(candidates)}. Тест не определяет актуальный статус.\n"
                                    f"Автопересылка: {'включена' if config.ALERTS_ENABLED else 'выключена'}; "
                                    f"OCR: {'включен' if config.OCR_ENABLED else 'выключен'}."
                                    + ("\n\n" + "\n".join(candidates[:15]) if candidates else ""))
        except Exception:
            self.send_message(peer, "Тест: источник недоступен.")

    def handle_message(self, event):
        user = event.message.from_id
        peer = event.message.peer_id
        text = event.message.text.strip()
        if user != peer or user <= 0:
            return  # MVP: только диалоги с ботом.
        if text.lower() in ("/start", "начать", "start", ""):
            self.storage.add_subscriber(user, peer)
            self.send_message(peer, "Привет! Выберите действие.", main_keyboard())
            return
        self.storage.add_subscriber(user, peer)
        if text == GROUP_MENU or text.lower() == "/group" or text.lower().startswith("/join ") or text.lower().startswith("/confirm_join "):
            self.group_commands.handle(peer, text, group_keyboard())
        elif self.group_commands.handle(peer, text):
            return
        elif text == NEWS:
            self.send_news([peer], manual=True)
        elif text == STATUS:
            self.show_status(peer)
        elif text == MEMO:
            self.send_message(peer, "При угрозе следуйте официальным указаниям служб оповещения. "
                                    "Не полагайтесь только на бота.\n"
                                    f"Источник: https://vk.com/{config.GOVERNOR_DOMAIN}", main_keyboard())
        elif text == SETTINGS:
            self.send_message(peer, "Настройки уведомлений. Кнопки показывают текущее состояние подписки; "
                                    "нажатие меняет его.", settings_keyboard(self.storage.preferences(user)))
        elif text in ("Тревоги: вкл ✅", "Тревоги: выкл ❌", "🔔 Тревоги: вкл ✅", "🔕 Тревоги: выкл ❌"):
            self.storage.toggle(user, "alerts")
            self.send_message(peer, "Настройки обновлены.", settings_keyboard(self.storage.preferences(user)))
        elif text in ("Новости: вкл ✅", "Новости: выкл ❌", "📨 Новости: вкл ✅", "🔕 Новости: выкл ❌"):
            self.storage.toggle(user, "news")
            self.send_message(peer, "Настройки обновлены.", settings_keyboard(self.storage.preferences(user)))
        elif text == CLEAR_NEWS:
            with self.news_lock:
                count = self.storage.clear_news(peer)
            self.send_message(peer, f"История ваших новостей очищена: {count}.", settings_keyboard(self.storage.preferences(user)))
        elif text.lower() == "/test_alerts" or text in (TEST, "🧪 Тест тревог (Губернатор)"):
            self.test_alerts(peer)
        elif text == TEST_NEWS or text.lower() == "/test_news":
            self.test_news(peer)
        elif text == TEST_NOTIFICATION or text.lower() == "/test_notification":
            self.test_notification(peer)
        elif text == BACK:
            self.send_message(peer, "Главное меню:", main_keyboard())
        else:
            self.send_message(peer, "Выберите действие в меню.", main_keyboard())


def main():
    import vk_api
    from vk_api.bot_longpoll import VkBotLongPoll, VkBotEventType
    from apscheduler.schedulers.background import BackgroundScheduler

    config.validate()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    session = vk_api.VkApi(token=config.VK_TOKEN)
    source = vk_api.VkApi(token=config.VK_SERVICE_TOKEN).get_api()
    bot = NotificationBot(session.get_api(), source, Storage(config.DB_PATH))
    longpoll = VkBotLongPoll(session, config.GROUP_ID)
    scheduler = BackgroundScheduler()
    scheduler.add_job(bot.process_news, "interval", minutes=config.NEWS_CHECK_INTERVAL_MINUTES,
                      max_instances=1, coalesce=True, next_run_time=datetime.now(timezone.utc))
    scheduler.add_job(bot.process_alerts, "interval", minutes=config.CHECK_INTERVAL_MINUTES,
                      max_instances=1, coalesce=True, next_run_time=datetime.now(timezone.utc))
    scheduler.add_job(bot.group_commands.groups.expire, "interval", minutes=15,
                      max_instances=1, coalesce=True, next_run_time=datetime.now(timezone.utc))
    scheduler.start()
    logger.info("Бот запущен. Новости: каждые %s мин., проверка оповещений: %s.",
                config.NEWS_CHECK_INTERVAL_MINUTES,
                "включена" if config.ALERTS_ENABLED else "выключена")
    try:
        for event in longpoll.listen():
            if event.type == VkBotEventType.MESSAGE_NEW:
                try:
                    bot.handle_message(event)
                except Exception:
                    logger.exception("Ошибка обработки команды.")
    finally:
        scheduler.shutdown()


if __name__ == "__main__":
    main()
