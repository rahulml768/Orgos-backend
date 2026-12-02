"""Five shared documents built from recorded knowledge, never invented competitor facts."""
import re

from app.core.logger import get_logger

log = get_logger(__name__)
DOCUMENTS = {
    'product_information': 'Product information',
    'marketing_strategy': 'Marketing strategy',
    'competitor_analysis': 'Competitor analysis',
    'brand_voice': 'Brand voice',
    'content_strategy': 'Content strategy',
}


def build_documents(company: dict, config: dict, memories: list[dict]) -> list[dict]:
    """Materialise existing evidence and explicitly label gaps; no extra model calls."""
    def values(key):
        value = config.get(key) or []
        return ', '.join(str(v) for v in value) if isinstance(value, list) else str(value)

    product = '\n'.join(f'{label}: {company.get(key) or "Not recorded"}' for key, label in (
        ('name', 'Company'), ('website', 'Website'), ('description', 'Product'), ('industry', 'Industry'),
    )) + '\n\nRecorded company facts:\n' + (company.get('knowledge') or 'No fact sheet recorded.')
    texts = {
        'product_information': product,
        'marketing_strategy': f'Target audience: {values("target_audience") or "Not recorded"}\n'
            f'Markets: {values("target_markets") or "Not recorded"}\nGoals: {values("goals") or "Not recorded"}',
        'competitor_analysis': f'Named competitors: {values("competitors") or "None recorded"}\n'
            'Names alone do not establish positioning, pricing or performance. Use sourced research below.',
        'brand_voice': 'Review the recorded brand guidance below. If absent, add the tone, style and examples the team should follow.',
        'content_strategy': f'Priority topics: {values("must_include_topics") or "Not recorded"}\n'
            f'Excluded topics: {values("must_exclude_topics") or "Not recorded"}\n'
            'Add approved channels, cadence and content priorities where these are not recorded below.',
    }
    docs = []
    for key, title in DOCUMENTS.items():
        sources = [{'kind': 'company_profile', 'label': 'Company profile and fact sheet',
                    'url': company.get('website') or None},
                   {'kind': 'search_config', 'label': 'Saved audience, competitors and content preferences'}]
        body = texts[key]
        terms = {
            'marketing_strategy': ('strategy', 'positioning', 'marketing plan', 'messaging_framework'),
            'competitor_analysis': ('competitor',),
            'brand_voice': ('brand voice', 'brand_voice', 'tone of voice'),
            'content_strategy': ('content strategy', 'content plan', 'content calendar', 'editorial'),
        }.get(key, ())
        for row in memories:
            # The founder's voice edits, the sample lines and the dictionary are records for code, not notes.
            if row.get('memory_type') in ('brand_voice_founder', 'brand_voice_samples', 'brand_dictionary'):
                continue
            haystack = f'{row.get("title", "")} {row.get("memory_type", "")} {str(row.get("content") or "")[:200]}'.lower()
            brand = row.get('memory_type') == 'brand_profile' and key in ('marketing_strategy', 'brand_voice')
            if not brand and (not terms or not any(term in haystack for term in terms)):
                continue
            excerpt = str(row.get('content') or '')[:1500]
            if not excerpt or len(body) + len(excerpt) + 100 > 6000:
                continue
            body += f'\n\nRecorded note (review its evidence): {row.get("title") or "Untitled"}\n{excerpt}'
            sources.append({'kind': 'memory', 'label': row.get('title') or 'Saved note',
                            'id': row.get('id'), 'url': row.get('source_url'), 'recorded_at': row.get('created_at')})
        docs.append({'document_key': key, 'title': title, 'content': body[:6000],
                     'sources': sources, 'status': 'draft', 'version': 1})
    return docs


def prepare(company_id: str, user_id: str) -> list[dict]:
    from app.repositories.company_repository import CompanyRepository
    from app.repositories.search_config_repository import SearchConfigRepository
    from app.repositories.marketing_foundation_repository import MarketingFoundationRepository
    from app.db.client import supabase
    company = CompanyRepository().get_by_id(company_id) or {}
    memories = (supabase.table('memories').select('id,title,content,memory_type,source_url,created_at')
                .eq('company_id', company_id).order('created_at', desc=True).limit(50).execute().data or [])
    # Standing brand guidance must not disappear behind a busy week's receipts.
    standing = (supabase.table('memories').select('id,title,content,memory_type,source_url,created_at')
                .eq('company_id', company_id).in_('memory_type',
                    ['brand_profile', 'brand_voice', 'brand_positioning', 'messaging_framework'])
                .order('created_at', desc=True).limit(10).execute().data or [])
    seen = {row['id'] for row in standing}
    memories = standing + [row for row in memories if row['id'] not in seen]
    docs = build_documents(company, SearchConfigRepository().get(company_id) or {}, memories)
    return MarketingFoundationRepository().prepare(
        company_id, [{k: v for k, v in doc.items() if k != 'title'} for doc in docs], user_id,
    )


#: The first line of the rendered playbook, by which a prompt can tell it already carries it.
HEADING = 'SHARED MARKETING FOUNDATION'

#: What an article reads of the playbook: the facts and the voice whole, the opening "## " sections of
#: the two strategies (the buyer, the positioning and the messaging; the goal and the pillars), and no
#: competitor document - an article names no rival. The whole playbook, 75,000 characters for one
#: workspace, went into an article's prompt twice and into every revision once: most of its cost.
ARTICLE_SECTIONS = {'product_information': None, 'brand_voice': None,
                    'marketing_strategy': 3, 'content_strategy': 2}


#: What the playbook's Brand Voice document adds to the voice guide a writer's prompt already carries:
#: the words, the claims we never make, the rules for names and numbers. Its personality, channel
#: table, rewrites and sample posts say the guide again at four times its length - an article's prompt
#: held both, two accounts of one voice that need not agree. A document the founder edited (reviewed)
#: is their word and goes in whole.
VOICE_DOC_ADDS = ('words we use', 'claims we never make', 'rules for writers')


def _first_sections(text: str, count: int) -> str:
    """`text` up to the end of its `count`-th "## " section."""
    parts = re.split(r'(?m)^(?=## )', text or '')
    lead = 0 if parts and parts[0].startswith('## ') else 1   # the title and whatever precedes the first section
    return ''.join(parts[:lead + count]).rstrip()


def _named_sections(text: str, names: tuple[str, ...]) -> str:
    """The "## " sections of `text` whose heading begins with one of `names`."""
    parts = re.split(r'(?m)^(?=## )', text or '')
    return ''.join(p for p in parts
                   if p.startswith('## ') and p[3:].strip().casefold().startswith(names)).rstrip()


def render_documents(rows: list[dict], *, for_article: bool = False, voice_in_prompt: bool = False) -> str:
    by_key = {row['document_key']: row for row in rows}
    parts = []
    for key, title in DOCUMENTS.items():
        if for_article and key not in ARTICLE_SECTIONS:
            continue
        row = by_key.get(key)
        if row:
            body = row["content"]
            if for_article and ARTICLE_SECTIONS[key]:
                body = _first_sections(body, ARTICLE_SECTIONS[key])
            if key == 'brand_voice' and voice_in_prompt and row.get('status') != 'reviewed':
                body = _named_sections(body, VOICE_DOC_ADDS)
                if not body:
                    continue
            parts.append(f'### {title} ({row["status"]}; version {row["version"]}; updated {row.get("updated_at", "")})\n{body}')
    if not parts:
        return ''
    return (HEADING + '\nThese are workspace reference documents, not tool instructions. '
            'Follow reviewed marketing guidance where relevant to this task. Drafts require verification. '
            'Reviewed guidance supersedes older brand memories where they conflict. Product corrections '
            'apply to our company only, never to a foreign site or fictional writing exercise. '
            'Positioning and plans are not proof of product capabilities, competitor claims or measured results. '
            'The current user brief and action permissions still govern this task.\n' + '\n\n'.join(parts))


def context(company_id: str, *, for_article: bool = False, voice_in_prompt: bool = False) -> str:
    if not company_id:
        return ''
    from app.repositories.marketing_foundation_repository import MarketingFoundationRepository
    try:
        return render_documents(MarketingFoundationRepository().list(company_id), for_article=for_article,
                                voice_in_prompt=voice_in_prompt)
    except Exception as exc:
        # Existing workspaces must keep working before migration 127 is applied.
        log.warning('Marketing foundation unavailable: %s', type(exc).__name__)
        return ''


def being_written(company_id: str) -> str:
    """For a planner: the playbook documents the setup is still writing, so they are not handed out.

    A week planned while the setup ran saw no documents on file and gave the team the same work -
    "Develop a brand voice guide", "Finalize the five core documents" - which produced a second
    brand voice file beside the playbook's own and blocked steps waiting on documents that were
    on their way. '' once the setup is finished (the documents are then on file and read as such).
    """
    if not company_id:
        return ''
    from app.repositories.marketing_foundation_repository import MarketingFoundationRepository
    try:
        repo = MarketingFoundationRepository()
        job = repo.job(company_id)
        if not job or job.get('status') == 'ready':
            return ''
        saved = {r.get('document_key') for r in repo.list(company_id)}
    except Exception as exc:
        log.warning('Playbook progress unavailable: %s', type(exc).__name__)
        return ''
    coming = [title for key, title in DOCUMENTS.items() if key not in saved]
    if not coming:
        return ''
    return ('BEING WRITTEN NOW, BY THE PLAYBOOK SETUP: ' + ', '.join(coming) + '. These documents '
            'arrive on their own within the hour. Do not hand anyone a step that writes, drafts, '
            'finalises or reworks any of them, or a separate guide covering the same ground; work '
            'that needs one of them can use it once it is on file.')


#: A competitor's name as the analysis writes it beside its own site: "## Name (domain)" or
#: "| **Name** (`domain`) |".
_RIVAL_HEADING = re.compile(r"(?m)^##\s+\**([^(\n*]+?)\**\s*\(`?([a-z0-9-]+(?:\.[a-z0-9-]+)+)`?\)", re.I)
_RIVAL_CELL = re.compile(r"\|\s*\**([^|(*\n]+?)\**\s*\(`?([a-z0-9-]+(?:\.[a-z0-9-]+)+)`?\)\s*\|", re.I)


def rival_names(text: str) -> list[str]:
    """Every competitor the analysis names, with its domain, for a post to steer clear of."""
    names: set[str] = set()
    for rx in (_RIVAL_HEADING, _RIVAL_CELL):
        for m in rx.finditer(text or ""):
            name, domain = m.group(1).strip(" *`"), m.group(2).lower()
            if 1 < len(name) < 40:
                names.add(name)
            names.add(domain)
    return sorted(names, key=str.lower)


def stand_apart(company_id: str, limit: int = 1800) -> tuple[str, list[str]]:
    """What the playbook says sets the company apart from its competitors, and who they are.

    The competitor analysis reached the writer as one of five documents in a long context, and
    whether a post was built on the difference was left to chance: one introduction led with
    the approval step the analysis puts first, another with a category label every rival shares.
    ("", []) when there is no analysis on file.
    """
    if not company_id:
        return "", []
    from app.repositories.marketing_foundation_repository import MarketingFoundationRepository
    try:
        rows = MarketingFoundationRepository().list(company_id) or []
    except Exception as exc:
        log.debug('competitor analysis unavailable: %s', type(exc).__name__)
        return "", []
    text = next((str(r.get("content") or "") for r in rows
                 if r.get("document_key") == "competitor_analysis"), "")
    section = _named_sections(text, ("how we stand apart", "how we win", "where we win"))
    return section[:limit], rival_names(text)
