import sqlite3
from pathlib import Path
from datetime import datetime


def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


class QuestDatabase:
    """SQLite-слой с миграциями, этапами, историей и мягким удалением."""
    SCHEMA_VERSION = 2

    def __init__(self, database_path: Path):
        self.database_path = Path(database_path).resolve()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def connect(self):
        c = sqlite3.connect(self.database_path, timeout=20)
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        c.execute('PRAGMA busy_timeout=20000')
        return c

    def _pre_migration_backup(self):
        if not self.database_path.exists() or self.database_path.stat().st_size == 0:
            return
        backup_dir = self.database_path.parent / 'backups'
        backup_dir.mkdir(exist_ok=True)
        stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        dest = backup_dir / f'quests_{stamp}_pre_migration.db'
        src = sqlite3.connect(str(self.database_path))
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
            if dst.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise RuntimeError('Предмиграционная копия не прошла проверку целостности.')
        finally:
            dst.close(); src.close()

    def initialize(self):
        with self.connect() as c:
            c.execute('PRAGMA journal_mode=WAL')
            c.execute('''CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT)''')
            c.execute('''CREATE TABLE IF NOT EXISTS quests(
                id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
                description TEXT DEFAULT '', status TEXT DEFAULT 'Активен',
                rewards TEXT DEFAULT '', dm_notes TEXT DEFAULT '', updated_at TEXT)''')
            columns = {r['name'] for r in c.execute('PRAGMA table_info(quests)')}
            required = {'id','title','description','status','rewards','dm_notes','updated_at'}
            missing = required - columns
            if missing:
                raise RuntimeError('Неизвестная структура quests: ' + ', '.join(sorted(missing)))
            additions = {
                'category': 'TEXT', 'priority': 'TEXT', 'npc': 'TEXT', 'location': 'TEXT',
                'visible_to_players': 'INTEGER NOT NULL DEFAULT 1', 'created_at': 'TEXT',
                'due_date': 'TEXT', 'deleted_at': 'TEXT'
            }
            if any(name not in columns for name in additions):
                self._pre_migration_backup()
                c.execute('BEGIN IMMEDIATE')
                try:
                    for name, sql_type in additions.items():
                        if name not in columns:
                            c.execute(f'ALTER TABLE quests ADD COLUMN {name} {sql_type}')
                    c.execute("UPDATE quests SET created_at=updated_at WHERE created_at IS NULL AND updated_at IS NOT NULL")
                    c.execute('''CREATE TABLE IF NOT EXISTS quest_stages(
                        id INTEGER PRIMARY KEY AUTOINCREMENT, quest_id INTEGER NOT NULL,
                        title TEXT NOT NULL, is_completed INTEGER NOT NULL DEFAULT 0,
                        position INTEGER NOT NULL DEFAULT 0, created_at TEXT,
                        FOREIGN KEY(quest_id) REFERENCES quests(id) ON DELETE CASCADE)''')
                    c.execute('''CREATE TABLE IF NOT EXISTS quest_history(
                        id INTEGER PRIMARY KEY AUTOINCREMENT, quest_id INTEGER NOT NULL,
                        action TEXT NOT NULL, field_name TEXT, old_value TEXT, new_value TEXT,
                        source TEXT DEFAULT 'GUI', created_at TEXT NOT NULL)''')
                    c.execute('''CREATE TABLE IF NOT EXISTS schema_migrations(
                        version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)''')
                    c.execute('INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(?,?)', (self.SCHEMA_VERSION, now()))
                    c.commit()
                except Exception:
                    c.rollback(); raise
            else:
                c.execute('''CREATE TABLE IF NOT EXISTS quest_stages(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, quest_id INTEGER NOT NULL,
                    title TEXT NOT NULL, is_completed INTEGER NOT NULL DEFAULT 0,
                    position INTEGER NOT NULL DEFAULT 0, created_at TEXT,
                    FOREIGN KEY(quest_id) REFERENCES quests(id) ON DELETE CASCADE)''')
                c.execute('''CREATE TABLE IF NOT EXISTS quest_history(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, quest_id INTEGER NOT NULL,
                    action TEXT NOT NULL, field_name TEXT, old_value TEXT, new_value TEXT,
                    source TEXT DEFAULT 'GUI', created_at TEXT NOT NULL)''')
                c.execute('''CREATE TABLE IF NOT EXISTS schema_migrations(
                    version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)''')
                c.execute('INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(?,?)', (self.SCHEMA_VERSION, now()))

    def integrity_check(self):
        with self.connect() as c:
            result = c.execute('PRAGMA integrity_check').fetchone()[0]
        if result != 'ok': raise RuntimeError(f'Проверка SQLite не пройдена: {result}')
        return result

    def _history(self, c, quest_id, action, field=None, old=None, new=None, source='GUI'):
        c.execute('INSERT INTO quest_history(quest_id,action,field_name,old_value,new_value,source,created_at) VALUES(?,?,?,?,?,?,?)',
                  (int(quest_id), action, field, old, new, source, now()))

    def get_all_quests(self, include_deleted=False):
        with self.connect() as c:
            sql = 'SELECT * FROM quests' + ('' if include_deleted else ' WHERE deleted_at IS NULL') + ' ORDER BY id DESC'
            return [dict(r) for r in c.execute(sql).fetchall()]

    def get_quest(self, quest_id, include_deleted=False):
        with self.connect() as c:
            sql = 'SELECT * FROM quests WHERE id=?' + ('' if include_deleted else ' AND deleted_at IS NULL')
            r = c.execute(sql, (int(quest_id),)).fetchone()
            return dict(r) if r else None

    def search_quests(self, query='', status='Все'):
        quests = self.get_all_quests()
        if status and status != 'Все':
            quests = [q for q in quests if (q.get('status') in ('Выполнен','Выполнено') if status == 'Выполнен' else q.get('status') == status)]
        needle = (query or '').strip().casefold()
        if needle:
            quests = [q for q in quests if needle in ' '.join(str(q.get(k) or '') for k in ('title','description','rewards','dm_notes','npc','location')).casefold()]
        return quests

    def save_quest(self, title, description='', status='Активен', rewards='', dm_notes='', quest_id=None, **extra):
        title = (title or '').strip()
        if not title: raise ValueError('Название квеста не может быть пустым.')
        allowed = {'Активен','Выполнен','Выполнено','Провален','Заброшен','Скрыт'}
        if status not in allowed: raise ValueError('Неизвестный статус квеста.')
        fields = ['title','description','status','rewards','dm_notes','updated_at','category','priority','npc','location','visible_to_players','due_date']
        values = [title, description or '', status, rewards or '', dm_notes or '', now(), extra.get('category'), extra.get('priority'), extra.get('npc'), extra.get('location'), int(extra.get('visible_to_players', 1)), extra.get('due_date')]
        with self.connect() as c:
            if quest_id is None:
                fields.append('created_at'); values.append(now())
                marks = ','.join('?' for _ in fields)
                cur = c.execute(f"INSERT INTO quests({','.join(fields)}) VALUES({marks})", values)
                qid = cur.lastrowid
                self._history(c, qid, 'Создан квест', source=extra.get('source','GUI'))
                return qid
            old = c.execute('SELECT * FROM quests WHERE id=? AND deleted_at IS NULL', (int(quest_id),)).fetchone()
            if not old: raise LookupError(f'Квест #{quest_id} не найден.')
            for key, value in zip(fields, values):
                previous = old[key] if key in old.keys() else None
                if str(previous or '') != str(value or ''):
                    self._history(c, quest_id, 'Изменено поле', key, str(previous or ''), str(value or ''), extra.get('source','GUI'))
            c.execute('UPDATE quests SET ' + ','.join(f'{f}=?' for f in fields) + ' WHERE id=?', values + [int(quest_id)])
            return int(quest_id)

    def delete_quest(self, quest_id, source='GUI'):
        with self.connect() as c:
            cur = c.execute('UPDATE quests SET deleted_at=?,updated_at=? WHERE id=? AND deleted_at IS NULL', (now(),now(),int(quest_id)))
            if cur.rowcount: self._history(c, quest_id, 'Перемещён в корзину', source=source)
            return cur.rowcount > 0

    def get_trash(self):
        with self.connect() as c:
            return [dict(r) for r in c.execute('SELECT * FROM quests WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC')]

    def restore_quest(self, quest_id):
        with self.connect() as c:
            cur = c.execute('UPDATE quests SET deleted_at=NULL,updated_at=? WHERE id=? AND deleted_at IS NOT NULL', (now(),int(quest_id)))
            if cur.rowcount: self._history(c, quest_id, 'Восстановлен из корзины')
            return bool(cur.rowcount)

    def permanently_delete_quest(self, quest_id):
        with self.connect() as c:
            row = c.execute('SELECT title FROM quests WHERE id=? AND deleted_at IS NOT NULL', (int(quest_id),)).fetchone()
            if not row: return False
            self._history(c, quest_id, 'Удалён окончательно', 'title', row['title'], None)
            c.execute('DELETE FROM quest_stages WHERE quest_id=?', (int(quest_id),))
            return c.execute('DELETE FROM quests WHERE id=? AND deleted_at IS NOT NULL', (int(quest_id),)).rowcount > 0

    def empty_trash(self):
        with self.connect() as c:
            rows = c.execute('SELECT id,title FROM quests WHERE deleted_at IS NOT NULL').fetchall()
            ids = [r['id'] for r in rows]
            for row in rows:
                self._history(c, row['id'], 'Удалён окончательно', 'title', row['title'], None)
            c.executemany('DELETE FROM quest_stages WHERE quest_id=?', [(i,) for i in ids])
            c.executemany('DELETE FROM quests WHERE id=?', [(i,) for i in ids])
            return len(ids)

    def add_stage(self, quest_id, title):
        title = (title or '').strip()
        if not title: raise ValueError('Название этапа не может быть пустым.')
        with self.connect() as c:
            pos = c.execute('SELECT COALESCE(MAX(position),-1)+1 FROM quest_stages WHERE quest_id=?', (int(quest_id),)).fetchone()[0]
            cur = c.execute('INSERT INTO quest_stages(quest_id,title,position,created_at) VALUES(?,?,?,?)', (int(quest_id),title,pos,now()))
            self._history(c, quest_id, 'Добавлен этап', 'stage', None, title)
            return cur.lastrowid

    def get_stages(self, quest_id):
        with self.connect() as c:
            return [dict(r) for r in c.execute('SELECT * FROM quest_stages WHERE quest_id=? ORDER BY position,id', (int(quest_id),))]

    def set_stage_completed(self, stage_id, completed):
        with self.connect() as c:
            r = c.execute('SELECT quest_id,title,is_completed FROM quest_stages WHERE id=?', (int(stage_id),)).fetchone()
            if not r: return False
            c.execute('UPDATE quest_stages SET is_completed=? WHERE id=?', (int(bool(completed)),int(stage_id)))
            self._history(c, r['quest_id'], 'Изменён статус этапа', r['title'], str(r['is_completed']), str(int(bool(completed))))
            return True

    def delete_stage(self, stage_id):
        with self.connect() as c:
            r = c.execute('SELECT quest_id,title FROM quest_stages WHERE id=?', (int(stage_id),)).fetchone()
            if not r: return False
            c.execute('DELETE FROM quest_stages WHERE id=?', (int(stage_id),))
            self._history(c, r['quest_id'], 'Удалён этап', 'stage', r['title'], None)
            return True

    def move_stage(self, stage_id, direction):
        with self.connect() as c:
            rows = c.execute('SELECT id,position FROM quest_stages WHERE quest_id=(SELECT quest_id FROM quest_stages WHERE id=?) ORDER BY position,id', (int(stage_id),)).fetchall()
            ids = [r['id'] for r in rows]
            i = ids.index(int(stage_id)); j = i + (-1 if direction < 0 else 1)
            if j < 0 or j >= len(ids): return False
            a,b = rows[i],rows[j]
            c.execute('UPDATE quest_stages SET position=? WHERE id=?', (b['position'],a['id']))
            c.execute('UPDATE quest_stages SET position=? WHERE id=?', (a['position'],b['id']))
            return True

    def get_history(self, quest_id=None, limit=300):
        with self.connect() as c:
            if quest_id is None:
                rows = c.execute('SELECT * FROM quest_history ORDER BY id DESC LIMIT ?', (int(limit),)).fetchall()
            else:
                rows = c.execute('SELECT * FROM quest_history WHERE quest_id=? ORDER BY id DESC LIMIT ?', (int(quest_id),int(limit))).fetchall()
            return [dict(r) for r in rows]

    def get_setting(self, key, default=None):
        with self.connect() as c:
            r = c.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
            return r['value'] if r else default

    def set_setting(self, key, value):
        with self.connect() as c:
            c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key,str(value)))
