import sqlite3
from datetime import datetime
from pathlib import Path


class BackupManager:
    """Создаёт согласованные резервные копии SQLite через backup API."""

    def __init__(self, backup_dir: Path, keep=20):
        self.backup_dir = Path(backup_dir)
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.keep = max(1, int(keep))

    def create_backup(self, database_path: Path, label="manual") -> Path:
        source_path = Path(database_path)
        if not source_path.exists():
            raise FileNotFoundError(f"База не найдена: {source_path}")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_label = "".join(ch for ch in label if ch.isalnum() or ch in "-_ ").strip().replace(" ", "_") or "backup"
        destination = self.backup_dir / f"quests_{stamp}_{safe_label}.db"
        source = sqlite3.connect(str(source_path), timeout=20)
        target = sqlite3.connect(str(destination))
        try:
            source.backup(target)
            check = target.execute("PRAGMA integrity_check").fetchone()[0]
            if check != "ok":
                raise RuntimeError(f"Резервная копия повреждена: {check}")
        finally:
            target.close()
            source.close()
        self._prune()
        return destination

    def _prune(self):
        backups = sorted(self.backup_dir.glob("quests_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in backups[self.keep:]:
            try:
                old.unlink()
            except OSError:
                pass

    def list_backups(self):
        return sorted(self.backup_dir.glob('quests_*.db'), key=lambda p: p.stat().st_mtime, reverse=True)

    def restore_backup(self, backup_path: Path, database_path: Path):
        backup_path, database_path = Path(backup_path), Path(database_path)
        check = sqlite3.connect(str(backup_path))
        try:
            result = check.execute('PRAGMA integrity_check').fetchone()[0]
            if result != 'ok':
                raise RuntimeError(f'Выбранная копия повреждена: {result}')
        finally:
            check.close()
        self.create_backup(database_path, 'before_restore')
        source = sqlite3.connect(str(backup_path))
        target = sqlite3.connect(str(database_path))
        try:
            source.backup(target)
            result = target.execute('PRAGMA integrity_check').fetchone()[0]
            if result != 'ok':
                raise RuntimeError(f'Восстановленная база не прошла проверку: {result}')
        finally:
            target.close(); source.close()
