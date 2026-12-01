import tempfile
import time
import unittest
from pathlib import Path

from chatdist.common import APIError, credentials, hash_password, token_hash, verify_password
from chatdist.database import Repository


class CredentialsTests(unittest.TestCase):
    def test_password_hash_and_salt(self):
        encoded = hash_password("UmaSenha123!")
        self.assertTrue(verify_password("UmaSenha123!", encoded))
        self.assertFalse(verify_password("errada", encoded))
        self.assertNotEqual(hash_password("UmaSenha123!"), encoded)

    def test_invalid_hash(self):
        self.assertFalse(verify_password("senha", "invalido"))

    def test_credentials_normalize_username(self):
        self.assertEqual(credentials({"username": "  Gio.Silva ", "password": "abcdefgh"})[0], "gio.silva")

    def test_reject_short_password_and_invalid_login(self):
        for data in [{"username": "gio", "password": "123"}, {"username": "x' OR 1=1", "password": "abcdefgh"}]:
            with self.assertRaises(APIError):
                credentials(data)


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "test.sqlite3"
        self.repo = Repository(self.path)
        self.a = self.call("register", username="ana", name="Ana", password_hash="hash")
        self.b = self.call("register", username="bia", name="Bia", password_hash="hash")
        self.c = self.call("register", username="caio", name="Caio", password_hash="hash")
        self.direct = self.call("create_direct", user_id=self.a["id"], other_id=self.b["id"])

    def tearDown(self):
        self.repo.close()
        self.temp.cleanup()

    def call(self, operation, **params):
        return self.repo.execute(operation, params)

    def send(self, **extra):
        return self.call("send", **dict({"user_id": self.a["id"], "conversation_id": self.direct["id"], "body": "Olá!", "client_id": "test-msg-001"}, **extra))

    def test_private_is_unique_for_pair(self):
        other = self.call("create_direct", user_id=self.b["id"], other_id=self.a["id"])
        self.assertEqual(self.direct["id"], other["id"])

    def test_private_rejects_self(self):
        with self.assertRaises(APIError):
            self.call("create_direct", user_id=self.a["id"], other_id=self.a["id"])

    def test_message_and_event_are_persistent(self):
        msg = self.send()
        self.repo.close()
        self.repo = Repository(self.path)
        items = self.call("messages", user_id=self.b["id"], conversation_id=self.direct["id"])["items"]
        self.assertEqual(items[0], msg)
        self.assertEqual(self.call("events", after=0)[-1]["message"]["id"], msg["id"])

    def test_idempotency_prevents_duplicate(self):
        self.assertEqual(self.send(), self.send())
        self.assertEqual(len(self.call("messages", user_id=self.a["id"], conversation_id=self.direct["id"])["items"]), 1)

    def test_idempotency_rejects_changed_body(self):
        self.send()
        with self.assertRaises(APIError) as e:
            self.send(body="Outro conteúdo")
        self.assertEqual(e.exception.status, 409)

    def test_non_member_cannot_read_or_send(self):
        for op, params in [("messages", {}), ("send", {"body": "segredo", "client_id": "forbidden-1"})]:
            with self.assertRaises(APIError) as e:
                self.call(op, user_id=self.c["id"], conversation_id=self.direct["id"], **params)
            self.assertEqual(e.exception.status, 403)

    def test_group_persists_name_and_participants(self):
        group = self.call("create_group", user_id=self.a["id"], name="Equipe", member_ids=[self.b["id"], self.c["id"], self.a["id"]])
        self.assertEqual(group["name"], "Equipe")
        self.assertEqual(len(group["members"]), 3)

    def test_invalid_group_rolls_back(self):
        before = self.call("latest")
        with self.assertRaises(APIError):
            self.call("create_group", user_id=self.a["id"], name="Equipe", member_ids=[99999])
        self.assertEqual(self.call("latest"), before)

    def test_invalid_message_does_not_emit_event(self):
        before = self.call("latest")
        for body in [" ", "x" * 4001]:
            with self.assertRaises(APIError):
                self.send(body=body)
        self.assertEqual(self.call("latest"), before)

    def test_cursor_pagination_has_no_gaps(self):
        for i in range(7):
            self.send(client_id=f"pagination-{i}")
        ids, after = [], 0
        while True:
            page = self.call("messages", user_id=self.a["id"], conversation_id=self.direct["id"], after=after, limit=3)
            ids.extend(m["id"] for m in page["items"])
            after = page["next_after"]
            if not page["has_more"]:
                break
        self.assertEqual(len(ids), 7)
        self.assertEqual(len(set(ids)), 7)

    def test_session_expiration_and_revocation(self):
        self.call("session_create", token_hash=token_hash("sessao-a"), user_id=self.a["id"], expires=time.time()+100)
        self.assertIsNotNone(self.call("session_get", token_hash=token_hash("sessao-a")))
        self.call("session_delete", token_hash=token_hash("sessao-a"))
        self.assertIsNone(self.call("session_get", token_hash=token_hash("sessao-a")))
        self.call("session_create", token_hash=token_hash("expirada"), user_id=self.a["id"], expires=time.time()-1)
        self.assertIsNone(self.call("session_get", token_hash=token_hash("expirada")))


if __name__ == "__main__":
    unittest.main()
