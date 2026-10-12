"""The welcome email reaches founders who finish onboarding before the site is read, and an
uploaded logo outlives the deploy that wipes the disk - and the site re-read after it."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.services.company import brand_logo_service as logos
from app.services.company.onboarding_service import OnboardingService


# ── welcome email ────────────────────────────────────────────────────────────

class Companies:
    """Just enough of the companies table: one row, select / update with eq filters."""

    def __init__(self, **row):
        self.row = {"name": "Acme", "owner_id": "u1", "welcome_email_sent": False,
                    "onboarding_completed": True, **row}
        self.updates = []

    def table(self, _name):
        db = self

        class Q:
            def __init__(self):
                self.values, self.filters = None, {}

            def select(self, *_a):
                return self

            def maybe_single(self):
                return self

            def update(self, values):
                self.values = values
                return self

            def eq(self, key, value):
                self.filters[key] = value
                return self

            def execute(self):
                if self.values is None:
                    return SimpleNamespace(data=dict(db.row))
                matched = all(db.row.get(k, v) == v for k, v in self.filters.items()
                              if k != "id")
                if not matched:
                    return SimpleNamespace(data=[])
                db.row.update(self.values)
                db.updates.append(dict(self.values))
                return SimpleNamespace(data=[dict(db.row)])
        return Q()


def _send(db, status, *, research_done, sent=True):
    send = MagicMock(return_value=sent)

    async def fake_send(*a, **k):
        return send(*a, **k)

    with patch("app.db.client.supabase", db), \
         patch("app.repositories.user_repository.UserRepository") as U, \
         patch("app.services.company.onboarding_learned_service.learned",
               return_value={"status": status, "site": "https://acme.com",
                             "facts": [{"label": "Product", "value": "x", "stated": True}],
                             "gaps": ["Pricing"]}), \
         patch("app.core.email.send_welcome_email", side_effect=fake_send):
        U.return_value.get_by_user_id.return_value = {"email": "f@acme.com", "first_name": "Asha"}
        OnboardingService._send_welcome_once("co-1", research_done=research_done)
    return send


def test_completion_mid_crawl_holds_and_research_end_sends():
    db = Companies()
    assert not _send(db, "working", research_done=False).called
    assert db.row["welcome_email_sent"] is False
    sent = _send(db, "ready", research_done=True)
    assert sent.called and db.row["welcome_email_sent"] is True


def test_research_end_before_completion_waits_for_completion():
    db = Companies(onboarding_completed=False)
    assert not _send(db, "ready", research_done=True).called
    db.row["onboarding_completed"] = True
    assert _send(db, "ready", research_done=False).called


def test_an_unreadable_site_still_gets_a_plain_welcome_once_research_ends():
    db = Companies()
    send = _send(db, "working", research_done=True)
    assert send.called
    learned = send.call_args.kwargs["learned"]
    assert learned["site"] == "" and learned["facts"] == []


def test_never_sent_twice():
    db = Companies()
    assert _send(db, "ready", research_done=False).called
    assert not _send(db, "ready", research_done=True).called


def test_a_failed_send_releases_the_flag():
    db = Companies()
    _send(db, "ready", research_done=False, sent=False)
    assert db.row["welcome_email_sent"] is False


def test_the_research_thread_tries_the_welcome_when_it_ends_even_on_failure():
    calls = []
    # The research pass also sets the voice of an installed Marketing team when it ends,
    # and comes back for a welcome still owed: no team here, and this one is settled.
    with patch("app.agents.ceo.agent.CeoAgent", side_effect=RuntimeError("boom")), \
         patch("app.repositories.department_repository.DepartmentRepository.get_by_company",
               return_value=[]), \
         patch.object(OnboardingService, "_send_welcome_once",
                      side_effect=lambda cid, **k: calls.append((cid, k)) or True), \
         patch("threading.Thread") as T:
        T.side_effect = lambda target=None, daemon=None: SimpleNamespace(start=target)
        OnboardingService._kickoff_profile_research("co-1", website="https://a.com",
                                                    competitors=[])
    assert calls == [("co-1", {"research_done": True})]


# ── founder logo ─────────────────────────────────────────────────────────────

def _png(color=(255, 0, 0, 255), size=(40, 20), fmt="PNG") -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGBA" if fmt == "PNG" else "RGB", size,
              color if fmt == "PNG" else color[:3]).save(buf, format=fmt)
    return buf.getvalue()


class Bucket:
    def __init__(self, fail=False):
        self.objects, self.fail = {}, fail

    def upload(self, key, data, _opts):
        if self.fail:
            raise RuntimeError("Bucket not found")
        self.objects[key] = data

    def download(self, key):
        return self.objects[key]


@pytest.fixture
def logo_env(tmp_path):
    bucket = Bucket()
    identity: dict = {"colors": [{"hex": "#111111"}]}
    storage = SimpleNamespace(from_=lambda name: bucket)
    with patch.object(logos, "logo_path", lambda cid: tmp_path / cid / "brand" / "logo.png"), \
         patch("app.db.client.supabase", SimpleNamespace(storage=storage)), \
         patch("app.services.company.brand_review_service.load_identity",
               side_effect=lambda cid: dict(identity)), \
         patch("app.services.company.brand_review_service._save_identity",
               side_effect=lambda cid, ident: identity.update(ident) or True):
        yield SimpleNamespace(bucket=bucket, identity=identity, root=tmp_path)


def test_upload_is_converted_stored_and_marked(logo_env):
    out = logos.save_founder_logo("co-1", _png(fmt="JPEG"))
    assert out == {"persisted": True}
    disk = logos.logo_path("co-1").read_bytes()
    assert disk.startswith(b"\x89PNG") and logo_env.bucket.objects["co-1/logo.png"] == disk
    assert "logo" in logo_env.identity["founder_set"]
    assert logo_env.identity["colors"] == [{"hex": "#111111"}]


def test_a_deploy_that_wipes_the_disk_gets_it_back_from_storage(logo_env):
    logos.save_founder_logo("co-1", _png())
    logos.logo_path("co-1").unlink()
    restored = logos.restore_founder_logo("co-1")
    assert restored and restored.read_bytes() == logo_env.bucket.objects["co-1/logo.png"]


def test_no_bucket_still_saves_to_disk_and_says_so(logo_env):
    logo_env.bucket.fail = True
    assert logos.save_founder_logo("co-1", _png()) == {"persisted": False}
    assert logos.logo_path("co-1").exists()


def test_site_logo_is_not_restored_as_a_founder_logo(logo_env):
    assert logos.restore_founder_logo("co-1") is None


@pytest.mark.parametrize("data,msg", [
    (b"", "empty"),
    (b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", "SVG"),
    (b"x" * (logos.MAX_BYTES + 1), "5 MB"),
])
def test_bad_logo_uploads_say_why(data, msg):
    with pytest.raises(ValueError, match=msg):
        logos.to_png(data)


def test_large_logo_is_scaled_down():
    from PIL import Image
    png = logos.to_png(_png(size=(3000, 1000)))
    with Image.open(io.BytesIO(png)) as im:
        assert max(im.size) == logos.MAX_SIDE


def test_site_reread_keeps_the_founder_logo_marker():
    from app.agents.marketing.creative_designer import CreativeDesigner
    from tests.test_onboarding_inline_facts_brand import FakeMemory

    prior = {"colors": [{"hex": "#000000"}], "founder_set": ["logo"],
             "logo_rules": "uploaded by the founder"}
    mem = FakeMemory([{"id": "v0", "memory_type": "brand_visual",
                       "content": "Brand visual identity\n" + json.dumps(prior)}])
    designer = CreativeDesigner.__new__(CreativeDesigner)
    designer.company_id = "co-1"
    designer._memory = mem
    designer._store_captured_palette("https://acme.com", ["#00C1D4"], ground="#FFFFFF")
    stored = designer._load_brand_identity()
    assert stored["founder_set"] == ["logo"]
    assert stored["logo_rules"] == "uploaded by the founder"
    # Colours were not founder-set, so the fresh reading wins for them.
    assert any(c["hex"] == "#00C1D4" for c in stored["colors"])


def test_site_capture_does_not_overwrite_a_founder_logo(tmp_path):
    from app.services.content.asset_generation_service import AssetGenerationService

    founder = tmp_path / "logo.png"
    founder.write_bytes(_png())
    original = founder.read_bytes()
    html = ('<html><head><link rel="icon" href="/logo.png">'
            '<link rel="stylesheet" href="/s.css"></head></html>')
    fetched = []

    class Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url):
            fetched.append(url)
            body = html if url.rstrip("/").endswith("acme.com") else "a{color:#123456}"
            return SimpleNamespace(status_code=200, text=body, content=b"x" * 600)

    svc = AssetGenerationService.__new__(AssetGenerationService)
    with patch("app.services.company.brand_logo_service.restore_founder_logo",
               return_value=founder), \
         patch("httpx.Client", Client), \
         patch.object(AssetGenerationService, "_render_once", return_value={}, create=True):
        out = svc.fetch_brand_from_site("co-1", "https://acme.com")
    assert founder.read_bytes() == original
    assert not any(u.endswith("/logo.png") for u in fetched)
    assert out.get("logo_path") == str(founder)
