"""SQLite: личные подписки и история доставленных сообщений."""
import sqlite3
from pathlib import Path
from contextlib import contextmanager


class Storage:
    def __init__(self, db_path="bot.db"):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS subscribers (
                    user_id INTEGER PRIMARY KEY,
                    peer_id INTEGER,
                    notify_alerts INTEGER DEFAULT 1,
                    notify_news INTEGER DEFAULT 1,
                    is_starosta INTEGER DEFAULT 0,
                    faculty TEXT,
                    group_name TEXT,
                    registered_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS deliveries (
                    peer_id INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (peer_id, kind, item_id)
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
            """)

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=15)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def add_subscriber(self, user_id, peer_id):
        # Только личные диалоги: один человек не меняет настройки чужих.
        if user_id != peer_id or user_id <= 0:
            return False
        with self.connect() as conn:
            conn.execute("""
                INSERT INTO subscribers (user_id, peer_id) VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET peer_id=excluded.peer_id
            """, (user_id, peer_id))
        return True

    def preferences(self, user_id):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT notify_alerts, notify_news FROM subscribers WHERE user_id=?",
                (user_id,)
            ).fetchone()
        return row or (0, 0)

    def toggle(self, user_id, kind):
        column = {"alerts": "notify_alerts", "news": "notify_news"}[kind]
        with self.connect() as conn:
            conn.execute(f"UPDATE subscribers SET {column}=1-{column} WHERE user_id=?", (user_id,))

    def get_subscribers(self, kind):
        column = {"alerts": "notify_alerts", "news": "notify_news"}[kind]
        with self.connect() as conn:
            return [r[0] for r in conn.execute(
                f"SELECT DISTINCT peer_id FROM subscribers WHERE {column}=1 AND user_id=peer_id"
            )]

    def was_delivered(self, peer_id, kind, item_id):
        with self.connect() as conn:
            return conn.execute(
                "SELECT 1 FROM deliveries WHERE peer_id=? AND kind=? AND item_id=?",
                (peer_id, kind, item_id)
            ).fetchone() is not None

    def mark_delivered(self, peer_id, kind, item_id):
        with self.connect() as conn:
            conn.execute("INSERT OR IGNORE INTO deliveries(peer_id,kind,item_id) VALUES (?,?,?)",
                         (peer_id, kind, item_id))

    def clear_news(self, peer_id):
        with self.connect() as conn:
            count = conn.execute(
                "DELETE FROM deliveries WHERE peer_id=? AND kind='news'", (peer_id,)
            ).rowcount
            key = f"news_epoch:{peer_id}"
            conn.execute("""
                INSERT INTO settings(key,value) VALUES (?, '1')
                ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1
            """, (key,))
            return count

    def get_setting(self, key):
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def set_setting(self, key, value):
        with self.connect() as conn:
            conn.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, str(value)))
