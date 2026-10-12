"""Published client-encoded addresses retain exact email and source evidence."""
from types import SimpleNamespace

import pytest

from app.services.outreach.public_contacts import read_page, people_on


def encoded(address, key=0x7A):
    return bytes([key] + [byte ^ key for byte in address.encode("utf-8")]).hex()


def page(monkeypatch, html, url="https://company.example/contact", final=None):
    monkeypatch.setattr("app.services.analytics.site_reader.is_public_http", lambda u: True)
    monkeypatch.setattr("app.services.analytics.site_reader.get_public", lambda u, limit:
        SimpleNamespace(status_code=200, url=final or u, text=html,
                        headers={"content-type": "text/html"}))
    return read_page(url)


def test_actual_supportbee_public_encoded_email_is_read_exactly(monkeypatch):
    # Actual public contact HTML verified at https://supportbee.com/contact.
    html = '<p>Email</p><a href="/cdn-cgi/l/email-protection#9eedebeeeef1eceadeedebeeeef1eceafcfbfbb0fdf1f3">' \
           '<span class="__cf_email__" data-cfemail="d4a7a1a4a4bba6a094a7a1a4a4bba6a0b6b1b1fab7bbb9">' \
           '[email&#160;protected]</span></a>'
    found = page(monkeypatch, html, url="https://supportbee.com/contact")
    assert found["addresses"] == ["support@supportbee.com"]
    assert "support@supportbee.com" in found["text"]
    kept = people_on([found], [])
    assert kept["company_addresses"] == [{"email": "support@supportbee.com",
                                          "source_url": "https://supportbee.com/contact"}]
    assert kept["contacts"] == []


def test_data_attribute_is_required_on_a_real_email_element(monkeypatch):
    value = encoded("sales@company.example")
    html = f'<span data-cfemail="{value}">opaque data</span>' \
           f'<div class="__cf_email__" data-cfemail="{value}">not an email element</div>' \
           f'<span class="other __cf_email__" data-cfemail="{value}">[email protected]</span>'
    found = page(monkeypatch, html)
    assert found["addresses"] == ["sales@company.example"]


def test_email_protection_href_alone_is_published_contact(monkeypatch):
    value = encoded("hello@company.example")
    found = page(monkeypatch, f'<a href="/cdn-cgi/l/email-protection#{value}">Email us</a>')
    assert found["addresses"] == ["hello@company.example"]
    assert not found["links"]


@pytest.mark.parametrize("value", ["", "f", "fffff", "not-hex", "00" * 256,
    encoded("not an address"), encoded("[email protected]"), encoded("sales@{domain}"),
    encoded("{{first}}@company.example"), encoded("logo@2x.png"),
    encoded("a..b@company.example"), encoded("hello@-company.example"),
    encoded("hello@company..example"), encoded("hello@company.example\n"),
    "00fffeff"])
def test_malformed_or_nonemail_encoded_values_are_ignored(monkeypatch, value):
    found = page(monkeypatch, f'<span class="__cf_email__" data-cfemail="{value}">[email protected]</span>')
    assert found["addresses"] == []


@pytest.mark.parametrize("tag", ["script", "style", "template", "noscript"])
def test_hidden_or_script_contacts_are_not_collected(monkeypatch, tag):
    value = encoded("hidden@company.example")
    html = f'<{tag}><a href="mailto:hidden-mailto@company.example">hidden</a>' \
           f'<span class="__cf_email__" data-cfemail="{value}">[email protected]</span>' \
           f'plain-hidden@company.example</{tag}>' \
           '<a href="mailto:public@company.example">Contact</a>'
    found = page(monkeypatch, html)
    assert found["addresses"] == ["public@company.example"]
    assert "hidden" not in found["text"]


def test_nesting_hidden_templates_does_not_leak_addresses(monkeypatch):
    hidden = encoded("hidden@company.example")
    visible = encoded("hello@company.example")
    html = f'<template><template><span class="__cf_email__" data-cfemail="{hidden}">x</span>' \
           f'</template></template><span class="__cf_email__" data-cfemail="{visible}">Email</span>'
    assert page(monkeypatch, html)["addresses"] == ["hello@company.example"]


def test_normal_visible_contacts_and_redirected_source_are_preserved(monkeypatch):
    found = page(monkeypatch, '<p>Our sales email: sales@company.example</p>'
        '<a href="mailto:hello@company.example?subject=Question">Hello</a>'
        '<a href="mailto:{{email}}">Not published</a>', final="https://company.example/contact-us")
    assert set(found["addresses"]) == {"sales@company.example", "hello@company.example"}
    kept = people_on([found], [])
    assert {row["source_url"] for row in kept["company_addresses"]} == {"https://company.example/contact-us"}
