import aiosqlite
from config import DB_NAME

class Database:
    @staticmethod
    async def _ensure_column(db, table_name, column_name, sql_definition):
        async with db.execute(f"PRAGMA table_info({table_name})") as c:
            cols = {row[1] for row in await c.fetchall()}
        if column_name not in cols:
            await db.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {sql_definition}")

    @staticmethod
    async def init():
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            await db.execute("PRAGMA journal_mode=WAL;")
            
            await db.execute("""
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, chat_id INTEGER, 
                    remind_text TEXT, remind_time TEXT, recurrence TEXT DEFAULT NULL, status TEXT DEFAULT 'pending',
                    last_spam_sent_at TEXT DEFAULT NULL
                )""")
            await Database._ensure_column(db, "reminders", "chat_id", "INTEGER")
            await Database._ensure_column(db, "reminders", "recurrence", "TEXT DEFAULT NULL")
            await Database._ensure_column(db, "reminders", "status", "TEXT DEFAULT 'pending'")
            await Database._ensure_column(db, "reminders", "last_spam_sent_at", "TEXT DEFAULT NULL")
            
            # Оновлена структура користувача
            await db.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY, 
                    is_toxic BOOLEAN DEFAULT 0, 
                    spam_mode BOOLEAN DEFAULT 0,
                    lat REAL DEFAULT NULL, 
                    lon REAL DEFAULT NULL, 
                    memory_json TEXT DEFAULT '[]',
                    language TEXT DEFAULT 'uk',
                    morning_briefing BOOLEAN DEFAULT 1,
                    is_banned BOOLEAN DEFAULT 0,
                    show_done_plans BOOLEAN DEFAULT 1,
                    history_days INTEGER DEFAULT 1
                )""")
            await Database._ensure_column(db, "users", "spam_mode", "BOOLEAN DEFAULT 0")
            await Database._ensure_column(db, "users", "lat", "REAL DEFAULT NULL")
            await Database._ensure_column(db, "users", "lon", "REAL DEFAULT NULL")
            await Database._ensure_column(db, "users", "memory_json", "TEXT DEFAULT '[]'")
            await Database._ensure_column(db, "users", "language", "TEXT DEFAULT 'uk'")
            await Database._ensure_column(db, "users", "morning_briefing", "BOOLEAN DEFAULT 1")
            await Database._ensure_column(db, "users", "is_banned", "BOOLEAN DEFAULT 0")
            await Database._ensure_column(db, "users", "show_done_plans", "BOOLEAN DEFAULT 1")
            await Database._ensure_column(db, "users", "history_days", "INTEGER DEFAULT 1")
                
            await db.execute("""
                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, content TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )""")
            
            await db.execute("""
                CREATE TABLE IF NOT EXISTS context (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, role TEXT, content TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )""")

            await db.execute("CREATE INDEX IF NOT EXISTS idx_reminders_status_time ON reminders(status, remind_time)")
            await db.execute("CREATE INDEX IF NOT EXISTS idx_reminders_user_status_time ON reminders(user_id, status, remind_time)")
            await db.execute("CREATE INDEX IF NOT EXISTS idx_notes_user_id ON notes(user_id)")
            await db.commit()

    @staticmethod
    async def get_user(user_id):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            # Створюємо користувача, якщо немає (default language='uk', morning=1)
            await db.execute("INSERT OR IGNORE INTO users (user_id, language, morning_briefing) VALUES (?, 'uk', 1)", (user_id,))
            await db.commit()
            
            # Вибираємо всі поля в чіткому порядку
            query = """SELECT is_toxic, lat, lon, memory_json, spam_mode, language, morning_briefing, is_banned, show_done_plans, history_days 
                       FROM users WHERE user_id=?"""
            async with db.execute(query, (user_id,)) as c:
                return await c.fetchone()
                # Індекси:
                # 0: is_toxic
                # 1: lat
                # 2: lon
                # 3: memory_json (unused legacy)
                # 4: spam_mode
                # 5: language
                # 6: morning_briefing
                # 7: is_banned
                # 8: show_done_plans
                # 9: history_days

    @staticmethod
    async def update_user(user_id, **kwargs):
        set_clause = ", ".join([f"{k}=?" for k in kwargs.keys()])
        values = list(kwargs.values()) + [user_id]
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            await db.execute(f"UPDATE users SET {set_clause} WHERE user_id=?", values)
            await db.commit()

    @staticmethod
    async def add_reminder(user_id, chat_id, text, time, recurrence, status="pending"):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            cursor = await db.execute(
                "INSERT INTO reminders (user_id, chat_id, remind_text, remind_time, recurrence, status) VALUES (?,?,?,?,?,?)",
                (user_id, chat_id, text, time, recurrence, status),
            )
            await db.commit()
            return cursor.lastrowid

    @staticmethod
    async def add_note(user_id, content):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            await db.execute("INSERT INTO notes (user_id, content) VALUES (?,?)", (user_id, content))
            await db.commit()

    @staticmethod
    async def search_notes(user_id, query):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            sql = "SELECT content, created_at FROM notes WHERE user_id = ? AND content LIKE ? ORDER BY id DESC LIMIT 10"
            async with db.execute(sql, (user_id, f"%{query}%")) as c:
                return await c.fetchall()

    @staticmethod
    async def get_recent_notes(user_id, limit=5):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            async with db.execute("SELECT content FROM notes WHERE user_id=? ORDER BY id DESC LIMIT ?", (user_id, limit)) as c:
                return [row[0] for row in await c.fetchall()]

    @staticmethod
    async def get_notes(user_id, limit=10, offset=0):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            sql = "SELECT id, content, created_at FROM notes WHERE user_id=? ORDER BY id DESC LIMIT ? OFFSET ?"
            async with db.execute(sql, (user_id, limit, offset)) as c:
                return await c.fetchall()

    @staticmethod
    async def get_note_by_id(user_id, note_id):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            sql = "SELECT id, content, created_at FROM notes WHERE user_id=? AND id=?"
            async with db.execute(sql, (user_id, note_id)) as c:
                return await c.fetchone()

    @staticmethod
    async def update_note(note_id, user_id, content):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            await db.execute("UPDATE notes SET content=? WHERE id=? AND user_id=?", (content, note_id, user_id))
            await db.commit()

    @staticmethod
    async def delete_note(note_id, user_id):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            await db.execute("DELETE FROM notes WHERE id=? AND user_id=?", (note_id, user_id))
            await db.commit()

    @staticmethod
    async def add_to_context(user_id, role, content):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            await db.execute("INSERT INTO context (user_id, role, content) VALUES (?,?,?)", (user_id, role, content))
            await db.execute("DELETE FROM context WHERE id NOT IN (SELECT id FROM context WHERE user_id=? ORDER BY id DESC LIMIT 20) AND user_id=?", (user_id, user_id))
            await db.commit()

    @staticmethod
    async def get_context(user_id, limit=6):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            async with db.execute("SELECT role, content FROM context WHERE user_id=? ORDER BY id DESC LIMIT ?", (user_id, limit)) as c:
                return [{"role": r[0], "content": r[1]} for r in reversed(await c.fetchall())]

    @staticmethod
    async def get_active_reminders(user_id):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            query = "SELECT id, remind_time, remind_text FROM reminders WHERE user_id=? AND status IN ('pending','spamming','awaiting_confirm') ORDER BY remind_time ASC"
            async with db.execute(query, (user_id,)) as c:
                return await c.fetchall()

    @staticmethod
    async def get_reminders_history(user_id, start_dt, end_dt, include_done=True):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            if include_done:
                query = """
                    SELECT id, remind_time, remind_text, status
                    FROM reminders
                    WHERE user_id=? AND remind_time BETWEEN ? AND ?
                    ORDER BY remind_time ASC
                """
                params = (user_id, start_dt, end_dt)
            else:
                query = """
                    SELECT id, remind_time, remind_text, status
                    FROM reminders
                    WHERE user_id=? AND remind_time BETWEEN ? AND ?
                      AND status IN ('pending','spamming','awaiting_confirm')
                    ORDER BY remind_time ASC
                """
                params = (user_id, start_dt, end_dt)
            async with db.execute(query, params) as c:
                return await c.fetchall()

    @staticmethod
    async def get_reminder_details(rem_id):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            async with db.execute(
                "SELECT id, user_id, remind_time, recurrence, status FROM reminders WHERE id=?",
                (rem_id,),
            ) as c:
                return await c.fetchone()

    @staticmethod
    async def update_reminder_field(rem_id, field, value):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            await db.execute(f"UPDATE reminders SET {field}=? WHERE id=?", (value, rem_id))
            await db.commit()


    @staticmethod
    async def get_reminder_owner(rem_id):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            async with db.execute("SELECT user_id FROM reminders WHERE id=?", (rem_id,)) as c:
                row = await c.fetchone()
                return row[0] if row else None

    @staticmethod
    async def delete_reminder(rem_id):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            await db.execute("DELETE FROM reminders WHERE id=?", (rem_id,))
            await db.commit()

    @staticmethod
    async def get_stats():
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            async with db.execute("SELECT COUNT(DISTINCT user_id) FROM users") as c:
                users = (await c.fetchone())[0]
            async with db.execute("SELECT COUNT(*) FROM reminders WHERE status = 'pending'") as c:
                active_rems = (await c.fetchone())[0]
            return users, active_rems

    @staticmethod
    async def clean_old_data(days=7):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            if days > 0:
                cur = await db.execute("DELETE FROM reminders WHERE status != 'pending' AND remind_time < datetime('now', ?)", (f'-{days} days',))
            else:
                cur = await db.execute("DELETE FROM reminders WHERE status != 'pending'")

            deleted = cur.rowcount if cur.rowcount is not None else 0
            await db.execute("PRAGMA optimize")
            await db.commit()
            return deleted

    @staticmethod
    async def clean_overdue_pending():
        """Видаляє прострочені pending-нагадування (минулі дати)."""
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            cur = await db.execute("DELETE FROM reminders WHERE status='pending' AND remind_time < datetime('now')")
            deleted = cur.rowcount if cur.rowcount is not None else 0
            await db.execute("PRAGMA optimize")
            await db.commit()
            return deleted

    @staticmethod
    async def clean_all_reminders():
        """Аварійна повна очистка таблиці reminders."""
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            cur = await db.execute("DELETE FROM reminders")
            deleted = cur.rowcount if cur.rowcount is not None else 0
            await db.execute("VACUUM")
            await db.commit()
            return deleted

    @staticmethod
    async def get_reminders_cleanup_stats(days=0):
        """Повертає статистику для /db_clean і /db_status."""
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            async with db.execute("SELECT COUNT(*) FROM reminders") as c:
                total = (await c.fetchone())[0]

            async with db.execute("SELECT COUNT(*) FROM reminders WHERE status='pending'") as c:
                pending = (await c.fetchone())[0]

            async with db.execute("SELECT COUNT(*) FROM reminders WHERE status='spamming'") as c:
                spamming = (await c.fetchone())[0]

            async with db.execute("SELECT COUNT(*) FROM reminders WHERE status NOT IN ('pending','spamming')") as c:
                done_or_inactive = (await c.fetchone())[0]

            async with db.execute("SELECT COUNT(*) FROM reminders WHERE status='pending' AND remind_time < datetime('now')") as c:
                overdue_pending = (await c.fetchone())[0]

            older_than_days = 0
            if days > 0:
                async with db.execute(
                    "SELECT COUNT(*) FROM reminders WHERE status != 'pending' AND remind_time < datetime('now', ?)",
                    (f'-{days} days',)
                ) as c:
                    older_than_days = (await c.fetchone())[0]

            return {
                "total": total,
                "pending": pending,
                "spamming": spamming,
                "done_or_inactive": done_or_inactive,
                "overdue_pending": overdue_pending,
                "older_than_days": older_than_days,
            }

    @staticmethod
    async def get_all_users():
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            # Оновлено, щоб брати всі потрібні поля
            async with db.execute("SELECT user_id, is_toxic, lat, lon, spam_mode, language, morning_briefing FROM users") as c:
                return await c.fetchall()

    @staticmethod
    async def get_all_active_reminders():
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            sql = "SELECT id, user_id, remind_text, remind_time FROM reminders WHERE status = 'pending' ORDER BY remind_time ASC"
            async with db.execute(sql) as c:
                return await c.fetchall()

    @staticmethod
    async def get_latest_notes(limit=10):
        async with aiosqlite.connect(DB_NAME, timeout=30) as db:
            sql = "SELECT user_id, content, created_at FROM notes ORDER BY id DESC LIMIT ?"
            async with db.execute(sql, (limit,)) as c:
                return await c.fetchall()
