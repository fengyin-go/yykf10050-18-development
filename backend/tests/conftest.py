"""每个测试用独立 SQLite 文件，避免导入用例互相污染示例数据。"""
from __future__ import annotations

import json
import sqlite3

import pytest

from app.seed import SEED_ROWS
from app.store import store


@pytest.fixture()
def fresh_store(tmp_path, monkeypatch):
    store.path = tmp_path / "workbench.sqlite3"
    store.path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(store.path) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
        )
        db.executemany(
            "INSERT OR IGNORE INTO modules VALUES (?,?)",
            [
                (name, json.dumps(rows, ensure_ascii=False))
                for name, rows in SEED_ROWS.items()
            ],
        )
    yield store
