import sqlite3
import tempfile
import threading
import unittest
import sys
import types as pytypes
from pathlib import Path
from types import SimpleNamespace

# Тесты snapshot не обращаются к сети и могут выполняться без установленного pyTelegramBotAPI.
fake_telebot = pytypes.ModuleType("telebot")
fake_telebot.TeleBot = lambda *args, **kwargs: object()
fake_telebot.types = pytypes.SimpleNamespace()
sys.modules.setdefault("telebot", fake_telebot)

from database import QuestDatabase
from services.backup_manager import BackupManager
from telegram_service import TelegramService


class FakeDatabase:
    def __init__(self, snapshot_id="42"):
        self.snapshot_id = snapshot_id

    def get_setting(self, key, default=None):
        return self.snapshot_id if key == "snapshot_msg_id" else default

    def set_setting(self, key, value):
        if key == "snapshot_msg_id":
            self.snapshot_id = value


class TelegramApiError(Exception):
    def __init__(self, description):
        super().__init__(description)
        self.result_json = {"description": description}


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
        return SimpleNamespace(message_id=kwargs["message_id"])

    def send_message(self, *args, **kwargs):
        self.sends += 1
        return SimpleNamespace(message_id=88)

    def pin_chat_message(self, chat_id, message_id, **kwargs):
        self.pins.append((chat_id, message_id))


class TelegramSnapshotRegressionTests(unittest.TestCase):
    def make_service(self, bot, database=None):
        service = TelegramService.__new__(TelegramService)
        service.chat_id = -100123
        service.database = database or FakeDatabase()
        service.bot = bot
        service._snapshot_lock = threading.Lock()
        service.on_status = None
        return service

    def test_temporary_edit_error_does_not_create_duplicate(self):
        db = FakeDatabase("42")
        bot = FakeBot(TelegramApiError("Bad Gateway: temporary network error"))
        service = self.make_service(bot, db)
        with self.assertRaises(RuntimeError):
            service.send_snapshot(quests=[])
        self.assertEqual(bot.sends, 0)
        self.assertEqual(db.snapshot_id, "42")

    def test_message_not_modified_repins_without_sending(self):
        db = FakeDatabase("42")
        bot = FakeBot(TelegramApiError("Bad Request: message is not modified"))
        service = self.make_service(bot, db)
        self.assertIsNone(service.send_snapshot(quests=[]))
        self.assertEqual(bot.sends, 0)
        self.assertEqual(bot.pins, [(-100123, 42)])
        self.assertEqual(db.snapshot_id, "42")

    def test_missing_old_message_creates_one_replacement(self):
        db = FakeDatabase("42")
        bot = FakeBot(TelegramApiError("Bad Request: message to edit not found"))
        service = self.make_service(bot, db)
        message = service.send_snapshot(quests=[])
        self.assertEqual(message.message_id, 88)
        self.assertEqual(bot.sends, 1)
        self.assertEqual(db.snapshot_id, "88")
        self.assertEqual(bot.pins, [(-100123, 88)])

    def test_corrupt_saved_message_id_fails_safely(self):
        db = FakeDatabase("not-a-number")
        bot = FakeBot()
        service = self.make_service(bot, db)
        with self.assertRaises(RuntimeError):
            service.send_snapshot(quests=[])
        self.assertEqual(bot.sends, 0)


class DatabaseConnectionRegressionTests(unittest.TestCase):
    def test_context_manager_closes_sqlite_connection(self):
        with tempfile.TemporaryDirectory() as temp:
            db = QuestDatabase(Path(temp) / "quests.db")
            connection = db.connect()
            with connection as active:
                active.execute("SELECT 1").fetchone()
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")


class BackupRegressionTests(unittest.TestCase):
    def test_backup_names_do_not_collide_and_restore_is_valid(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            db = QuestDatabase(root / "quests.db")
            db.save_quest("Первый квест")
            manager = BackupManager(root / "backups")
            first = manager.create_backup(db.database_path, "manual")
            second = manager.create_backup(db.database_path, "manual")
            self.assertNotEqual(first.name, second.name)
            db.save_quest("Второй квест")
            manager.restore_backup(first, db.database_path)
            restored = QuestDatabase(db.database_path)
            self.assertEqual([q["title"] for q in restored.get_all_quests()], ["Первый квест"])
            self.assertEqual(restored.integrity_check(), "ok")

    def test_invalid_backup_does_not_replace_current_database(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            db = QuestDatabase(root / "quests.db")
            db.save_quest("Сохранить меня")
            bad_backup = root / "broken.db"
            bad_backup.write_bytes(b"not a sqlite database")
            manager = BackupManager(root / "backups")
            with self.assertRaises(sqlite3.DatabaseError):
                manager.restore_backup(bad_backup, db.database_path)
            self.assertEqual(db.get_all_quests()[0]["title"], "Сохранить меня")


if __name__ == "__main__":
    unittest.main()
