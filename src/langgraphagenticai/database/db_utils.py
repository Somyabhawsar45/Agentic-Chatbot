"""
Storage for users, conversations, messages and PDF indexes.

Two backends, same functions:
  * DATABASE_URL set (postgres://...)  -> Postgres, e.g. a free Supabase project.
    Data survives Streamlit Cloud restarts/redeploys.
  * DATABASE_URL empty                 -> local SQLite file `chat_history.db`.

SQL is written once with `?` placeholders; `_run` converts them to `%s` for Postgres.
"""
import hashlib
import os
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta

DB_PATH = os.path.join(os.getcwd(), "chat_history.db")

_pg_pool = None
_pool_lock = threading.Lock()
_initialized = False


_pg_error = None  # set when DATABASE_URL is configured but the database can't be reached


def use_postgres() -> bool:
    if _pg_error:
        return False  # fell back to SQLite for this process (see _probe_postgres)
    return os.environ.get("DATABASE_URL", "").startswith(("postgres://", "postgresql://"))


def postgres_error():
    """Why Postgres was skipped (None if it's working or not configured)."""
    return _pg_error


def _probe_postgres() -> None:
    """
    Try ONE connection before building the pool. A connection pool retries forever in the
    background, and repeated bad logins make Supabase block the app (ECIRCUITBREAKER).
    On failure remember the reason and fall back to SQLite until the app restarts.
    """
    global _pg_error
    import psycopg
    for attempt in range(3):
        try:
            with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=8):
                pass
            return
        except Exception as e:
            first_line = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
            # a network blip at start-up shouldn't leave the whole server on SQLite until a reboot;
            # a wrong password is not retried (repeated bad logins trip Supabase's circuit breaker)
            if "password" in first_line.lower() or "authentication" in first_line.lower() or attempt == 2:
                _pg_error = f"{type(e).__name__}: {first_line}"
                return
            time.sleep(2)


def _pool_size() -> int:
    try:
        return max(2, int(os.environ.get("DB_POOL_SIZE", "10")))
    except ValueError:
        return 10


def get_pg_pool():
    """Shared Postgres connection pool (also used by the LangGraph checkpointer)."""
    global _pg_pool
    with _pool_lock:
        if _pg_pool is None:
            from psycopg.rows import dict_row
            from psycopg_pool import ConnectionPool

            _pg_pool = ConnectionPool(
                conninfo=os.environ["DATABASE_URL"],
                min_size=1,
                # room for several visitors at once; keep it under the Supabase pooler's limit (15 on free)
                max_size=_pool_size(),
                # autocommit + dict rows are required by langgraph's PostgresSaver;
                # prepare_threshold=None keeps it working behind Supabase's pooler
                kwargs={"autocommit": True, "prepare_threshold": None, "row_factory": dict_row},
                # recycle connections before the pooler drops them as idle/old, so a visitor rarely
                # gets a dead one (a dead one is retried once in _run anyway)
                max_idle=300,
                max_lifetime=1800,
                open=True,
            )
        return _pg_pool


@contextmanager
def get_connection():
    """SQLite connection (local mode)."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _run(sql: str, params=(), fetch: str | None = None):
    """Execute one statement. fetch: None | 'one' | 'all'. Rows come back as dicts."""
    if use_postgres():
        import psycopg
        try:
            return _run_pg(sql, params, fetch)
        except psycopg.OperationalError:
            # a pooled connection the server had already closed (network blip, pooler restart):
            # the pool throws it away, so one more try gets a fresh one instead of an error page
            return _run_pg(sql, params, fetch)

    with get_connection() as conn:
        cur = conn.execute(sql, params)
        if fetch == "one":
            row = cur.fetchone()
            return dict(row) if row else None
        if fetch == "all":
            return [dict(r) for r in cur.fetchall()]
        return None


def _run_pg(sql: str, params=(), fetch: str | None = None):
    with get_pg_pool().connection() as conn:
        cur = conn.execute(sql.replace("?", "%s"), params)
        if fetch == "one":
            row = cur.fetchone()
            return dict(row) if row else None
        if fetch == "all":
            return [dict(r) for r in cur.fetchall()]
        return None


def _now() -> str:
    return datetime.now().isoformat()


# ------------------------ SCHEMA ------------------------

_SQLITE_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS conversations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        usecase TEXT NOT NULL,
        title TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        role TEXT NOT NULL,
        content TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS pdf_indexes (
        conversation_id INTEGER PRIMARY KEY,
        filename TEXT,
        data BLOB NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS user_memories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        content TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS feedback (
        conversation_id INTEGER NOT NULL,
        message_index INTEGER NOT NULL,
        score INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (conversation_id, message_index)
    )""",
    """CREATE TABLE IF NOT EXISTS shared_reports (
        token TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        conversation_id INTEGER NOT NULL,
        message_index INTEGER NOT NULL,
        usecase TEXT NOT NULL,
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS login_tokens (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        expires_at TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS auth_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,
        key TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_auth_events ON auth_events(kind, key, created_at)",
    """CREATE TABLE IF NOT EXISTS course_indexes (
        course_id TEXT PRIMARY KEY,
        data BLOB NOT NULL,
        chunk_count INTEGER NOT NULL,
        updated_at TEXT NOT NULL
    )""",
]

_POSTGRES_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users (
        id SERIAL PRIMARY KEY,
        username TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS conversations (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        usecase TEXT NOT NULL,
        title TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS messages (
        id SERIAL PRIMARY KEY,
        conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        role TEXT NOT NULL,
        content TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS pdf_indexes (
        conversation_id INTEGER PRIMARY KEY,
        filename TEXT,
        data BYTEA NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS user_memories (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL,
        content TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS feedback (
        conversation_id INTEGER NOT NULL,
        message_index INTEGER NOT NULL,
        score INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (conversation_id, message_index)
    )""",
    """CREATE TABLE IF NOT EXISTS shared_reports (
        token TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        conversation_id INTEGER NOT NULL,
        message_index INTEGER NOT NULL,
        usecase TEXT NOT NULL,
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS login_tokens (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        expires_at TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS auth_events (
        id SERIAL PRIMARY KEY,
        kind TEXT NOT NULL,
        key TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_auth_events ON auth_events(kind, key, created_at)",
    """CREATE TABLE IF NOT EXISTS course_indexes (
        course_id TEXT PRIMARY KEY,
        data BYTEA NOT NULL,
        chunk_count INTEGER NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_memories_user ON user_memories(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id)",
    "CREATE INDEX IF NOT EXISTS idx_conversations_user ON conversations(user_id, usecase)",
]


def init_db():
    """Create tables if they don't exist. Runs once per process (cheap to call on every rerun)."""
    global _initialized
    if _initialized:
        return
    if use_postgres():
        _probe_postgres()
    for stmt in (_POSTGRES_SCHEMA if use_postgres() else _SQLITE_SCHEMA):
        _run(stmt)
    _add_pinned_column()
    _add_hidden_column()
    _initialized = True


def _add_pinned_column():
    """Older databases have no 'pinned' column on conversations: add it once (no data is touched)."""
    if use_postgres():
        _run("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS pinned INTEGER NOT NULL DEFAULT 0")
        return
    columns = {row["name"] for row in _run("PRAGMA table_info(conversations)", fetch="all")}
    if "pinned" not in columns:
        _run("ALTER TABLE conversations ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")


def _add_hidden_column():
    """Messages removed by Edit / Regenerate are hidden, not deleted (they still count toward the
    message limits). Older databases get the column once; no data is touched."""
    if use_postgres():
        _run("ALTER TABLE messages ADD COLUMN IF NOT EXISTS hidden INTEGER NOT NULL DEFAULT 0")
        return
    columns = {row["name"] for row in _run("PRAGMA table_info(messages)", fetch="all")}
    if "hidden" not in columns:
        _run("ALTER TABLE messages ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0")


# ------------------------ USERS ------------------------

def create_user(username: str, name: str, email: str, password_hash: str) -> int:
    row = _run(
        "INSERT INTO users (username, name, email, password_hash, created_at) VALUES (?, ?, ?, ?, ?) RETURNING id",
        (username, name, email, password_hash, _now()),
        fetch="one",
    )
    return row["id"]


def get_user_by_username(username: str):
    return _run("SELECT * FROM users WHERE username = ?", (username,), fetch="one")


def username_exists(username: str) -> bool:
    return get_user_by_username(username) is not None


def email_exists(email: str) -> bool:
    return _run("SELECT 1 AS found FROM users WHERE email = ?", (email,), fetch="one") is not None


# --------------------- CONVERSATIONS ---------------------

def create_conversation(user_id: int, usecase: str, title: str) -> int:
    row = _run(
        "INSERT INTO conversations (user_id, usecase, title, created_at) VALUES (?, ?, ?, ?) RETURNING id",
        (user_id, usecase, title, _now()),
        fetch="one",
    )
    return row["id"]


def add_message(conversation_id: int, role: str, content: str):
    _run(
        "INSERT INTO messages (conversation_id, role, content, created_at) VALUES (?, ?, ?, ?)",
        (conversation_id, role, content, _now()),
    )


def get_conversations(user_id: int, usecase: str | None = None):
    """A user's conversations, pinned first, then newest first: all of them (the sidebar's one shared
    history), or only one mode's when `usecase` is given. Each row says which mode it belongs to."""
    if usecase is None:
        return _run(
            "SELECT id, title, created_at, pinned, usecase FROM conversations WHERE user_id = ? "
            "ORDER BY pinned DESC, id DESC",
            (user_id,), fetch="all",
        )
    return _run(
        "SELECT id, title, created_at, pinned, usecase FROM conversations WHERE user_id = ? AND usecase = ? "
        "ORDER BY pinned DESC, id DESC",
        (user_id, usecase),
        fetch="all",
    )


def set_pinned(user_id: int, conversation_id: int, pinned: bool):
    """Pin or unpin one of the user's own chats (the user_id check stops touching anyone else's)."""
    _run("UPDATE conversations SET pinned = ? WHERE id = ? AND user_id = ?",
         (1 if pinned else 0, conversation_id, user_id))


def owns_conversation(user_id: int, conversation_id: int) -> bool:
    return _run("SELECT 1 AS found FROM conversations WHERE id = ? AND user_id = ?",
                (conversation_id, user_id), fetch="one") is not None


def get_messages(conversation_id: int):
    rows = _run(
        "SELECT role, content FROM messages WHERE conversation_id = ? AND hidden = 0 ORDER BY id ASC",
        (conversation_id,),
        fetch="all",
    )
    return [(r["role"], r["content"]) for r in rows]


def hide_messages_from(conversation_id: int, keep: int):
    """
    Edit / Regenerate: the chat goes back to its first `keep` messages; the later ones are hidden.
    They stay in the table so they still count toward the free message limits (otherwise
    regenerating would be a way around them). Ratings of the hidden answers are removed.
    """
    rows = _run("SELECT id FROM messages WHERE conversation_id = ? AND hidden = 0 ORDER BY id ASC",
                (conversation_id,), fetch="all")
    ids = [r["id"] for r in rows[max(0, keep):]]
    if ids:
        marks = ",".join("?" * len(ids))
        _run(f"UPDATE messages SET hidden = 1 WHERE id IN ({marks})", tuple(ids))
    _run("DELETE FROM feedback WHERE conversation_id = ? AND message_index >= ?", (conversation_id, keep))


def drop_unanswered_question(conversation_id: int) -> bool:
    """
    An answer failed with an error (model busy, search down): remove the question it was for, so a
    failure doesn't use up one of the free messages and the visitor can simply send it again.
    Only the newest visible message, and only if it is the user's.
    """
    row = _run("SELECT id, role FROM messages WHERE conversation_id = ? AND hidden = 0 ORDER BY id DESC LIMIT 1",
               (conversation_id,), fetch="one")
    if not row or row["role"] != "user":
        return False
    _run("DELETE FROM messages WHERE id = ?", (row["id"],))
    return True


def delete_conversation(conversation_id: int):
    _run("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
    _run("DELETE FROM pdf_indexes WHERE conversation_id = ?", (conversation_id,))
    _run("DELETE FROM feedback WHERE conversation_id = ?", (conversation_id,))
    _run("DELETE FROM conversations WHERE id = ?", (conversation_id,))


def count_all_user_messages_today() -> int:
    """Messages sent today by everyone together (for the app-wide cap on the built-in key)."""
    row = _run("SELECT COUNT(*) AS n FROM messages WHERE role = 'user' AND created_at >= ?",
               (datetime.now().date().isoformat(),), fetch="one")
    return int(row["n"]) if row else 0


def count_user_messages_today(user_id: int) -> int:
    """How many messages this user sent today (for the built-in-key daily limit)."""
    today = datetime.now().date().isoformat()  # ISO strings compare correctly as text
    row = _run(
        """SELECT COUNT(*) AS n FROM messages m
           JOIN conversations c ON m.conversation_id = c.id
           WHERE c.user_id = ? AND m.role = 'user' AND m.created_at >= ?""",
        (user_id, today),
        fetch="one",
    )
    return int(row["n"]) if row else 0


def make_title(first_message: str, word_limit: int = 6) -> str:
    words = first_message.strip().split()
    title = " ".join(words[:word_limit])
    if len(words) > word_limit:
        title += "…"
    return title or "New Conversation"


# ------------------------ PDF INDEXES ------------------------
# The FAISS index of each conversation's PDF is stored in the database (as bytes),
# so "Chat with PDF" keeps working after the app restarts.

def save_pdf_index(conversation_id: int, filename: str, data: bytes):
    _run(
        """INSERT INTO pdf_indexes (conversation_id, filename, data, created_at) VALUES (?, ?, ?, ?)
           ON CONFLICT (conversation_id) DO UPDATE SET filename = excluded.filename,
           data = excluded.data, created_at = excluded.created_at""",
        (conversation_id, filename, data, _now()),
    )


def get_pdf_index(conversation_id: int):
    row = _run("SELECT data FROM pdf_indexes WHERE conversation_id = ?", (conversation_id,), fetch="one")
    return bytes(row["data"]) if row else None


def has_pdf_index(conversation_id: int) -> bool:
    return _run(
        "SELECT 1 AS found FROM pdf_indexes WHERE conversation_id = ?", (conversation_id,), fetch="one"
    ) is not None


def get_pdf_filename(conversation_id):
    if conversation_id is None:
        return None
    row = _run("SELECT filename FROM pdf_indexes WHERE conversation_id = ?", (conversation_id,), fetch="one")
    return row["filename"] if row else None


# ------------------------ COURSE INDEXES ------------------------
# FAISS index for each Scholr course (built by the FastAPI /index-course endpoint).
# Stored in the database, not on disk: free hosts wipe the disk on every restart or
# sleep, which used to silently erase every course's index. One row per course;
# re-indexing replaces the row, so content is never duplicated.
# init_db() is called here because the FastAPI process doesn't call it at startup.

def save_course_index(course_id: str, data: bytes, chunk_count: int):
    init_db()
    _run(
        """INSERT INTO course_indexes (course_id, data, chunk_count, updated_at) VALUES (?, ?, ?, ?)
           ON CONFLICT (course_id) DO UPDATE SET data = excluded.data,
           chunk_count = excluded.chunk_count, updated_at = excluded.updated_at""",
        (str(course_id), data, chunk_count, _now()),
    )


def get_course_index(course_id: str):
    init_db()
    row = _run("SELECT data FROM course_indexes WHERE course_id = ?", (str(course_id),), fetch="one")
    return bytes(row["data"]) if row else None


def has_course_index(course_id: str) -> bool:
    init_db()
    return _run(
        "SELECT 1 AS found FROM course_indexes WHERE course_id = ?", (str(course_id),), fetch="one"
    ) is not None


def delete_course_index(course_id: str):
    init_db()
    _run("DELETE FROM course_indexes WHERE course_id = ?", (str(course_id),))


def rename_conversation(conversation_id: int, title: str):
    _run("UPDATE conversations SET title = ? WHERE id = ?", (title.strip() or "Untitled", conversation_id))


# ------------------------ LONG-TERM MEMORY ------------------------
# Facts the Netra Agent learns about a user ("Name is Somya", "Prefers short answers").
# Unlike the checkpointer (memory of ONE conversation), these are shared by ALL of
# the user's conversations.

MAX_MEMORIES_PER_USER = 50


def add_memory(user_id: int, content: str) -> bool:
    """Save a fact. Returns False if it's empty or already known (case-insensitive)."""
    content = " ".join((content or "").split())
    if not content:
        return False
    existing = {m["content"].lower() for m in get_memories(user_id)}
    if content.lower() in existing:
        return False
    _run(
        "INSERT INTO user_memories (user_id, content, created_at) VALUES (?, ?, ?)",
        (user_id, content[:300], _now()),
    )
    # keep the store small: drop the oldest facts beyond the cap
    rows = _run("SELECT id FROM user_memories WHERE user_id = ? ORDER BY id DESC", (user_id,), fetch="all")
    for row in rows[MAX_MEMORIES_PER_USER:]:
        _run("DELETE FROM user_memories WHERE id = ?", (row["id"],))
    return True


def get_memories(user_id: int | None):
    """Oldest first: [{"id", "content", "created_at"}]."""
    if user_id is None:
        return []
    return _run(
        "SELECT id, content, created_at FROM user_memories WHERE user_id = ? ORDER BY id ASC",
        (user_id,),
        fetch="all",
    )


def delete_memory(user_id: int, memory_id: int):
    _run("DELETE FROM user_memories WHERE id = ? AND user_id = ?", (memory_id, user_id))


def clear_memories(user_id: int):
    _run("DELETE FROM user_memories WHERE user_id = ?", (user_id,))


# ------------------------ FEEDBACK ------------------------

def save_feedback(conversation_id: int, message_index: int, score: int):
    """score: 1 = thumbs up, 0 = thumbs down (one rating per answer, last click wins)."""
    _run(
        """INSERT INTO feedback (conversation_id, message_index, score, created_at) VALUES (?, ?, ?, ?)
           ON CONFLICT (conversation_id, message_index) DO UPDATE SET score = excluded.score,
           created_at = excluded.created_at""",
        (conversation_id, message_index, score, _now()),
    )


def get_feedback(conversation_id: int) -> dict:
    """{message_index: score} for one conversation."""
    if conversation_id is None:
        return {}
    rows = _run("SELECT message_index, score FROM feedback WHERE conversation_id = ?", (conversation_id,), fetch="all")
    return {r["message_index"]: r["score"] for r in rows}


# ------------------------ GUESTS ------------------------
# "Try without an account": a throwaway user. Guests are recognised by BOTH a reserved username
# prefix and a reserved email domain, so a normal sign-up can never be mistaken for one (sign-up
# refuses the prefix) and cleanup can never delete a real account.

GUEST_PREFIX = "guest_"
GUEST_EMAIL_DOMAIN = "@guest.netra.local"


def is_guest_user(user) -> bool:
    return bool(user) and str(user.get("username", "")).startswith(GUEST_PREFIX) \
        and str(user.get("email", "")).endswith(GUEST_EMAIL_DOMAIN)


def create_guest_user(password_hash: str) -> dict:
    """A new guest account. `password_hash` is a hash of a random secret nobody knows."""
    handle = GUEST_PREFIX + secrets.token_hex(4)
    user_id = create_user(handle, "Guest", handle + GUEST_EMAIL_DOMAIN, password_hash)
    return {"id": user_id, "username": handle, "name": "Guest", "email": handle + GUEST_EMAIL_DOMAIN}


def count_user_messages(user_id: int) -> int:
    """All messages this user ever sent (guests get a per-account allowance, not a daily one)."""
    row = _run(
        """SELECT COUNT(*) AS n FROM messages m JOIN conversations c ON m.conversation_id = c.id
           WHERE c.user_id = ? AND m.role = 'user'""",
        (user_id,),
        fetch="one",
    )
    return int(row["n"]) if row else 0


def delete_stale_guests(max_age_days: float = 2) -> list:
    """Delete guest accounts older than `max_age_days` with their chats. Returns the deleted chat ids."""
    from datetime import timedelta
    cutoff = (datetime.now() - timedelta(days=max_age_days)).isoformat()
    guests = _run(
        "SELECT id FROM users WHERE username LIKE ? AND email LIKE ? AND created_at < ?",
        (GUEST_PREFIX + "%", "%" + GUEST_EMAIL_DOMAIN, cutoff),
        fetch="all",
    ) or []
    deleted_chats = []
    for guest in guests:
        for convo in _run("SELECT id FROM conversations WHERE user_id = ?", (guest["id"],), fetch="all") or []:
            delete_conversation(convo["id"])
            deleted_chats.append(convo["id"])
        _run("DELETE FROM user_memories WHERE user_id = ?", (guest["id"],))
        _run("DELETE FROM login_tokens WHERE user_id = ?", (guest["id"],))
        _run("DELETE FROM users WHERE id = ?", (guest["id"],))
    return deleted_chats


# ------------------------ SHARED LINKS ------------------------
# A share is a frozen copy of ONE answer, reachable by an unguessable token. Nothing else from
# the chat (other messages, the user's name, memory, PDFs) is ever exposed by a link.

_TOKEN_CHARS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


def _valid_token(token) -> bool:
    return isinstance(token, str) and 8 <= len(token) <= 64 and set(token) <= _TOKEN_CHARS


def create_share(user_id: int, conversation_id: int, message_index: int, usecase: str,
                 title: str, content: str) -> str:
    """Create (or return the existing) public link token for one answer."""
    existing = get_share_for(user_id, conversation_id, message_index)
    if existing:
        return existing["token"]
    token = secrets.token_urlsafe(12)
    _run(
        """INSERT INTO shared_reports (token, user_id, conversation_id, message_index, usecase, title, content,
           created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (token, user_id, conversation_id, message_index, usecase, (title or "Netra answer")[:200], content, _now()),
    )
    return token


def get_share(token):
    if not _valid_token(token):
        return None
    return _run("SELECT * FROM shared_reports WHERE token = ?", (token,), fetch="one")


def get_share_for(user_id: int, conversation_id: int, message_index: int):
    return _run(
        "SELECT * FROM shared_reports WHERE user_id = ? AND conversation_id = ? AND message_index = ?",
        (user_id, conversation_id, message_index),
        fetch="one",
    )


def delete_share(token: str, user_id: int) -> bool:
    """Stop sharing. Only the owner can remove a link."""
    if not _valid_token(token):
        return False
    share = get_share(token)
    if not share or share["user_id"] != user_id:
        return False
    _run("DELETE FROM shared_reports WHERE token = ? AND user_id = ?", (token, user_id))
    return True


# ------------------------ STAY SIGNED IN ------------------------
# "Keep me signed in" puts a random token in a browser cookie. Only its SHA-256 hash is stored here,
# so someone who reads the database can't use the tokens. Each token expires and is removed on sign-out.

def _token_hash(token: str) -> str:
    return hashlib.sha256(str(token).encode()).hexdigest()


def create_login_token(user_id: int, days: float = 30) -> str:
    token = secrets.token_urlsafe(32)
    _run("INSERT INTO login_tokens (token_hash, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
         (_token_hash(token), user_id, (datetime.now() + timedelta(days=days)).isoformat(), _now()))
    return token


def user_for_login_token(token):
    """The user a still-valid token belongs to, else None (expired tokens are cleaned up on the way)."""
    if not token or not isinstance(token, str) or len(token) > 200:
        return None
    _run("DELETE FROM login_tokens WHERE expires_at < ?", (_now(),))
    row = _run("SELECT user_id FROM login_tokens WHERE token_hash = ?", (_token_hash(token),), fetch="one")
    return get_user_by_id(row["user_id"]) if row else None


def delete_login_token(token):
    if token:
        _run("DELETE FROM login_tokens WHERE token_hash = ?", (_token_hash(token),))


def get_user_by_id(user_id: int):
    return _run("SELECT * FROM users WHERE id = ?", (user_id,), fetch="one")


def get_user_by_email(email: str):
    return _run("SELECT * FROM users WHERE lower(email) = lower(?)", (email,), fetch="one")


# ------------------------ ABUSE LIMITS ------------------------
# A small log of sign-in events, used to rate-limit them: "guest" (key = visitor's network address),
# "signup" (key = network address) and "login_fail" (key = lower-case username). Rows older than
# two days are removed by housekeeping().

def record_event(kind: str, key: str):
    _run("INSERT INTO auth_events (kind, key, created_at) VALUES (?, ?, ?)", (kind, str(key), _now()))


def count_events(kind: str, key: str | None = None, within_seconds: float = 3600) -> int:
    """How many `kind` events (for `key`, or for everyone if key is None) in the last `within_seconds`."""
    since = (datetime.now() - timedelta(seconds=within_seconds)).isoformat()
    if key is None:
        row = _run("SELECT COUNT(*) AS n FROM auth_events WHERE kind = ? AND created_at >= ?",
                   (kind, since), fetch="one")
    else:
        row = _run("SELECT COUNT(*) AS n FROM auth_events WHERE kind = ? AND key = ? AND created_at >= ?",
                   (kind, str(key), since), fetch="one")
    return int(row["n"]) if row else 0


def clear_events(kind: str, key: str):
    _run("DELETE FROM auth_events WHERE kind = ? AND key = ?", (kind, str(key)))


def count_user_usecase_messages_today(user_id: int, usecase: str) -> int:
    """Messages this user sent today in one mode (e.g. Deep Research runs started)."""
    row = _run(
        """SELECT COUNT(*) AS n FROM messages m JOIN conversations c ON m.conversation_id = c.id
           WHERE c.user_id = ? AND c.usecase = ? AND m.role = 'user' AND m.created_at >= ?""",
        (user_id, usecase, datetime.now().date().isoformat()), fetch="one")
    return int(row["n"]) if row else 0


def housekeeping(guest_max_age_days: float = 2) -> list:
    """
    Delete expired guests (with their chats), expired login tokens and old abuse-limit rows.
    Returns the deleted chat ids (the caller also clears their agent memory). Running it regularly
    also counts as database activity, which keeps a free Supabase project from pausing.
    """
    deleted = delete_stale_guests(max_age_days=guest_max_age_days)
    _run("DELETE FROM login_tokens WHERE expires_at < ?", (_now(),))
    _run("DELETE FROM auth_events WHERE created_at < ?", ((datetime.now() - timedelta(days=2)).isoformat(),))
    return deleted
