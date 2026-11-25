"""The founder's own documents - a pitch deck, a pricing sheet, a sales one-pager - read
into the fact sheet the same way the website is.

The site crawl is the only other way facts get in, and it fails exactly where it matters
most: a site that refuses crawlers, one whose copy only appears once JavaScript runs, or
one that simply does not say what the plans cost. The founder usually has that written
down somewhere already. This is where they hand it over.

Same rules as the site (see company_knowledge_service.extract_facts): statements the
document makes, quoted, nothing inferred. Two differences, both deliberate:

- NOT STATED lines are dropped. A site is expected to answer a customer's questions, so
  its gaps are worth listing; a pricing sheet that says nothing about refunds is not
  incomplete, it is a pricing sheet.
- The whole text is kept in memory too. The sheet is short by design and sits in every
  prompt; the deeper tools search memory, and a deck's detail belongs there.

The file itself is not stored. What matters is what it says, and the server's disk is
not somewhere a founder's documents should outlive the request that read them.
"""
from __future__ import annotations

import io
import re
from pathlib import Path

from app.core.logger import get_logger

log = get_logger(__name__)

#: What we can read text out of. Images and scans are left out on purpose: extracting
#: nothing from a scanned PDF and saying so beats an OCR guess at a price.
ALLOWED_SUFFIXES = (".pdf", ".docx", ".pptx", ".txt", ".md", ".csv")
MAX_BYTES = 10 * 1024 * 1024
MAX_TEXT_CHARS = 40000
#: What the knowledge base keeps of one document - every page of anything under MAX_BYTES.
KB_TEXT_CHARS = 5_000_000

MEMORY_TYPE = "company_document"


def safe_filename(name: str) -> str:
    """A filename fit to sit in a fact sheet header: no path, no newlines, no colon at the
    end that would make it read as a header of its own."""
    base = Path(str(name or "")).name
    base = re.sub(r"[\r\n\t]+", " ", base)
    base = re.sub(r"[^\w .()\-&+,]", "", base).strip(" .:")
    return base[:80] or "document"


def extract_text(filename: str, data: bytes, *, limit: int = MAX_TEXT_CHARS) -> str:
    """Plain text from an uploaded document. '' when nothing readable is in it.

    `limit` is MAX_TEXT_CHARS for the fact sheet, whose text goes to a model; the knowledge
    base passes KB_TEXT_CHARS, because searching a long document is the whole point of it."""
    suffix = Path(filename).suffix.lower()
    text = ""
    try:
        if suffix in (".pdf", ".docx", ".txt", ".md"):
            # The résumé reader already handles these four, encrypted PDFs included.
            from app.services.hiring.candidate_document_service import extract_resume_text
            text = extract_resume_text(filename, data, limit=limit, max_pages=None)
        elif suffix == ".pptx":
            from pptx import Presentation
            deck = Presentation(io.BytesIO(data))
            slides: list[str] = []
            for i, slide in enumerate(deck.slides, start=1):
                bits = []
                for shape in slide.shapes:
                    if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
                        bits.append(shape.text_frame.text.strip())
                    if getattr(shape, "has_table", False):
                        for row in shape.table.rows:
                            cells = [c.text.strip() for c in row.cells if c.text.strip()]
                            if cells:
                                bits.append(" | ".join(cells))
                if bits:
                    slides.append(f"Slide {i}:\n" + "\n".join(bits))
            text = "\n\n".join(slides)
        elif suffix == ".csv":
            text = data.decode("utf-8-sig", errors="replace")
    except Exception as e:
        log.warning(f"document text extract failed ({filename}): {e}")
        return ""
    text = re.sub(r"[ \t]+\n", "\n", text or "")
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:limit]


def document_header(filename: str) -> str:
    from app.services.memory.company_knowledge_service import DOCUMENT_TAG
    return f"From {filename} {DOCUMENT_TAG}:"


def ingest(company_id: str, filename: str, data: bytes) -> dict:
    """Read one document into the fact sheet and memory. Raises ValueError with a sentence
    fit to show the founder when the file cannot be used."""
    from app.services.memory.company_knowledge_service import (
        extract_facts, not_stated, write_section,
    )

    name = safe_filename(filename)
    if Path(name).suffix.lower() not in ALLOWED_SUFFIXES:
        raise ValueError("Upload a PDF, Word (.docx), PowerPoint (.pptx), text or CSV file.")
    if not data:
        raise ValueError("That file is empty.")
    if len(data) > MAX_BYTES:
        raise ValueError("That file is over 10 MB - export a smaller version and try again.")

    full_text = extract_text(name, data, limit=KB_TEXT_CHARS)
    text = full_text[:MAX_TEXT_CHARS]
    if not text:
        raise ValueError(
            "We could not find any text in that file. If it is a scan or a picture of a "
            "document, export it as a text PDF and upload that instead.")

    company_name = _company_name(company_id)
    lines = [l for l in extract_facts(company_name, f"document '{name}'", text)
             if not not_stated(l)]
    if not lines:
        raise ValueError(
            "We read the file but found no facts about the company in it - pricing, "
            "plans, who it is for. Try a pricing sheet or a one-pager.")

    # The same filename again replaces its own section: a corrected pricing sheet supersedes
    # the old one rather than sitting beside it with the old prices.
    sheet = write_section(company_id, document_header(name), lines)
    if sheet is None:
        raise ValueError("Something went wrong saving what we read. Try again in a moment.")

    _remember_text(company_id, name, text)
    _index_in_knowledge_base(company_id, name, full_text)
    _close_site_question(company_id, name)
    log.info(f"document[{company_id[:8]}]: {name} -> {len(lines)} facts ({len(text)} chars)")
    return {"filename": name, "facts": lines, "chars": len(text)}


def remove(company_id: str, filename: str) -> bool:
    """Take a document's facts back out of the sheet, and its text out of memory."""
    from app.services.memory.company_knowledge_service import parse_sections, write_section
    from app.db.client import supabase

    name = safe_filename(filename)
    header = document_header(name)
    try:
        row = (supabase.table("companies").select("knowledge")
               .eq("id", company_id).maybe_single().execute())
        current = str(((row.data if row else None) or {}).get("knowledge") or "")
    except Exception as e:
        log.warning(f"document remove: knowledge unreadable for {company_id}: {e}")
        return False
    if not any(h == header for h, _ls in parse_sections(current)[1]):
        return False
    # An empty section is dropped when the sheet is written back out.
    if write_section(company_id, header, [], current=current) is None:
        return False
    _forget_text(company_id, name)
    try:
        from app.services.knowledge_base.store import PostgresKnowledgeStore
        PostgresKnowledgeStore().delete_document(company_id, _kb_key(name))
    except Exception as e:  # noqa: BLE001 - the fact sheet is already updated
        log.warning(f"document remove: knowledge base not updated for {name}: {e}")
    return True


def _kb_key(name: str) -> str:
    """The document's identity in the knowledge base: the same file name uploaded again is
    a new version of the same document."""
    return f"upload:{name}"


def _index_in_knowledge_base(company_id: str, name: str, text: str) -> None:
    """The WHOLE text, versioned and chunked, for search - the memory row above keeps only
    its first 8,000 characters. In the background: a long document is many embeddings, and
    the founder's upload should not wait on them."""
    import threading

    def run():
        try:
            from app.services.knowledge_base.ingest import ingest_text
            ingest_text(company_id, _kb_key(name), name, text,
                        mime=Path(name).suffix.lower().lstrip(".") or None, created_by="founder_upload")
        except Exception as e:  # noqa: BLE001 - logged in ingest; the upload itself succeeded
            log.warning(f"document[{company_id[:8]}]: {name} not indexed for search: {e}")

    threading.Thread(target=run, name=f"kb-ingest-{name[:20]}", daemon=True).start()


def _memory_title(name: str) -> str:
    return f"Company document {name}"


def _remember_text(company_id: str, name: str, text: str) -> None:
    from app.repositories.memory_repository import MemoryRepository

    repo = MemoryRepository()
    _forget_text(company_id, name, repo=repo)
    try:
        repo.save(company_id, MEMORY_TYPE, title=_memory_title(name),
                  content=text[:8000], source="founder_upload", permanent=True)
    except Exception as e:
        log.warning(f"document text not kept in memory ({name}): {e}")


def _forget_text(company_id: str, name: str, *, repo=None) -> None:
    from app.repositories.memory_repository import MemoryRepository

    repo = repo or MemoryRepository()
    prefix = _memory_title(name) + ":"
    try:
        old = [r["id"] for r in repo.get_by_type(company_id, MEMORY_TYPE, limit=100)
               if str(r.get("content") or "").startswith(prefix) and r.get("id")]
        repo.delete_ids(old)
    except Exception as e:
        log.debug(f"old document memory not cleared ({name}): {e}")


def _close_site_question(company_id: str, name: str) -> None:
    """"We could not read your site - can you paste what it says?" is answered by this."""
    try:
        from app.repositories.open_question_repository import OpenQuestionRepository

        repo = OpenQuestionRepository()
        for q in repo.unanswered(company_id, limit=20):
            if q.get("subject_kind") == "company_site":
                repo.answer(q["id"], company_id, f"Uploaded {name}")
    except Exception as e:
        log.debug(f"site question not closed after upload: {e}")


def _company_name(company_id: str) -> str:
    from app.db.client import supabase
    try:
        row = (supabase.table("companies").select("name")
               .eq("id", company_id).maybe_single().execute())
        return str(((row.data if row else None) or {}).get("name") or "")
    except Exception:
        return ""
