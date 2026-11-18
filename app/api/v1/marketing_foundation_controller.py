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


def can_edit(rbac) -> bool:
    return bool(rbac.get('is_full_access') or any(
        str(d.get('name') or '').lower() == 'marketing' and d.get('authority_type') == 'head'
        for d in rbac.get('departments', [])))


def view(rows, rbac, setup=None):
    return {'documents': [dict(row, title=DOCUMENTS[row['document_key']]) for row in
                         sorted(rows, key=lambda row: list(DOCUMENTS).index(row['document_key']))],
            'setup': setup,
            'can_edit': can_edit(rbac)}


@router.get('')
def get_foundation(auth: dict = Depends(get_current_user_with_session), rbac: dict = Depends(get_rbac_context)):
    company_id = access(auth, rbac)
    repo = MarketingFoundationRepository()
    from concurrent.futures import ThreadPoolExecutor
    from app.services.departments.marketing_setup_progress import connections
    # Three independent reads, side by side: one after another they were most of the wait
    # for the playbook page, which opens on this call.
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows, job, linked = pool.submit(repo.list, company_id), pool.submit(repo.job, company_id), \
            pool.submit(connections, company_id)
        data = view(rows.result(), rbac, job.result())
        data['connections'] = linked.result()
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


class VoiceAnswer(BaseModel):
    company_id: UUID
    answer: str = Field(max_length=1200)  # founder_voice.MAX_CHARS


@router.get('/voice')
def get_founder_voice(auth: dict = Depends(get_current_user_with_session), rbac: dict = Depends(get_rbac_context)):
    """The three questions only the founder can answer, with their answers so far."""
    from app.services.content import founder_voice
    company_id = access(auth, rbac)
    return success(data={'questions': founder_voice.questions(company_id), 'can_edit': can_edit(rbac),
                         'max_chars': founder_voice.MAX_CHARS})


@router.put('/voice/{key}')
def save_founder_voice(key: str, body: VoiceAnswer, auth: dict = Depends(get_current_user_with_session),
                       rbac: dict = Depends(get_rbac_context)):
    from app.services.content import founder_voice
    company_id = access(auth, rbac, write=True)
    same_workspace(company_id, body.company_id)
    try:
        item = founder_voice.save(company_id, key, body.answer)
    except KeyError:
        raise HTTPException(404, 'Unknown question')
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    return success(data=item)
