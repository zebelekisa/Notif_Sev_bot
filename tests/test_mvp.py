import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import config
from bot import NotificationBot
from parsers.governor_parser import classify, GovernorParser
from parsers.sevsu_parser import SevSUParser
from storage.db import Storage


class BotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "bot.db"
        self.db = Storage(self.path)
        self.vk = Mock()
        self.news = Mock()
        self.governor = Mock()
        self.bot = NotificationBot(self.vk, Mock(), self.db, self.news, self.governor)
        self.item = dict(id="news1", title="Новость", description="Описание", date="01.01",
                         link="https://sevsu.ru/test", source="Сайт СевГУ")
        self.news.fetch_news.return_value = [self.item]

    def tearDown(self):
        self.temp.cleanup()

    def test_per_peer_dedup_and_restart(self):
        for peer in (1, 2):
            self.db.add_subscriber(peer, peer)
        self.bot.process_news()
        self.assertEqual(self.vk.messages.send.call_count, 2)
        self.bot.storage = Storage(self.path)
        self.bot.process_news()
        self.assertEqual(self.vk.messages.send.call_count, 2)

    def test_manual_history_does_not_affect_other(self):
        self.bot.send_news([1], manual=True)
        self.bot.send_news([2], manual=True)
        self.assertTrue(self.db.was_delivered(1, "news", "news1"))
        self.assertTrue(self.db.was_delivered(2, "news", "news1"))
        self.db.clear_news(1)
        self.assertFalse(self.db.was_delivered(1, "news", "news1"))
        self.assertTrue(self.db.was_delivered(2, "news", "news1"))

    def test_clear_history_uses_new_random_id(self):
        self.bot.deliver(1, "news", "id", "text")
        first = self.vk.messages.send.call_args.kwargs["random_id"]
        self.db.clear_news(1)
        self.bot.deliver(1, "news", "id", "text")
        self.assertNotEqual(first, self.vk.messages.send.call_args.kwargs["random_id"])

    def test_ocr_status_is_unknown(self):
        self.governor.fetch_posts.return_value = [{"date": int(time.time()), "owner_id": -1, "id": 2}]
        self.governor.classify_post.return_value = ("REVIEW", "ocr")
        self.bot.show_status(1)
        self.assertIn("неизвестен", self.vk.messages.send.call_args.kwargs["message"])

    def test_failed_delivery_retried(self):
        self.vk.messages.send.side_effect = [RuntimeError(), None]
        self.assertFalse(self.bot.deliver(1, "news", "id", "text"))
        self.assertFalse(self.db.was_delivered(1, "news", "id"))
        self.assertTrue(self.bot.deliver(1, "news", "id", "text"))
        self.assertTrue(self.db.was_delivered(1, "news", "id"))

    def test_preferences_persist(self):
        self.db.add_subscriber(1, 1)
        self.db.toggle(1, "news")
        self.db.add_subscriber(1, 1)
        self.assertEqual(Storage(self.path).preferences(1), (1, 0))
        self.assertFalse(self.db.add_subscriber(1, 2000000001))
        self.assertEqual(self.db.get_subscribers("news"), [])

    def test_source_error_not_no_news(self):
        self.news.fetch_news.side_effect = RuntimeError()
        self.bot.send_news([1], manual=True)
        self.assertIn("Не удалось", self.vk.messages.send.call_args.kwargs["message"])

    def test_alert_status_unknown(self):
        self.governor.fetch_posts.side_effect = RuntimeError()
        self.bot.show_status(1)
        self.assertIn("неизвестен", self.vk.messages.send.call_args.kwargs["message"])
        self.assertNotIn("отбой", self.vk.messages.send.call_args.kwargs["message"])

    def test_no_old_alerts_on_start(self):
        with patch.object(config, "ALERTS_ENABLED", True):
            self.governor.fetch_posts.return_value = [{"date": int(time.time()) - 1}]
            self.bot.process_alerts()
        self.vk.messages.send.assert_not_called()

    def test_no_ocr_auto_relay(self):
        self.db.add_subscriber(1, 1)
        self.db.set_setting("alerts_since", int(time.time()) - 100)
        self.governor.fetch_posts.return_value = [{"date": int(time.time()), "owner_id": -1, "id": 2}]
        self.governor.classify_post.return_value = ("REVIEW", "ocr")
        with patch.object(config, "ALERTS_ENABLED", True), patch.object(config, "ALERT_REVIEW_ENABLED", False):
            self.bot.process_alerts()
        self.vk.messages.send.assert_not_called()


    def test_auto_news_respects_subscription(self):
        for peer in (1, 2):
            self.db.add_subscriber(peer, peer)
        self.db.toggle(2, "news")
        self.bot.process_news()
        self.assertEqual(self.vk.messages.send.call_count, 1)
        self.assertEqual(self.vk.messages.send.call_args.kwargs["peer_id"], 1)

    def test_news_source_diagnostics(self):
        self.news.from_rss.return_value = []
        self.news.from_vk.return_value = [self.item]
        self.bot.test_news(1)
        message = self.vk.messages.send.call_args.kwargs["message"]
        self.assertIn("RSS СевГУ: доступен, свежих записей — 0", message)
        self.assertIn("ВК СевГУ: доступен, свежих записей — 1", message)
        self.assertFalse(self.db.was_delivered(1, "news", "news1"))

    def test_notification_only_to_requester(self):
        self.db.add_subscriber(2, 2)
        self.bot.test_notification(1)
        self.vk.messages.send.assert_called_once()
        self.assertEqual(self.vk.messages.send.call_args.kwargs["peer_id"], 1)
        self.assertIn("ТЕСТ УВЕДОМЛЕНИЯ", self.vk.messages.send.call_args.kwargs["message"])

    def test_text_alert_delivery_once_and_subscriptions(self):
        for peer in (1, 2):
            self.db.add_subscriber(peer, peer)
        self.db.toggle(2, "alerts")
        self.db.set_setting("alerts_since", int(time.time()) - 100)
        self.governor.fetch_posts.return_value = [
            {"date": int(time.time()), "owner_id": -1, "id": 3},
            {"date": int(time.time()) - 700, "owner_id": -1, "id": 2},
            {"date": int(time.time()) + 500, "owner_id": -1, "id": 4}]
        self.governor.classify_post.return_value = ("ALERT", "text")
        with patch.object(config, "ALERTS_ENABLED", True):
            self.bot.process_alerts()
            self.bot.process_alerts()
        self.vk.messages.send.assert_called_once()
        self.assertEqual(self.vk.messages.send.call_args.kwargs["peer_id"], 1)
        self.assertIn("vk.com/wall-1_3", self.vk.messages.send.call_args.kwargs["message"])

    def test_optional_review_is_not_status(self):
        self.db.add_subscriber(1, 1)
        self.db.set_setting("alerts_since", int(time.time()) - 100)
        self.governor.fetch_posts.return_value = [{"date": int(time.time()), "owner_id": -1, "id": 2}]
        self.governor.classify_post.return_value = ("REVIEW", "ocr")
        with patch.object(config, "ALERTS_ENABLED", True), patch.object(config, "ALERT_REVIEW_ENABLED", True):
            self.bot.process_alerts()
            self.bot.process_alerts()
        self.vk.messages.send.assert_called_once()
        self.assertIn("не подтверждение", self.vk.messages.send.call_args.kwargs["message"])


class ParserTests(unittest.TestCase):
    def test_exact_headlines(self):
        self.assertEqual(classify("Внимание всем! Воздушная тревога!"), "ALERT")
        self.assertEqual(classify("Отбой воздушной тревоги!"), "CLEAR")
        for text in ("Вчера была воздушная тревога", "Учебная воздушная тревога", "Внимание всем", "Отбой"):
            self.assertIsNone(classify(text))

    def test_rss_success(self):
        client = Mock()
        entry = dict(title="Новость", description="<b>Текст</b>", link="https://sevsu.ru/1",
                     published_parsed=time.gmtime(time.time()-60))
        parser = SevSUParser("https://sevsu.ru/rss", client, rss_loader=lambda url: [entry])
        self.assertEqual(parser.fetch_news()[0]["description"], "Текст")
        client.wall.get.assert_not_called()

    def test_rss_failure_fallback(self):
        client = Mock()
        client.wall.get.return_value = {"items": [{"id": 12, "owner_id": -42,
            "date": int(time.time())-60, "text": "Новость\nОписание"}]}
        parser = SevSUParser("https://sevsu.ru/rss", client, rss_loader=Mock(side_effect=RuntimeError()))
        self.assertEqual(parser.fetch_news()[0]["source"], "ВК СевГУ")
        client.wall.get.assert_called_once()

    def test_empty_rss_fallback(self):
        client = Mock()
        client.wall.get.return_value = {"items": [{"id": 12, "owner_id": -42,
            "date": int(time.time()) - 60, "text": "Новость из ВК"}]}
        parser = SevSUParser("https://sevsu.ru/rss", client, rss_loader=lambda url: [])
        self.assertEqual(parser.fetch_news()[0]["source"], "ВК СевГУ")

    def test_stale_rss_fallback(self):
        client = Mock()
        client.wall.get.return_value = {"items": [{"id": 12, "owner_id": -42,
            "date": int(time.time()) - 60, "text": "Новость из ВК"}]}
        old = dict(title="Старая", link="https://sevsu.ru/old",
                   published_parsed=time.gmtime(time.time()-10*86400))
        parser = SevSUParser("https://sevsu.ru/rss", client, rss_loader=lambda url: [old])
        self.assertEqual(parser.fetch_news()[0]["source"], "ВК СевГУ")

    def test_multiline_headline_is_review_only(self):
        parser = GovernorParser(Mock(), "test", False)
        self.assertEqual(parser.classify_post({"text": "⚠️ Внимание! Воздушная тревога!\nУчебная проверка"}),
                         ("REVIEW", "headline"))
        self.assertEqual(classify("⚠️ Внимание! Воздушная тревога!"), "ALERT")

    def test_ocr_multiline_is_review_only(self):
        parser = GovernorParser(Mock(), "test", True)
        with patch.object(parser, "image_text", return_value="Внимание!\nВоздушная тревога!\nДополнительный текст"):
            self.assertEqual(parser.classify_post({"text": "", "attachments": [
                {"type": "photo", "photo": {"sizes": [{"width": 100, "url": "https://example.test/a"}]}}]}),
                ("REVIEW", "ocr"))

    def test_both_fail(self):
        client = Mock()
        client.wall.get.side_effect = RuntimeError()
        parser = SevSUParser("https://sevsu.ru/rss", client, rss_loader=Mock(side_effect=RuntimeError()))
        with self.assertRaises(RuntimeError):
            parser.fetch_news()


if __name__ == "__main__":
    unittest.main()
