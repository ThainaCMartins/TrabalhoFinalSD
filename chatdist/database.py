"""Único proprietário do arquivo SQLite; outras máquinas acessam a API HTTP."""
import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .common import APIError


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Repository:
    OPERATIONS = {"ping", "register", "credential", "session_create", "session_get", "session_delete",
                  "users", "conversations", "create_direct", "create_group", "messages", "send", "latest", "events"}

    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=FULL;
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS users (
          id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
          password_hash TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions (
          token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), expires REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires);
        CREATE TABLE IF NOT EXISTS conversations (
          id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('direct','group')), name TEXT NOT NULL,
          owner_id INTEGER NOT NULL REFERENCES users(id), direct_key TEXT UNIQUE, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS members (
          conversation_id INTEGER NOT NULL REFERENCES conversations(id), user_id INTEGER NOT NULL REFERENCES users(id),
          PRIMARY KEY(conversation_id,user_id));
        CREATE INDEX IF NOT EXISTS members_user ON members(user_id,conversation_id);
        CREATE TABLE IF NOT EXISTS messages (
          id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id INTEGER NOT NULL REFERENCES conversations(id),
          sender_id INTEGER NOT NULL REFERENCES users(id), body TEXT NOT NULL, client_id TEXT NOT NULL,
          created_at TEXT NOT NULL, UNIQUE(sender_id,client_id));
        CREATE INDEX IF NOT EXISTS messages_conversation ON messages(conversation_id,id);
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY AUTOINCREMENT, payload TEXT NOT NULL);
        """)

    def close(self):
        self.db.close()

    def execute(self, operation, params):
        if operation not in self.OPERATIONS:
            raise APIError(400, "Operação desconhecida.")
        with self.lock, self.db:
            try:
                return getattr(self, operation)(**params)
            except sqlite3.IntegrityError as e:
                raise APIError(409, "Registro duplicado ou referência inválida.") from e

    def ping(self):
        return {"ok": True}

    def public_user(self, row):
        return {k: row[k] for k in ("id", "username", "name")}

    def register(self, username, name, password_hash):
        cursor = self.db.execute("INSERT INTO users(username,name,password_hash,created_at) VALUES(?,?,?,?)",
                                 (username, name, password_hash, now()))
        return self.public_user(self.db.execute("SELECT * FROM users WHERE id=?", (cursor.lastrowid,)).fetchone())

    def credential(self, username):
        row = self.db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        return dict(row) if row else None

    def session_create(self, token_hash, user_id, expires):
        self.db.execute("DELETE FROM sessions WHERE expires<=?", (time.time(),))
        self.db.execute("INSERT INTO sessions VALUES(?,?,?)", (token_hash, user_id, expires))
        return True

    def session_get(self, token_hash):
        row = self.db.execute("SELECT u.* FROM users u JOIN sessions s ON u.id=s.user_id WHERE s.token_hash=? AND s.expires>?",
                              (token_hash, time.time())).fetchone()
        return self.public_user(row) if row else None

    def session_delete(self, token_hash):
        self.db.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))
        return True

    def users(self, query=""):
        # Busca literal de substring; não interpreta curingas fornecidos pelo usuário.
        rows = self.db.execute("SELECT id,username,name FROM users ORDER BY name COLLATE NOCASE").fetchall()
        query = query.casefold()
        return [dict(row) for row in rows if query in (row["name"] + " " + row["username"]).casefold()][:1000]

    def membership(self, user_id, conversation_id):
        if not self.db.execute("SELECT 1 FROM members WHERE user_id=? AND conversation_id=?", (user_id, conversation_id)).fetchone():
            raise APIError(403, "Você não participa desta conversa.")

    def participant_ids(self, conversation_id):
        return [r[0] for r in self.db.execute("SELECT user_id FROM members WHERE conversation_id=? ORDER BY user_id", (conversation_id,))]

    def conversation(self, conversation_id):
        row = self.db.execute("SELECT * FROM conversations WHERE id=?", (conversation_id,)).fetchone()
        if not row:
            raise APIError(404, "Conversa não encontrada.")
        result = {k: row[k] for k in ("id", "kind", "name", "owner_id", "created_at")}
        result["members"] = [dict(r) for r in self.db.execute("SELECT u.id,u.name,u.username FROM users u JOIN members m ON m.user_id=u.id WHERE m.conversation_id=? ORDER BY u.id", (conversation_id,))]
        last = self.db.execute("SELECT m.*,u.name AS sender_name,u.username AS sender_username FROM messages m JOIN users u ON u.id=m.sender_id WHERE conversation_id=? ORDER BY m.id DESC LIMIT 1", (conversation_id,)).fetchone()
        result["last_message"] = self.message_dict(last) if last else None
        return result

    def conversations(self, user_id):
        rows = self.db.execute("SELECT c.id FROM conversations c JOIN members m ON c.id=m.conversation_id WHERE m.user_id=? ORDER BY c.id DESC", (user_id,)).fetchall()
        return [self.conversation(row[0]) for row in rows]

    def add_event(self, payload, recipients):
        event = dict(payload, recipients=recipients)
        self.db.execute("INSERT INTO events(payload) VALUES(?)", (json.dumps(event, ensure_ascii=False),))

    def create_direct(self, user_id, other_id):
        user_id, other_id = int(user_id), int(other_id)
        if user_id == other_id:
            raise APIError(400, "Selecione outra pessoa.")
        if not self.db.execute("SELECT 1 FROM users WHERE id=?", (other_id,)).fetchone():
            raise APIError(404, "Usuário não encontrado.")
        key = ":".join(map(str, sorted((user_id, other_id))))
        row = self.db.execute("SELECT id FROM conversations WHERE direct_key=?", (key,)).fetchone()
        if row:
            return self.conversation(row[0])
        cur = self.db.execute("INSERT INTO conversations(kind,name,owner_id,direct_key,created_at) VALUES('direct','',?,?,?)", (user_id, key, now()))
        cid = cur.lastrowid
        self.db.executemany("INSERT INTO members VALUES(?,?)", [(cid, user_id), (cid, other_id)])
        result = self.conversation(cid)
        self.add_event({"type": "conversation", "conversation": result}, [user_id, other_id])
        return result

    def create_group(self, user_id, name, member_ids):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise APIError(400, "Nome do grupo deve ter de 1 a 80 caracteres.")
        if not isinstance(member_ids, list) or len(member_ids) > 199:
            raise APIError(400, "Selecione até 199 participantes.")
        members = sorted(set([int(user_id)] + [int(n) for n in member_ids]))
        if len(members) < 2:
            raise APIError(400, "Selecione pelo menos outra pessoa.")
        found = self.db.execute("SELECT COUNT(*) FROM users WHERE id IN (" + ",".join("?" * len(members)) + ")", members).fetchone()[0]
        if found != len(members):
            raise APIError(404, "Participante não encontrado.")
        cur = self.db.execute("INSERT INTO conversations(kind,name,owner_id,created_at) VALUES('group',?,?,?)", (name.strip(), user_id, now()))
        cid = cur.lastrowid
        self.db.executemany("INSERT INTO members VALUES(?,?)", [(cid, uid) for uid in members])
        result = self.conversation(cid)
        self.add_event({"type": "conversation", "conversation": result}, members)
        return result

    def message_dict(self, row):
        return {"id": row["id"], "conversation_id": row["conversation_id"], "body": row["body"],
                "client_id": row["client_id"], "created_at": row["created_at"],
                "sender": {"id": row["sender_id"], "name": row["sender_name"], "username": row["sender_username"]}}

    def messages(self, user_id, conversation_id, after=0, limit=100):
        self.membership(user_id, conversation_id)
        limit = max(1, min(int(limit), 200))
        rows = self.db.execute("SELECT m.*,u.name AS sender_name,u.username AS sender_username FROM messages m JOIN users u ON u.id=m.sender_id WHERE conversation_id=? AND m.id>? ORDER BY m.id LIMIT ?", (conversation_id, int(after), limit + 1)).fetchall()
        items = [self.message_dict(r) for r in rows[:limit]]
        return {"items": items, "has_more": len(rows) > limit, "next_after": items[-1]["id"] if items else int(after)}

    def send(self, user_id, conversation_id, body, client_id):
        self.membership(user_id, conversation_id)
        if not isinstance(body, str) or not 1 <= len(body.strip()) <= 4000:
            raise APIError(400, "Mensagem deve ter entre 1 e 4000 caracteres.")
        if not isinstance(client_id, str) or not 8 <= len(client_id) <= 128:
            raise APIError(400, "Identificador da mensagem inválido.")
        body = body.strip()
        row = self.db.execute("SELECT m.*,u.name AS sender_name,u.username AS sender_username FROM messages m JOIN users u ON u.id=m.sender_id WHERE sender_id=? AND client_id=?", (user_id, client_id)).fetchone()
        if row:
            if row["conversation_id"] != int(conversation_id) or row["body"] != body:
                raise APIError(409, "Identificador já utilizado com outro conteúdo.")
            return self.message_dict(row)
        cur = self.db.execute("INSERT INTO messages(conversation_id,sender_id,body,client_id,created_at) VALUES(?,?,?,?,?)", (conversation_id, user_id, body, client_id, now()))
        row = self.db.execute("SELECT m.*,u.name AS sender_name,u.username AS sender_username FROM messages m JOIN users u ON u.id=m.sender_id WHERE m.id=?", (cur.lastrowid,)).fetchone()
        result = self.message_dict(row)
        # Mensagem e evento compartilham o mesmo COMMIT no execute().
        self.add_event({"type": "message", "message": result}, self.participant_ids(conversation_id))
        return result

    def latest(self):
        return self.db.execute("SELECT COALESCE(MAX(id),0) FROM events").fetchone()[0]

    def events(self, after, limit=250):
        return [{"event_id": row["id"], **json.loads(row["payload"])} for row in self.db.execute("SELECT * FROM events WHERE id>? ORDER BY id LIMIT ?", (int(after), min(int(limit), 500)))]
