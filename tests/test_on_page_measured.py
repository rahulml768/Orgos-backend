"""The title, meta description and H1 rows say what the page has today, counted - not judged."""

from app.agents.marketing.seo_specialist import ground_on_page

PAGE = {"status": 200, "title": "Agentra - AI employees for marketing, sales & reporting", "title_length": 55,
        "meta_description": "AI employees for marketing, sales and reporting.", "meta_description_length": 48,
        "h1_text": "Building is easy now. Getting customers is the hard part.", "h1_count": 1}


def test_a_title_that_fits_is_not_called_too_long():
    rows = ground_on_page([{"element": "title tag", "current_issue": "Title is longer than 60 characters",
                            "priority": "high",
                            "example": "<title>AI Marketing Automation for SMBs – Agentra AI Organization OS</title>"}], PAGE)
    assert "55 characters" in rows[0]["current_issue"] and "fits" in rows[0]["current_issue"]
    assert rows[0]["priority"] == "low"
    assert "over 60" in rows[0]["recommendation"]   # the suggested one is longer than the limit


def test_the_h1_row_quotes_the_real_h1():
    rows = ground_on_page([{"element": "H1", "current_issue": 'H1 reads "Agentra – AI Organization OS"'}], PAGE)
    assert "Building is easy now" in rows[0]["current_issue"]


def test_an_unread_page_changes_nothing():
    row = {"element": "title tag", "current_issue": "not inspected"}
    assert ground_on_page([dict(row)], {}) == [row]
