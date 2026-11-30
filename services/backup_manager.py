import sqlite3
import os
import tempfile
from datetime import datetime
from pathlib import Path


class BackupManager:
    """Создаёт и проверяет резервные копии SQLite; восстановление выполняет через временный файл."""

    def __init__(self, backup_dir: Path, keep=20):
        self.backup_dir = Path(backup_dir)
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.keep = max(1, int(keep))

    @staticmethod
    def _check_database(path: Path):
        if not path.is_file():
            raise FileNotFoundError(f"Файл базы данных не найден: {path}")
        connection = sqlite3.connect(str(path), timeout=20)
        try:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise RuntimeError(f"Проверка целостности SQLite не пройдена: {integrity}")
            foreign_key_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
            if foreign_key_errors:
                raise RuntimeError(
                    f"В базе обнаружены нарушения внешних ключей: {len(foreign_key_errors)}"
                )
        finally:
            connection.close()

    def create_backup(self, database_path: Path, label="manual") -> Path:
        source_path = Path(database_path).resolve()
        if not source_path.is_file():
            raise FileNotFoundError(f"База не найдена: {source_path}")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        safe_label = "".join(
            ch for ch in str(label) if ch.isalnum() or ch in "-_ "
        ).strip().replace(" ", "_") or "backup"
        destination = self.backup_dir / f"quests_{stamp}_{safe_label}.db"
        fd, temp_name = tempfile.mkstemp(
            prefix=".questbook_backup_", suffix=".tmp", dir=self.backup_dir
        )
        os.close(fd)
        temp_path = Path(temp_name)
        source = target = None
        try:
            source = sqlite3.connect(str(source_path), timeout=20)
            target = sqlite3.connect(str(temp_path), timeout=20)
            source.backup(target)
            result = target.execute("PRAGMA integrity_check").fetchone()[0]
            if result != "ok":
                raise RuntimeError(f"Резервная копия повреждена: {result}")
            if target.execute("PRAGMA foreign_key_check").fetchall():
                raise RuntimeError("В резервной копии обнаружены нарушения внешних ключей.")
            target.close()
            target = None
            source.close()
            source = None
            os.replace(temp_path, destination)
        except Exception:
            if destination.exists() and not temp_path.exists():
                # Не удаляем предыдущие копии; только временный артефакт этого запуска.
                pass
            raise
        finally:
            if target is not None:
                target.close()
            if source is not None:
                source.close()
            temp_path.unlink(missing_ok=True)
        self._prune()
        return destination

    def _prune(self):
        backups = sorted(
            self.backup_dir.glob("quests_*.db"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        for old in backups[self.keep:]:
            try:
                old.unlink()
            except OSError:
                # Ошибка очистки не должна отменять создание новой копии.
                pass

    def list_backups(self):
        return sorted(
            self.backup_dir.glob("quests_*.db"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )

    def restore_backup(self, backup_path: Path, database_path: Path):
        backup_path = Path(backup_path).resolve()
        database_path = Path(database_path).resolve()
        if backup_path == database_path:
            raise ValueError("Нельзя восстановить базу из неё самой.")
        self._check_database(backup_path)
        if not database_path.parent.exists():
            database_path.parent.mkdir(parents=True, exist_ok=True)

        # Перед восстановлением сохраняем текущее состояние, если база существует.
        if database_path.exists():
            self.create_backup(database_path, "before_restore")

        fd, temp_name = tempfile.mkstemp(
            prefix=f".{database_path.stem}_restore_",
            suffix=".tmp",
            dir=database_path.parent,
        )
        os.close(fd)
        temp_path = Path(temp_name)
        source = target = None
        try:
            source = sqlite3.connect(str(backup_path), timeout=20)
            target = sqlite3.connect(str(temp_path), timeout=20)
            source.backup(target)
            integrity = target.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise RuntimeError(f"Восстановленная база не прошла проверку: {integrity}")
            if target.execute("PRAGMA foreign_key_check").fetchall():
                raise RuntimeError("В восстановленной базе нарушены внешние ключи.")
            # Гарантируем, что результат переносится одним файлом, без временного WAL.
            target.execute("PRAGMA journal_mode=DELETE")
            target.close()
            target = None
            source.close()
            source = None

            # Сбрасываем WAL действующей базы до замены файла.
            if database_path.exists():
                current = sqlite3.connect(str(database_path), timeout=20)
                try:
                    current.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                finally:
                    current.close()
            os.replace(temp_path, database_path)
            # Удаляем только устаревшие sidecar-файлы после закрытия соединений.
            Path(str(database_path) + "-wal").unlink(missing_ok=True)
            Path(str(database_path) + "-shm").unlink(missing_ok=True)
            self._check_database(database_path)
            return database_path
        finally:
            if target is not None:
                target.close()
            if source is not None:
                source.close()
            temp_path.unlink(missing_ok=True)
