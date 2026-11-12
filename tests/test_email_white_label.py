"""Mail the team sends for a company wears that company's name and logo; Agentra only as 'powered by'."""

import base64
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

import app.repositories.company_repository as company_repository
from app.core import email as email_mod

PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()
TEMPLATES = Path(email_mod.TEMPLATES_DIR)


class _Repo:
    def __init__(self, row):
        self.row = row

    def find_one(self, **kw):
        return self.row


def test_the_brand_names_the_company_and_a_logo_mail_clients_can_load(monkeypatch):
    monkeypatch.setattr(company_repository, "CompanyRepository", lambda: _Repo({"name": "Canvas Client", "logo_url": PNG}))
    brand = email_mod.company_brand("91c662d0-7ec6-4671-a9cf-41053299108d")
    assert brand["company_name"] == "Canvas Client"
    assert brand["company_logo"].endswith("/api/v1/company/public/91c662d0-7ec6-4671-a9cf-41053299108d/logo")


def test_no_logo_on_file_means_the_name_alone(monkeypatch):
    monkeypatch.setattr(company_repository, "CompanyRepository", lambda: _Repo({"name": "Acme", "logo_url": None}))
    assert email_mod.company_brand("x") == {"company_name": "Acme", "company_logo": ""}
    assert email_mod.company_brand(None) == {}


def test_the_welcome_letter_is_signed_for_the_company():
    env = Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=True)
    html = env.get_template("welcome.html").render(
        subject="s", first_name="Rahul", company_name="Canvas Client",
        company_logo="https://api.example/logo", app_url="https://x", facts=[])
    assert "Chief of Staff at Canvas Client" in " ".join(html.split())
    assert "Chief of Staff, Canvas Client" in html
    assert html.count('src="https://api.example/logo"') == 2          # the header and under the signature
    assert "powered by Agentra" in html and ">Agentra<" not in html


def test_the_logo_endpoint_serves_the_stored_image(monkeypatch):
    from app.api.v1.company_controller import public_company_logo
    monkeypatch.setattr(company_repository, "CompanyRepository", lambda: _Repo({"logo_url": PNG}))
    res = public_company_logo("91c662d0-7ec6-4671-a9cf-41053299108d")
    assert res.status_code == 200 and res.media_type == "image/png" and res.body.startswith(b"\x89PNG")
    assert public_company_logo("not-a-uuid").status_code == 404
