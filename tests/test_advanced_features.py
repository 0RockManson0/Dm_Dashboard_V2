import tempfile
import unittest
from pathlib import Path

from database import QuestDatabase
from services.backup_manager import BackupManager


class AdvancedFeatureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = QuestDatabase(self.root / 'quests.db')
        self.quest_id = self.db.save_quest('Проверочный квест', 'Описание', rewards='Золото')

    def tearDown(self):
        self.temp.cleanup()

    def test_stages_progress_and_history(self):
        first = self.db.add_stage(self.quest_id, 'Найти след')
        self.db.add_stage(self.quest_id, 'Победить врага')
        self.db.set_stage_completed(first, True)
        stages = self.db.get_stages(self.quest_id)
        self.assertEqual(len(stages), 2)
        self.assertEqual(sum(x['is_completed'] for x in stages), 1)
        # Завершение этапов не должно автоматически менять статус самого квеста.
        self.assertEqual(self.db.get_quest(self.quest_id)['status'], 'Активен')
        self.assertGreaterEqual(len(self.db.get_history(self.quest_id)), 4)

    def test_trash_restore_keeps_stages_and_history(self):
        self.db.add_stage(self.quest_id, 'Первый этап')
        self.assertTrue(self.db.delete_quest(self.quest_id))
        self.assertIsNone(self.db.get_quest(self.quest_id))
        self.assertEqual(len(self.db.get_trash()), 1)
        self.assertTrue(self.db.restore_quest(self.quest_id))
        self.assertEqual(len(self.db.get_stages(self.quest_id)), 1)
        self.assertTrue(any(x['action'] == 'Перемещён в корзину' for x in self.db.get_history(self.quest_id)))

    def test_backup_restore_and_integrity(self):
        manager = BackupManager(self.root / 'backups')
        backup = manager.create_backup(self.db.database_path)
        self.db.save_quest('Второй квест')
        manager.restore_backup(backup, self.db.database_path)
        restored = QuestDatabase(self.db.database_path)
        self.assertEqual(len(restored.get_all_quests()), 1)
        self.assertEqual(restored.integrity_check(), 'ok')

    def test_story_links_outcomes_and_journal(self):
        second_id = self.db.save_quest('Продолжение приключения')
        link_id = self.db.add_quest_link(self.quest_id, second_id, 'Открывает', 'После находки открывается новый сюжет.')
        self.assertEqual(self.db.get_quest_links(self.quest_id)[0]['linked_title'], 'Продолжение приключения')
        self.assertEqual(self.db.get_links_to_quest(second_id)[0]['source_title'], 'Проверочный квест')
        self.assertTrue(self.db.delete_quest_link(link_id))
        with self.assertRaises(ValueError):
            self.db.add_quest_link(self.quest_id, self.quest_id)

        outcome_id = self.db.add_quest_outcome(self.quest_id, 'Провал', 'Механизм пробуждается',
                                               'Шахта рушится.', 'Поселение остаётся без руды.')
        self.assertEqual(self.db.get_quest_outcomes(self.quest_id)[0]['outcome_type'], 'Провал')
        self.assertTrue(self.db.delete_quest_outcome(outcome_id))

        entry_id = self.db.add_quest_journal_entry(self.quest_id, 'Игроки решили сохранить шахту.',
                                                   'Решение игроков', visible_to_players=True)
        self.assertEqual(len(self.db.get_quest_journal(self.quest_id)), 1)
        self.assertEqual(len(self.db.get_quest_journal(self.quest_id, include_hidden=False)), 1)
        self.db.add_quest_journal_entry(self.quest_id, 'Секрет мастера', 'Заметка мастера')
        self.assertEqual(len(self.db.get_quest_journal(self.quest_id, include_hidden=False)), 1)
        self.assertTrue(self.db.delete_quest_journal_entry(entry_id))
        self.assertEqual(self.db.integrity_check(), 'ok')

    def test_visibility_and_old_status_values_are_preserved(self):
        self.db.save_quest('Старый статус', status='Выполнено')
        self.db.save_quest('Скрытый', visible_to_players=0)
        quests = self.db.get_all_quests()
        self.assertIn('Выполнено', [q['status'] for q in quests])
        hidden = next(q for q in quests if q['title'] == 'Скрытый')
        self.assertEqual(hidden['visible_to_players'], 0)


if __name__ == '__main__':
    unittest.main()
