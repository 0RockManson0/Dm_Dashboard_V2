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


if __name__ == "__main__":
    unittest.main()
