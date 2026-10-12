"""New catalog specialists report to their director without changing custom lines."""
from app.services import marketing_graph as graph


def test_install_links_new_catalog_roles_and_preserves_custom_and_human_nodes(monkeypatch):
    nodes = [{"id": "director", "role": "marketing_director", "node_type": "director"}]
    nodes += [{"id": role, "role": role, "node_type": "specialist"} for role in (
        "demand_gen_specialist", "creative_designer", "brand_strategist",
        "presentation_specialist", "marketing_analyst")]
    nodes += [{"id": "custom", "role": "custom_marketer", "parent_id": "their-manager"},
              {"id": "human", "role": "contractor", "node_type": "human"}]
    calls = {}
    class Repo:
        def get_by_department(self, dept):
            assert dept == "new-marketing"
            return nodes
        def set_graph_meta(self, node, **values):
            calls[node] = values
    monkeypatch.setattr(graph, "AgentRepository", Repo)
    graph.wire_marketing_hierarchy("new-marketing")
    assert set(calls) == {"director", "demand_gen_specialist", "creative_designer",
                          "brand_strategist", "presentation_specialist", "marketing_analyst"}
    assert all(v["parent_id"] == "director" for key, v in calls.items() if key != "director")
    assert calls["creative_designer"]["field"] == "Creative Designer"


def test_paid_specialist_without_campaign_manager_has_a_director(monkeypatch):
    nodes = [{"id": "director", "role": "marketing_director"},
             {"id": "paid", "role": "meta_ads_manager", "node_type": "specialist"}]
    calls = {}
    class Repo:
        def get_by_department(self, dept): return nodes
        def set_graph_meta(self, node, **values): calls[node] = values
    monkeypatch.setattr(graph, "AgentRepository", Repo)
    graph.wire_marketing_hierarchy("new-marketing")
    assert calls["paid"]["parent_id"] == "director"
    assert "meta_ads" in calls["paid"]["tools"]
