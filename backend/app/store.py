"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS


class Transaction:
    """一个连接、一把写锁，跨多个模块读写，最后统一提交或整体丢弃。"""

    def __init__(self, db):
        self.db = db
        self.records: dict[str, list] = {}
        self.dirty: set[str] = set()

    def load(self, module: str) -> list:
        if module not in self.records:
            row = self.db.execute(
                "SELECT records FROM modules WHERE name=?", (module,)
            ).fetchone()
            self.records[module] = json.loads(row[0]) if row else []
        return self.records[module]


# 当前请求的组合事务；服务层不直接使用，统一走 store.transaction / store.edit。
TRANSACTIONS: ContextVar[Transaction | None] = ContextVar(
    "workbench_transaction", default=None
)


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_edit", default=None)
        with closing(self.connect()) as db, db:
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

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def transaction(self):
        """组合事务：一次拿锁，多模块写入，全成或全不成。可安全嵌套（内层直接复用外层）。"""
        outer = TRANSACTIONS.get()
        if outer is not None:
            yield outer
            return
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            tx = Transaction(db)
            TRANSACTIONS.set(tx)
            try:
                yield tx
                for module in tx.dirty:
                    db.execute(
                        "INSERT INTO modules (name, records) VALUES (?,?) "
                        "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
                        (module, json.dumps(tx.records[module], ensure_ascii=False)),
                    )
            finally:
                TRANSACTIONS.set(None)

    @contextmanager
    def edit(self, module):
        tx = TRANSACTIONS.get()
        if tx is not None:
            records = tx.load(module)
            tx.dirty.add(module)
            token = self.active.set((None, module, records))
            try:
                yield
            finally:
                self.active.reset(token)
            return
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = self.read(db, module)
            token = self.active.set((db, module, records))
            try:
                yield
                db.execute(
                    "INSERT INTO modules (name, records) VALUES (?,?) "
                    "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
                    (module, json.dumps(records, ensure_ascii=False)),
                )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def rows(self, module):
        active = self.active.get()
        if active:
            db, current, records = active
            if module == current:
                return records
            tx = TRANSACTIONS.get()
            if tx is not None:
                return tx.load(module)
            return self.read(db, module)
        tx = TRANSACTIONS.get()
        if tx is not None:
            return tx.load(module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        tx = TRANSACTIONS.get()
        if tx is not None:
            modules = []
            for key in self.module_names():
                rows = tx.load(key)
                modules.append(self._summary(key, rows))
            return self._overview_payload(modules)
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                modules.append(self._summary(key, json.loads(encoded)))
        return self._overview_payload(modules)

    @staticmethod
    def _summary(name, rows):
        return dict(
            name=name,
            created=len(rows),
            pending=sum(bool(r.get("pending")) for r in rows),
            abnormal=sum(bool(r.get("abnormal")) for r in rows),
        )

    @staticmethod
    def _overview_payload(modules):
        modules = sorted(modules, key=lambda item: item["name"])
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
