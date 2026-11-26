"""A small in-memory stand-in for the Supabase client, for services that only filter,
upsert and update. Enough of the query builder to exercise real selection logic."""
import copy
from types import SimpleNamespace


def _field(row: dict, key: str):
    # `payload->>work_id` reads a key inside a json column, as PostgREST does.
    if "->>" in key:
        column, inner = key.split("->>", 1)
        value = (row.get(column) or {}).get(inner)
        return None if value is None else str(value)
    return row.get(key)


class Query:
    def __init__(self, db, table):
        self.db, self.name = db, table
        self.filters, self.values, self.upserting, self.inserting = [], None, None, None

    def select(self, *_a): return self
    def order(self, *_a, **_k): return self
    def limit(self, *_a): return self

    def eq(self, key, value):
        self.filters.append(lambda r: _field(r, key) == value)
        return self

    def neq(self, key, value):
        self.filters.append(lambda r: _field(r, key) != value)
        return self

    def in_(self, key, values):
        self.filters.append(lambda r: _field(r, key) in values)
        return self

    def gte(self, key, value):
        self.filters.append(lambda r: _field(r, key) is not None and str(_field(r, key)) >= value)
        return self

    def lte(self, key, value):
        self.filters.append(lambda r: _field(r, key) is not None and str(_field(r, key)) <= value)
        return self

    def is_(self, key, value):
        assert value == "null"
        self.filters.append(lambda r: _field(r, key) is None)
        return self

    def lt(self, key, value):
        self.filters.append(lambda r: _field(r, key) is not None and str(_field(r, key)) < value)
        return self

    def or_(self, conditions: str):
        """PostgREST's `or`: "col.is.null,col.neq.x" - any one of them holds. Only the
        operators the code uses (is.null, eq, neq) are understood; anything else fails loudly."""
        tests = []
        for cond in conditions.split(","):
            key, op, value = cond.split(".", 2)
            if op == "is" and value == "null":
                tests.append(lambda r, k=key: _field(r, k) is None)
            elif op == "eq":
                tests.append(lambda r, k=key, v=value: _field(r, k) == v)
            elif op == "neq":
                tests.append(lambda r, k=key, v=value: _field(r, k) is not None and _field(r, k) != v)
            else:
                raise AssertionError(f"fake_supabase.or_ does not know {op!r}")
        self.filters.append(lambda r: any(t(r) for t in tests))
        return self

    def update(self, values):
        self.values = values
        return self

    def insert(self, row):
        self.inserting = row
        return self

    def upsert(self, row, **kwargs):
        self.upserting = (row, kwargs)
        return self

    def execute(self):
        rows = self.db.tables.setdefault(self.name, [])
        if self.inserting is not None:
            new = {**copy.deepcopy(self.inserting), "id": f"{self.name}-{len(rows)}"}
            rows.append(new)
            return SimpleNamespace(data=[copy.deepcopy(new)])
        if self.upserting:
            row, kwargs = self.upserting
            keys = kwargs["on_conflict"].split(",")
            if any(all(r.get(k) == row.get(k) for k in keys) for r in rows):
                assert kwargs.get("ignore_duplicates") is True
                return SimpleNamespace(data=[])
            new = {**copy.deepcopy(row), "id": f"{self.name}-{len(rows)}",
                   "created_at": "2026-09-25T10:00:00+00:00"}
            rows.append(new)
            return SimpleNamespace(data=[copy.deepcopy(new)])
        matched = [r for r in rows if all(f(r) for f in self.filters)]
        if self.values is not None:
            for r in matched:
                r.update(self.values)
        return SimpleNamespace(data=copy.deepcopy(matched))


class DB:
    def __init__(self):
        self.tables: dict[str, list] = {}

    def table(self, name):
        return Query(self, name)
