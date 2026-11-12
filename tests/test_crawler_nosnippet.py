"""Copy a site marks data-nosnippet (an example customer, say) is not read as the site describing itself."""

from app.services.seo.website_crawler import WebsiteCrawler, _drop_held, _nosnippet_text

PAGE = """<html><head><title>Agentra</title></head><body><main>
<h1>AI employees for marketing, sales and reporting</h1>
<p>Add your website and your whole growth team gets to work on it, with your approval on what goes out.</p>
<section data-nosnippet><p>Invoicing Software for Small Businesses, Freelancers and Tradespeople Everywhere</p></section>
<p>Founders who built a product use Agentra to find their first customers without a marketing hire.</p>
</main>
<script>self.__next_f.push([1,"Invoicing Software for Small Businesses, Freelancers and Tradespeople Everywhere"])</script>
<script>self.__next_f.push([1,"A team that plans, writes and reports every week while you approve what matters most"])</script>
</body></html>"""


def test_marked_copy_is_read_out_on_its_own():
    assert "tradespeople" in _nosnippet_text(PAGE)


def test_the_crawl_text_keeps_the_site_and_drops_the_example():
    text = WebsiteCrawler._extract(PAGE)
    assert "first customers" in text
    assert "plans, writes and reports" in text   # hydration copy that is not an example
    assert "Tradespeople" not in text


def test_short_lines_stay_even_when_marked_copy_has_them():
    assert _drop_held("Approve\nA line from the example panel itself", "approve a line from the example panel itself") == "Approve"


def test_a_page_without_marks_is_untouched():
    plain = "<html><body><p>Hello there, this is a page.</p></body></html>"
    assert _nosnippet_text(plain) == ""
