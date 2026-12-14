"""One-use, short-lived PKCE transactions for direct sign-in on one Zebra host."""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from daylily_auth_cognito.browser import Transaction


class LoginTransactions:
    """The broker owns hosted sign-in state. Only standalone Cognito uses this store."""

    def __init__(self, state_dir: Path):
        private = state_dir / "cognito"
        private.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = private / "login-v4.sqlite3"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS pending (key TEXT PRIMARY KEY, data TEXT NOT NULL, expiry INTEGER NOT NULL)"
            )

    def put(self, key: str, transaction: Transaction) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM pending WHERE expiry <= ?", (int(time.time()),))
            db.execute(
                "INSERT INTO pending VALUES (?, ?, ?)",
                (key, json.dumps(asdict(transaction)), transaction.expires_at),
            )

    def take(self, key: str) -> Transaction | None:
        with closing(sqlite3.connect(self.path)) as db, db:
            row = db.execute("DELETE FROM pending WHERE key = ? RETURNING data", (key,)).fetchone()
        if row is None:
            return None
        fields = json.loads(row[0])
        for name in ("provider", "scopes"):
            fields[name] = tuple(fields[name])
        return Transaction(**fields)
