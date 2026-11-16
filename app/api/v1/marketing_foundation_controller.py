from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from uuid import UUID
from app.core.dependencies import get_current_user_with_session, get_rbac_context
from app.core.response import success
from app.repositories.marketing_foundation_repository import MarketingFoundationRepository, FoundationConflict
from app.services.departments.marketing_foundation import DOCUMENTS, prepare

router = APIRouter(prefix='/marketing/foundation', tags=['marketing'])


def access(auth: dict, rbac: dict, *, write: bool = False) -> str:
    if rbac.get('is_full_access'):
        return auth['session']['active_company_id']
    allowed = [d for d in rbac.get('departments', []) if str(d.get('name') or '').lower() == 'marketing']
    if not allowed or (write and not any(d.get('authority_type') == 'head' for d in allowed)):
        raise HTTPException(403, 'Marketing authority required' if write else 'Marketing access required')
    return auth['session']['active_company_id']


def view(rows, rbac, setup=None):
    return {'documents': [dict(row, title=DOCUMENTS[row['document_key']]) for row in
                         sorted(rows, key=lambda row: list(DOCUMENTS).index(row['document_key']))],
            'setup': setup,
            'can_edit': bool(rbac.get('is_full_access') or any(
                str(d.get('name') or '').lower() == 'marketing' and d.get('authority_type') == 'head'
                for d in rbac.get('departments', [])))}


@router.get('')
def get_foundation(auth: dict = Depends(get_current_user_with_session), rbac: dict = Depends(get_rbac_context)):
    company_id = access(auth, rbac)
    repo = MarketingFoundationRepository()
    data = view(repo.list(company_id), rbac, repo.job(company_id))
    from app.services.departments.marketing_setup_progress import connections
    data['connections'] = connections(company_id)
    return success(data=data)


class PrepareDocuments(BaseModel):
    company_id: UUID


def same_workspace(company_id: str, expected: UUID) -> None:
    if str(company_id) != str(expected):
        raise HTTPException(409, 'Active workspace changed. Reload before editing Marketing documents.')


@router.post('/prepare')
def prepare_foundation(body: PrepareDocuments, auth: dict = Depends(get_current_user_with_session), rbac: dict = Depends(get_rbac_context)):
    company_id = access(auth, rbac, write=True)
    same_workspace(company_id, body.company_id)
    return success(data=view(prepare(company_id, auth['user_id']), rbac,
                             MarketingFoundationRepository().job(company_id)))


@router.post('/retry')
def retry_setup(body: PrepareDocuments, auth: dict = Depends(get_current_user_with_session),
                rbac: dict = Depends(get_rbac_context)):
    company_id = access(auth, rbac, write=True)
    same_workspace(company_id, body.company_id)
    repo = MarketingFoundationRepository()
    repo.retry_job(company_id)
    from app.services.departments.marketing_setup import enqueue
    enqueue(company_id)
    return success(data=view(repo.list(company_id), rbac, repo.job(company_id)))


class EditDocument(BaseModel):
    company_id: UUID
    content: str = Field(max_length=30000)  # migration 148; marketing_setup.STORED_CHARS
    version: int = Field(ge=1)


@router.patch('/{key}')
def edit_document(key: str, body: EditDocument, auth: dict = Depends(get_current_user_with_session),
                  rbac: dict = Depends(get_rbac_context)):
    company_id = access(auth, rbac, write=True)
    same_workspace(company_id, body.company_id)
    if key not in DOCUMENTS:
        raise HTTPException(404, 'Unknown Marketing document')
    try:
        row = MarketingFoundationRepository().save(company_id, key, body.content, body.version, auth['user_id'])
    except FoundationConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    return success(data=dict(row, title=DOCUMENTS[key]))
