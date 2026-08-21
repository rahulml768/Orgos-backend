"""The report itself has to arrive, and only to the company that owns it.

Asked for from the running product: Alex ran an SEO audit from WhatsApp and answered with
the findings, but the HTML report and the spreadsheet stayed on the server behind a login.
On a phone that is a report you do not have - the link needs the app, an account and a
laptop, which is the whole journey WhatsApp exists to remove.

Sending files widens what a chat message can reach, so most of what is tested here is the
narrowing: a path may only ever resolve inside the requesting company's own folder, and
the company is the one we resolved from the SENDER, never anything carried in the artifact.
"""

import pytest

from app.services.content import deliverable_files


@pytest.fixture
def storage(tmp_path, monkeypatch):
    """A storage root with two companies, so "belongs to us" is a real question."""
    monkeypatch.setattr(deliverable_files, "STORAGE_ROOT", tmp_path)
    ours = tmp_path / "co-1" / "rep-1"
    ours.mkdir(parents=True)
    (ours / "audit.html").write_text("<h1>nucleoanalytics</h1>")
    (ours / "keywords.xlsx").write_bytes(b"PK\x03\x04fake")
    theirs = tmp_path / "co-2" / "rep-9"
    theirs.mkdir(parents=True)
    (theirs / "secret.xlsx").write_bytes(b"PK\x03\x04theirs")
    (tmp_path / "outside.txt").write_text("not a deliverable")
    return tmp_path


# ── What may be reached ─────────────────────────────────────────────────────────

def test_our_own_file_resolves(storage):
    assert deliverable_files.resolve("co-1", "rep-1", "audit.html").exists()


def test_another_companys_file_is_not_reachable_with_our_id(storage):
    """The path is built from OUR company id, so their report is simply not there."""
    with pytest.raises(deliverable_files.DeliverableAccessError):
        deliverable_files.resolve("co-1", "rep-9", "secret.xlsx")


@pytest.mark.parametrize("report_id,filename", [
    ("..", "outside.txt"),
    ("rep-1", "../../outside.txt"),
    ("rep-1", "..\\..\\outside.txt"),
    ("../co-2", "rep-9"),
])
def test_nothing_climbs_out_of_the_company_folder(storage, report_id, filename):
    with pytest.raises(deliverable_files.DeliverableAccessError):
        deliverable_files.resolve("co-1", report_id, filename)


def test_an_artifact_url_resolves_to_its_file(storage):
    path = deliverable_files.from_url("co-1", "/api/v1/deliverables/rep-1/keywords.xlsx")
    assert path and path.name == "keywords.xlsx"


def test_an_external_link_is_not_a_file(storage):
    """A Google Slides deliverable has no bytes to send. Not an error - just not a file."""
    assert deliverable_files.from_url("co-1", "https://docs.google.com/d/abc") is None


def test_a_crafted_url_resolves_to_nothing_rather_than_to_something_else(storage):
    assert deliverable_files.from_url("co-1", "/api/v1/deliverables/../co-2/secret.xlsx") is None


# ── What WhatsApp will actually carry ───────────────────────────────────────────

@pytest.fixture
def meta(monkeypatch, storage):
    """Meta's upload endpoint, recording what type each file was declared as."""
    import app.messaging.adapters.whatsapp as wa

    uploads: list[dict] = []

    class Res:
        status_code = 200
        content = b"{}"

        def json(self):
            return {"id": f"media-{len(uploads)}"}

    def post(url, **kw):
        uploads.append({"type": (kw.get("data") or {}).get("type"),
                        "name": (kw.get("files") or {}).get("file", ("",))[0]})
        return Res()

    monkeypatch.setattr(wa, "configured", lambda: True)
    monkeypatch.setattr(wa.httpx, "post", post)
    return wa, uploads


def test_a_spreadsheet_keeps_its_real_type(meta, storage):
    wa, uploads = meta
    path = storage / "co-1" / "rep-1" / "keywords.xlsx"
    assert wa.upload_media(path, deliverable_files.media_type("keywords.xlsx"))
    assert uploads[0]["type"].endswith("spreadsheetml.sheet")


def test_an_html_report_goes_as_plain_text_but_keeps_its_name(meta, storage):
    """Meta rejects text/html outright. The bytes and the filename are unchanged, so the
    phone still saves audit.html and still opens it in a browser."""
    wa, uploads = meta
    path = storage / "co-1" / "rep-1" / "audit.html"
    assert wa.upload_media(path, deliverable_files.media_type("audit.html"))
    assert uploads[0]["type"] == "text/plain"
    assert uploads[0]["name"] == "audit.html"


def test_a_type_whatsapp_refuses_is_not_uploaded_at_all(meta, storage):
    """Discovering this at upload time wastes the upload; the answer is knowable first."""
    wa, uploads = meta
    png = storage / "co-1" / "rep-1" / "chart.png"
    png.write_bytes(b"\x89PNG")
    assert wa.upload_media(png, "image/png") == ""
    assert uploads == []


def test_an_oversized_file_is_refused_before_the_upload(meta, storage, monkeypatch):
    wa, uploads = meta
    monkeypatch.setattr(wa, "_MAX_DOCUMENT_BYTES", 8)
    path = storage / "co-1" / "rep-1" / "audit.html"
    assert wa.upload_media(path, "text/plain") == ""
    assert uploads == []


def test_a_missing_file_is_not_an_exception(meta, storage):
    wa, _ = meta
    assert wa.upload_media(storage / "co-1" / "rep-1" / "gone.xlsx", "text/plain") == ""


# ── The gateway's side ──────────────────────────────────────────────────────────

def _msg(sent):
    from app.messaging.events import InboundMessage, MessageKind, Platform
    return InboundMessage(
        platform=Platform.WHATSAPP, workspace_id="pn", user_id="917307835248",
        channel_id="917307835248", text="audit the site", kind=MessageKind.DIRECT,
        thread_id="917307835248", event_id="wamid.1",
        send_file=lambda path, name: sent.append(name),
    )


def test_the_files_a_turn_produced_are_attached(storage):
    from app.messaging.gateway import MessagingGateway

    sent: list[str] = []
    actions = [{"files": [
        {"name": "audit.html", "url": "/api/v1/deliverables/rep-1/audit.html"},
        {"name": "keywords.xlsx", "url": "/api/v1/deliverables/rep-1/keywords.xlsx"},
    ]}]
    MessagingGateway._send_files({"id": "co-1"}, _msg(sent), actions)
    assert sent == ["audit.html", "keywords.xlsx"]


def test_the_same_deliverable_named_twice_is_sent_once(storage):
    """Several agents in one run re-export the same file. Two copies of one report in a
    chat is the kind of noise that makes people stop opening the messages."""
    from app.messaging.gateway import MessagingGateway

    sent: list[str] = []
    actions = [
        {"files": [{"name": "audit.html", "url": "/api/v1/deliverables/rep-1/audit.html"}]},
        {"files": [{"name": "audit.html", "url": "/api/v1/deliverables/rep-1/audit.html"}]},
    ]
    MessagingGateway._send_files({"id": "co-1"}, _msg(sent), actions)
    assert sent == ["audit.html"]


def test_a_file_belonging_to_another_company_is_never_attached(storage):
    """The url is data from a run; the company is not. Only the company decides the path."""
    from app.messaging.gateway import MessagingGateway

    sent: list[str] = []
    actions = [{"files": [{"name": "secret.xlsx",
                           "url": "/api/v1/deliverables/rep-9/secret.xlsx"}]}]
    MessagingGateway._send_files({"id": "co-1"}, _msg(sent), actions)
    assert sent == []


def test_one_failing_file_does_not_stop_the_rest(storage):
    from app.messaging.events import InboundMessage, MessageKind, Platform
    from app.messaging.gateway import MessagingGateway

    sent: list[str] = []

    def flaky(path, name):
        if name == "audit.html":
            raise RuntimeError("upload died")
        sent.append(name)

    msg = InboundMessage(
        platform=Platform.WHATSAPP, workspace_id="pn", user_id="9", channel_id="9",
        text="x", kind=MessageKind.DIRECT, thread_id="9", event_id="e", send_file=flaky)
    actions = [{"files": [
        {"name": "audit.html", "url": "/api/v1/deliverables/rep-1/audit.html"},
        {"name": "keywords.xlsx", "url": "/api/v1/deliverables/rep-1/keywords.xlsx"},
    ]}]
    MessagingGateway._send_files({"id": "co-1"}, msg, actions)
    assert sent == ["keywords.xlsx"]


def test_a_turn_that_produced_nothing_sends_nothing(storage):
    from app.messaging.gateway import MessagingGateway

    sent: list[str] = []
    MessagingGateway._send_files({"id": "co-1"}, _msg(sent), [{"type": "answer"}])
    assert sent == []
