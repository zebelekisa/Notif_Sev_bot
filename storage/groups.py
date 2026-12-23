"""Добровольная регистрация студентов, индивидуальные коды и временные отметки."""
import hashlib
import re
import secrets
import time

STATUS_TTL = 2 * 3600
INVITE_TTL = 7 * 86400


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Groups:
    def __init__(self, storage):
        self.storage = storage
        with storage.connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS student_groups (
                    name TEXT PRIMARY KEY
                );
                CREATE TABLE IF NOT EXISTS group_members (
                    id INTEGER PRIMARY KEY,
                    group_name TEXT NOT NULL,
                    student_name TEXT NOT NULL,
                    name_key TEXT NOT NULL,
                    user_id INTEGER UNIQUE,
                    invite_hash TEXT UNIQUE,
                    invite_until INTEGER,
                    starosta INTEGER NOT NULL DEFAULT 0,
                    status TEXT,
                    status_at INTEGER,
                    help_sent INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(group_name, name_key)
                );
            """)

    @staticmethod
    def validate_group(group):
        if not re.fullmatch(r"[\w-]{2,40}", group):
            raise ValueError("Укажите название группы без пробелов.")

    def add_roster(self, group, names, create=False):
        self.validate_group(group)
        names = [" ".join(re.sub(r"^\d+[.)]\s*", "", n.strip()).split()) for n in names if n.strip()]
        if not 1 <= len(names) <= 40 or any(not 2 <= len(n) <= 100 for n in names):
            raise ValueError("Введите от 1 до 40 имён или условных идентификаторов, по одному на строку.")
        if len({n.casefold() for n in names}) != len(names):
            raise ValueError("В списке есть повторяющиеся имена.")
        result = []
        with self.storage.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            exists = conn.execute("SELECT 1 FROM student_groups WHERE name=?", (group,)).fetchone()
            if create and exists:
                raise ValueError("Группа уже существует. Используйте /group_add.")
            if not create and not exists:
                raise ValueError("Группа не найдена. Используйте /group_create.")
            if create:
                conn.execute("INSERT INTO student_groups VALUES (?)", (group,))
            for name in names:
                if conn.execute("SELECT 1 FROM group_members WHERE group_name=? AND name_key=?",
                                (group, name.casefold())).fetchone():
                    raise ValueError("Одна или несколько записей уже существуют. Список не изменён.")
                token = secrets.token_urlsafe(12)
                conn.execute("""INSERT INTO group_members(group_name,student_name,name_key,invite_hash,invite_until)
                                VALUES (?,?,?,?,?)""",
                             (group, name, name.casefold(), token_hash(token), int(time.time()) + INVITE_TTL))
                result.append((name, token))
        return result

    def renew_codes(self, group):
        self.validate_group(group)
        result = []
        with self.storage.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM student_groups WHERE name=?", (group,)).fetchone():
                raise ValueError("Группа не найдена.")
            rows = conn.execute("""SELECT id,student_name FROM group_members
                                    WHERE group_name=? AND user_id IS NULL ORDER BY id""", (group,))
            for rowid, name in rows.fetchall():
                token = secrets.token_urlsafe(12)
                conn.execute("UPDATE group_members SET invite_hash=?,invite_until=? WHERE id=?",
                             (token_hash(token), int(time.time()) + INVITE_TTL, rowid))
                result.append((name, token))
        return result

    def join(self, user_id, token):
        if not re.fullmatch(r"[A-Za-z0-9_-]{16}", token):
            raise ValueError("Неверный или просроченный код.")
        with self.storage.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM group_members WHERE user_id=?", (user_id,)).fetchone():
                raise ValueError("Вы уже зарегистрированы. Для выхода: /leave_group.")
            row = conn.execute("""SELECT id,group_name,student_name FROM group_members
                WHERE invite_hash=? AND user_id IS NULL AND invite_until>=?""",
                (token_hash(token), int(time.time()))).fetchone()
            if not row:
                raise ValueError("Неверный или просроченный код.")
            conn.execute("UPDATE group_members SET user_id=?,invite_hash=NULL,invite_until=NULL WHERE id=?",
                         (user_id, row[0]))
            return row[1], row[2]

    def delete_group(self, group):
        self.validate_group(group)
        with self.storage.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM group_members WHERE group_name=?", (group,))
            return conn.execute("DELETE FROM student_groups WHERE name=?", (group,)).rowcount > 0

    def membership(self, user_id):
        with self.storage.connect() as conn:
            return conn.execute("""SELECT group_name,student_name,starosta FROM group_members
                                    WHERE user_id=?""", (user_id,)).fetchone()

    def leave(self, user_id):
        with self.storage.connect() as conn:
            # Удаляем ФИО, связь с VK и временную отметку; новости остаются отдельно.
            return conn.execute("DELETE FROM group_members WHERE user_id=?", (user_id,)).rowcount > 0

    def assign_starosta(self, group, user_id):
        self.validate_group(group)
        with self.storage.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM group_members WHERE group_name=? AND user_id=?",
                                (group, user_id)).fetchone():
                raise ValueError("Студент сначала должен зарегистрироваться в этой группе.")
            conn.execute("UPDATE group_members SET starosta=(user_id IS ?) WHERE group_name=?", (user_id, group))

    def expire(self):
        with self.storage.connect() as conn:
            conn.execute("""UPDATE group_members SET status=NULL,status_at=NULL,help_sent=0
                            WHERE status_at<?""", (int(time.time()) - STATUS_TTL,))

    def set_status(self, user_id, status):
        if status not in ("safe", "need_help"):
            raise ValueError("Неизвестный статус.")
        now = int(time.time())
        with self.storage.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("""SELECT group_name,student_name,status,status_at,help_sent
                FROM group_members WHERE user_id=?""", (user_id,)).fetchone()
            if not row:
                raise ValueError("Сначала зарегистрируйтесь в группе: /join КОД.")
            group, name, previous, at, sent = row
            already_sent = bool(status == previous == "need_help" and sent and at >= now - STATUS_TTL)
            conn.execute("UPDATE group_members SET status=?,status_at=?,help_sent=? WHERE user_id=?",
                         (status, now, int(already_sent), user_id))
            recipient = conn.execute("""SELECT user_id FROM group_members
                WHERE group_name=? AND starosta=1 AND user_id IS NOT NULL AND user_id!=?""",
                (group, user_id)).fetchone()
            return group, name, recipient[0] if recipient else None, already_sent

    def mark_help_sent(self, user_id):
        with self.storage.connect() as conn:
            conn.execute("UPDATE group_members SET help_sent=1 WHERE user_id=? AND status='need_help'", (user_id,))

    def summary(self, actor, group=None, admin=False):
        member = self.membership(actor)
        if not admin:
            if not member or not member[2] or (group and group != member[0]):
                raise ValueError("Сводка доступна только старосте своей группы и администратору.")
            group = member[0]
        elif not group:
            if not member:
                raise ValueError("Укажите группу: /summary НАЗВАНИЕ.")
            group = member[0]
        self.expire()
        with self.storage.connect() as conn:
            if not conn.execute("SELECT 1 FROM student_groups WHERE name=?", (group,)).fetchone():
                raise ValueError("Группа не найдена.")
            if not admin and not conn.execute("""SELECT 1 FROM group_members WHERE user_id=?
                    AND group_name=? AND starosta=1""", (actor, group)).fetchone():
                raise ValueError("Нет доступа к сводке.")
            rows = conn.execute("""SELECT student_name,user_id,status FROM group_members
                WHERE group_name=? ORDER BY id""", (group,)).fetchall()
        registered = sum(user is not None for _, user, _ in rows)
        safe = sum(status == "safe" for _, _, status in rows)
        help_names = [name for name, _, status in rows if status == "need_help"]
        return group, len(rows), registered, safe, help_names
