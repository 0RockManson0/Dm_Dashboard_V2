import sys
import types as pytypes
import unittest
from pathlib import Path

# Позволяет тестировать форматирование без обращения к Telegram API.
fake_telebot = pytypes.ModuleType("telebot")
fake_telebot.TeleBot = lambda *args, **kwargs: object()
fake_types = pytypes.SimpleNamespace(InlineKeyboardMarkup=object, InlineKeyboardButton=object)
fake_telebot.types = fake_types
sys.modules.setdefault("telebot", fake_telebot)

from telegram_service import TelegramService


class TelegramFormattingTests(unittest.TestCase):
    def test_snapshot_is_fantasy_styled_and_does_not_expose_hidden_quests(self):
        service = TelegramService("123:fake", -100123)
        snapshot = service._format_snapshot([
            {"id": 4, "title": "Башня", "description": "Найти мага", "status": "Активен", "rewards": "Золото"},
            {"id": 5, "title": "Тайна мастера", "description": "Секрет", "status": "Скрыт", "rewards": ""},
        ])
        self.assertIn("ЛЕТОПИСЬ ПРИКЛЮЧЕНИЙ", snapshot)
        self.assertIn("Башня", snapshot)
        self.assertNotIn("Тайна мастера", snapshot)
        self.assertNotIn("Секрет", snapshot)
        self.assertIn("Всего открытых записей: 1", snapshot)


class FakeTelegramError(Exception):
    def __init__(self, description):
        super().__init__(description)
        self.result_json = {"ok": False, "error_code": 400, "description": description}


class FakeDatabase:
    def __init__(self, message_id="42"):
        self.settings = {"snapshot_msg_id": message_id}

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value


class FakeBot:
    def __init__(self, edit_error=None):
        self.edit_error = edit_error
        self.edits = 0
        self.sends = 0
        self.pins = []

    def edit_message_text(self, **kwargs):
        self.edits += 1
        if self.edit_error:
            raise self.edit_error
        return object()

    def send_message(self, *args, **kwargs):
        self.sends += 1
        return pytypes.SimpleNamespace(message_id=99)

    def pin_chat_message(self, chat_id, message_id, **kwargs):
        self.pins.append(message_id)


def make_snapshot_service(bot, database):
    service = TelegramService.__new__(TelegramService)
    service.chat_id = -100123
    service.database = database
    service.bot = bot
    service._snapshot_lock = __import__("threading").Lock()
    service._status = lambda _text: None
    service._get_quests = lambda: []
    service._format_snapshot = lambda _quests: "<b>Летопись</b>"
    service._visible = lambda _quest: True
    return service


class TelegramSnapshotSafetyTests(unittest.TestCase):
    def test_not_modified_does_not_create_duplicate(self):
        bot = FakeBot(FakeTelegramError("Bad Request: message is not modified"))
        db = FakeDatabase("42")
        service = make_snapshot_service(bot, db)

        self.assertIsNone(service.send_snapshot())
        self.assertEqual(bot.sends, 0)
        self.assertEqual(bot.pins, [42])
        self.assertEqual(db.get_setting("snapshot_msg_id"), "42")

    def test_transient_or_permission_error_does_not_create_duplicate(self):
        bot = FakeBot(FakeTelegramError("Forbidden: bot was blocked by the user"))
        db = FakeDatabase("42")
        service = make_snapshot_service(bot, db)

        with self.assertRaisesRegex(RuntimeError, "Старое сообщение сохранено"):
            service.send_snapshot()
        self.assertEqual(bot.sends, 0)
        self.assertEqual(db.get_setting("snapshot_msg_id"), "42")

    def test_missing_old_message_creates_replacement_and_saves_new_id(self):
        bot = FakeBot(FakeTelegramError("Bad Request: message to edit not found"))
        db = FakeDatabase("42")
        service = make_snapshot_service(bot, db)

        result = service.send_snapshot()
        self.assertEqual(result.message_id, 99)
        self.assertEqual(bot.sends, 1)
        self.assertEqual(bot.pins, [99])
        self.assertEqual(db.get_setting("snapshot_msg_id"), "99")


if __name__ == "__main__":
    unittest.main()
