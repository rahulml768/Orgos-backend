"""Tenant-scoped documents with compare-and-swap edits; no silent write failures."""
# Required, not style: this class defines a method called `list`, so on Python before 3.14 a
# later annotation `list[dict]` reads that METHOD, raises at import, and the whole server
# fails to start (it did, on Render). Lazy annotations make every version agree.
from __future__ import annotations

from datetime import datetime, timezone
from app.db.base_repository import BaseRepository
from app.core.exceptions import AppException


class FoundationConflict(RuntimeError):
    pass


class MarketingFoundationRepository(BaseRepository):
    def __init__(self):
        super().__init__('marketing_foundation')

    def _run(self, query):
        try:
            return query.execute().data or []
        except Exception as exc:
            if getattr(exc, 'code', None) in ('42P01', 'PGRST205'):
                raise AppException(503, 'FOUNDATION_NOT_READY',
                                   'Marketing foundation is not set up on this server yet (migration 127).') from exc
            raise

    def list(self, company_id: str) -> list[dict]:
        return self._run(self._db.table(self._table).select('*').eq('company_id', company_id))

    def prepare(self, company_id: str, documents: list[dict], user_id: str) -> list[dict]:
        # Concurrent preparation and repeated clicks must preserve existing edits.
        rows = [dict(doc, company_id=company_id, updated_by=user_id) for doc in documents]
        self._run(self._db.table(self._table).upsert(
            rows, on_conflict='company_id,document_key', ignore_duplicates=True,
        ))
        return self.list(company_id)

    def save(self, company_id: str, key: str, content: str, version: int, user_id: str) -> dict:
        current = next((r for r in self.list(company_id) if r['document_key'] == key), None)
        if not current or current['version'] != version:
            raise FoundationConflict('This document changed. Reload before saving your edit.')
        sources = [s for s in current.get('sources', []) if s.get('kind') != 'founder_edit']
        sources.append({'kind': 'founder_edit', 'label': 'Workspace editor', 'user_id': user_id})
        rows = self._run(self._db.table(self._table).update({
            'content': content, 'sources': sources, 'status': 'reviewed',
            'version': version + 1, 'updated_at': datetime.now(timezone.utc).isoformat(),
            'updated_by': user_id,
        }).eq('company_id', company_id).eq('document_key', key).eq('version', version))
        if not rows:
            raise FoundationConflict('This document changed. Reload before saving your edit.')
        return rows[0]

    def replace_draft(self, company_id: str, document: dict, expected_version: int) -> None:
        # Automatic research may improve drafts, never replace reviewed human edits.
        self._run(self._db.table(self._table).update({
            'content': document['content'], 'sources': document['sources'],
            'version': expected_version + 1, 'updated_at': datetime.now(timezone.utc).isoformat(),
        }).eq('company_id', company_id).eq('document_key', document['document_key'])
          .eq('version', expected_version).eq('status', 'draft'))

    def job(self, company_id: str) -> dict | None:
        rows = self._run(self._db.table('marketing_foundation_jobs').select('*').eq('company_id', company_id))
        return rows[0] if rows else None

    def enqueue(self, company_id: str) -> None:
        self._run(self._db.table('marketing_foundation_jobs').upsert(
            {'company_id': company_id}, on_conflict='company_id', ignore_duplicates=True))

    def claim_job(self, job: dict) -> dict | None:
        rows = self._run(self._db.table('marketing_foundation_jobs').update({
            'status': 'running', 'attempts': job['attempts'] + 1, 'version': job['version'] + 1,
            'updated_at': datetime.now(timezone.utc).isoformat(), 'error': None,
        }).eq('company_id', job['company_id']).eq('version', job['version']))
        return rows[0] if rows else None

    def finish_job(self, job: dict, status: str, stage: str, error: str = '') -> None:
        self._run(self._db.table('marketing_foundation_jobs').update({
            'status': status, 'stage': stage, 'error': error[:500] or None,
            'version': job['version'] + 1, 'updated_at': datetime.now(timezone.utc).isoformat(),
        }).eq('company_id', job['company_id']).eq('version', job['version']))

    def progress_job(self, job: dict, stage: str) -> None:
        rows = self._run(self._db.table('marketing_foundation_jobs').update({
            'stage': stage, 'updated_at': datetime.now(timezone.utc).isoformat(),
        }).eq('company_id', job['company_id']).eq('version', job['version']).eq('status', 'running'))
        if not rows:
            raise FoundationConflict('Setup lease was superseded')

    def retry_job(self, company_id: str) -> None:
        job = self.job(company_id)
        if not job:
            self.enqueue(company_id)
        elif job['status'] == 'failed':
            self._run(self._db.table('marketing_foundation_jobs').update({
                'status': 'queued', 'attempts': 0, 'stage': 'research', 'error': None,
                'version': job['version'] + 1, 'updated_at': datetime.now(timezone.utc).isoformat(),
            }).eq('company_id', company_id).eq('version', job['version']).eq('status', 'failed'))
