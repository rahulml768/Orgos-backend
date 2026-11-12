"""A specialist with a handful of tools keeps all of them, whatever family the task opens."""

from app.agents.marketing.seo.geo import GeoSpecialist


def test_geo_keeps_its_own_tools():
    gia = GeoSpecialist.__new__(GeoSpecialist)
    assert set(GeoSpecialist.TOOLS) <= set(gia._scope_always())
