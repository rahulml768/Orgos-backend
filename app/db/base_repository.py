from abc import ABC
from typing import TypeVar, Generic, Optional
from uuid import UUID
from app.db.client import supabase

T = TypeVar("T")


class BaseRepository(ABC, Generic[T]):

    def __init__(self, table_name: str):
        self._table = table_name
        self._db = supabase

    def get_by_id(self, id: UUID) -> Optional[T]:
        result = self._db.table(self._table).select("*").eq("id", str(id)).maybe_single().execute()
        # maybe_single() returns None (not an object with .data) when zero rows match
        return result.data if result else None

    def get_all(self) -> list[T]:
        result = self._db.table(self._table).select("*").execute()
        return result.data or []

    def create(self, data: dict) -> T:
        result = self._db.table(self._table).insert(data).execute()
        return result.data[0]

    def create_many(self, rows: list[dict]) -> list[T]:
        """Insert several rows in ONE round trip. A team of 28 people written one call at a time
        was 28 sequential trips to the database - the biggest part of the install wait."""
        if not rows:
            return []
        return self._db.table(self._table).insert(rows).execute().data

    def update(self, id: UUID, data: dict) -> T:
        result = self._db.table(self._table).update(data).eq("id", str(id)).execute()
        return result.data[0]

    def delete(self, id: UUID) -> bool:
        self._db.table(self._table).delete().eq("id", str(id)).execute()
        return True

    def find_one(self, **filters) -> Optional[T]:
        query = self._db.table(self._table).select("*")
        for key, value in filters.items():
            query = query.eq(key, value)
        result = query.maybe_single().execute()
        # maybe_single() returns None (not an object with .data) when zero rows match
        return result.data if result else None

    def find_many(self, **filters) -> list[T]:
        query = self._db.table(self._table).select("*")
        for key, value in filters.items():
            query = query.eq(key, value)
        result = query.execute()
        return result.data or []
