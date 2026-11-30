import sqlite3
import tempfile
import unittest
from pathlib import Path

from database import QuestDatabase
from services.backup_manager import BackupManager


class DatabaseCompatibilityTests(unittest.TestCase):
    def test_opens_legacy_schema_without_losing_rows_or_ids(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "legacy.db"
            connection = sqlite3.connect(path)
            connection.executescript("""
                CREATE TABLE quests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    description TEXT,
                    status TEXT DEFAULT 'Активен',
                    rewards TEXT,
                    dm_notes TEXT,
                    updated_at TEXT
                );
                CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
                INSERT INTO quests VALUES (3, 'Старый квест', 'Описание', 'Выполнено', 'Золото', '', '2026-11-06');
                INSERT INTO settings VALUES ('snapshot_msg_id', '38');
            """)
            connection.commit()
            connection.close()
            db = QuestDatabase(path)
            self.assertEqual(db.integrity_check(), "ok")
            self.assertEqual(db.get_quest(3)["title"], "Старый квест")
            self.assertEqual(db.get_quest(3)["status"], "Выполнено")
            self.assertEqual(db.get_setting("snapshot_msg_id"), "38")
            self.assertTrue(list((Path(temp) / "backups").glob("*pre_migration*.db")))
            self.assertEqual(db.integrity_check(), "ok")

    def test_search_and_status_alias(self):
        with tempfile.TemporaryDirectory() as temp:
            db = QuestDatabase(Path(temp) / "quests.db")
            db.save_quest("Письмо", "Старое письмо", "Выполнено")
            self.assertEqual(len(db.search_quests("письмо", "Выполнен")), 1)

    def test_backup_is_valid(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            db = QuestDatabase(root / "quests.db")
            db.save_quest("Тест")
            backup = BackupManager(root / "backups").create_backup(db.database_path)
            connection = sqlite3.connect(backup)
            try:
                check = connection.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                connection.close()
            self.assertEqual(check, "ok")


if __name__ == "__main__":
    unittest.main()
