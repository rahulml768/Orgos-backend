"""
Visualization specs — the contract between Alex's `present_visually` tool and the
chat UI's VisualizationCard renderer.

Alex emits raw tool args (viz_type + data in whatever shape the model produced);
this module validates and NORMALIZES them into one canonical spec per kind, so the
frontend renders from a single trustworthy shape and never has to guess what the
model meant. Anything that can't be normalized comes back as an instructive error
string the model can act on (fix the data or fall back to text) — the user must
never receive a broken chart.

Canonical specs (what the frontend gets):

  kpi_cards: {kind, title, subtitle?, items: [{label, value, delta?, hint?}]}
  table:     {kind, title, subtitle?, columns: [str], rows: [[cell, …], …]}
  bar/pie:   {kind, title, subtitle?, unit?, data: [{label, value}, …]}
  line:      {kind, title, subtitle?, unit?, series: [{name, points: [{x, y}]}]}

All functions are pure — no I/O — so they're trivially testable.
"""

from __future__ import annotations

VIZ_KINDS = ("kpi_cards", "table", "bar", "pie", "line")

# Graph visualizations (Phase 2) render node/edge specs via react-flow, laid out by
# dagre on the client. Their data is STRUCTURAL (built from the DB or the model),
# not tabular — kept separate from the chart builders above.
GRAPH_KINDS = ("org_chart",)

_MAX_GRAPH_NODES = 60

# UI + token sanity caps. More than this stops being a glanceable visual.
_MAX_KPIS = 8
_MAX_TABLE_ROWS = 30
_MAX_TABLE_COLS = 8
_MAX_BAR_ITEMS = 20
_MAX_PIE_ITEMS = 8
_MAX_SERIES = 4
_MAX_POINTS = 60
_CELL_CAP = 160


def _num(value) -> float | None:
    """Parse '12', 12.5, '$1,200', '45%' → float. None when not numeric."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "").replace("$", "").replace("%", "")
        cleaned = cleaned.replace("₹", "").replace("€", "").replace("£", "")
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def _text(value, cap: int = _CELL_CAP) -> str:
    return str(value if value is not None else "").strip()[:cap]


def _label_value_rows(data, max_items: int) -> tuple[list[dict], str]:
    """Normalize [{label, value}]-ish rows (accepts name/x/category as label keys,
    value/y/count/amount as value keys). Returns (rows, error)."""
    if not isinstance(data, list) or not data:
        return [], "data must be a non-empty array of {label, value} objects"
    out: list[dict] = []
    for row in data[:max_items]:
        if not isinstance(row, dict):
            continue
        label = next(
            (row[k] for k in ("label", "name", "x", "category", "key") if row.get(k) is not None),
            None,
        )
        value = next(
            (row[k] for k in ("value", "y", "count", "amount", "total") if row.get(k) is not None),
            None,
        )
        num = _num(value)
        if label is None or num is None:
            continue
        out.append({"label": _text(label, 60), "value": num})
    if not out:
        return [], "no rows had both a label and a numeric value"
    return out, ""


def _build_kpi_cards(args: dict) -> tuple[dict | None, str]:
    data = args.get("data")
    if not isinstance(data, list) or not data:
        return None, "data must be a non-empty array of {label, value, delta?, hint?}"
    items: list[dict] = []
    for row in data[:_MAX_KPIS]:
        if not isinstance(row, dict):
            continue
        label = row.get("label") or row.get("name") or row.get("metric")
        value = row.get("value")
        if label is None or value is None or _text(value) == "":
            continue
        item = {"label": _text(label, 48), "value": _text(value, 24)}
        if row.get("delta") is not None and _text(row["delta"]):
            item["delta"] = _text(row["delta"], 24)
        if row.get("hint") is not None and _text(row["hint"]):
            item["hint"] = _text(row["hint"], 64)
        items.append(item)
    if not items:
        return None, "no KPI rows had both a label and a value"
    return {"items": items}, ""


def _build_table(args: dict) -> tuple[dict | None, str]:
    columns = args.get("columns")
    rows = args.get("rows") or args.get("data")
    if not isinstance(columns, list) or not columns:
        return None, "table needs columns: a non-empty array of column names"
    if not isinstance(rows, list) or not rows:
        return None, "table needs rows: a non-empty array (arrays of cells, or objects keyed by column)"
    cols = [_text(c, 48) for c in columns[:_MAX_TABLE_COLS] if _text(c)]
    if not cols:
        return None, "columns were empty after cleaning"
    norm_rows: list[list[str]] = []
    for row in rows[:_MAX_TABLE_ROWS]:
        if isinstance(row, dict):
            # Accept object rows keyed by column name (models emit these often).
            cells = [_text(row.get(c) or row.get(c.lower()) or "") for c in cols]
        elif isinstance(row, list):
            cells = [_text(c) for c in row[: len(cols)]]
            cells += [""] * (len(cols) - len(cells))
        else:
            continue
        if any(cells):
            norm_rows.append(cells)
    if not norm_rows:
        return None, "no usable rows after cleaning"
    return {"columns": cols, "rows": norm_rows}, ""


def _build_bar(args: dict) -> tuple[dict | None, str]:
    rows, err = _label_value_rows(args.get("data"), _MAX_BAR_ITEMS)
    return ({"data": rows}, "") if rows else (None, err)


def _build_pie(args: dict) -> tuple[dict | None, str]:
    rows, err = _label_value_rows(args.get("data"), _MAX_PIE_ITEMS)
    if not rows:
        return None, err
    if all(r["value"] <= 0 for r in rows):
        return None, "pie needs at least one positive value"
    return {"data": rows}, ""


def _build_line(args: dict) -> tuple[dict | None, str]:
    series = args.get("series")
    # Single unnamed series may arrive as plain data points.
    if not series and isinstance(args.get("data"), list):
        series = [{"name": args.get("title") or "value", "points": args["data"]}]
    if not isinstance(series, list) or not series:
        return None, "line needs series: [{name, points: [{x, y}]}] (or data: [{x, y}] for one series)"
    out: list[dict] = []
    for s in series[:_MAX_SERIES]:
        if not isinstance(s, dict):
            continue
        raw_points = s.get("points") or s.get("data")
        if not isinstance(raw_points, list):
            continue
        points: list[dict] = []
        for p in raw_points[:_MAX_POINTS]:
            if not isinstance(p, dict):
                continue
            x = next((p[k] for k in ("x", "label", "date", "period") if p.get(k) is not None), None)
            y = _num(next((p[k] for k in ("y", "value", "count") if p.get(k) is not None), None))
            if x is None or y is None:
                continue
            points.append({"x": _text(x, 32), "y": y})
        if len(points) >= 2:
            out.append({"name": _text(s.get("name") or "value", 40), "points": points})
    if not out:
        return None, "no series had 2+ points with an x and a numeric y"
    return {"series": out}, ""


_BUILDERS = {
    "kpi_cards": _build_kpi_cards,
    "table": _build_table,
    "bar": _build_bar,
    "pie": _build_pie,
    "line": _build_line,
}


def build_spec(args: dict) -> tuple[dict | None, str]:
    """Validate + normalize tool args → (canonical spec, "") or (None, error).

    The error string is written FOR the model: it says exactly what shape is
    expected so the retry can succeed."""
    args = args or {}
    kind = str(args.get("viz_type") or args.get("kind") or "").strip().lower()
    if kind not in VIZ_KINDS:
        return None, f"viz_type must be one of {', '.join(VIZ_KINDS)}"
    title = _text(args.get("title"), 90)
    if not title:
        return None, "title is required (a short human heading for the visual)"

    body, err = _BUILDERS[kind](args)
    if body is None:
        return None, f"{kind}: {err}"

    spec: dict = {"kind": kind, "title": title, **body}
    subtitle = _text(args.get("subtitle"), 140)
    if subtitle:
        spec["subtitle"] = subtitle
    unit = _text(args.get("unit"), 12)
    if unit and kind in ("bar", "pie", "line"):
        spec["unit"] = unit
    return spec, ""


# ── Graph specs (org chart) ────────────────────────────────────────────────────

# node kinds carry visual weight in the renderer (company > department > director …)
_ORG_NODE_KINDS = ("company", "department", "director", "manager", "specialist")


def build_org_chart_spec(
    company_name: str,
    departments: list[dict],
) -> tuple[dict | None, str]:
    """Build an org-chart graph spec from the company's REAL structure.

    `departments` = [{name, agents: [{id, name, role, node_type, parent_id}]}].
    The data is the ground truth (no LLM invention): company → departments →
    agents, wired by each agent's parent_id, with parent-less agents hung directly
    off their department. Layout is computed client-side by dagre — the spec only
    declares nodes and edges, never coordinates.
    """
    nodes: list[dict] = []
    edges: list[dict] = []
    root_id = "company"
    nodes.append({"id": root_id, "label": company_name or "Company", "kind": "company"})

    total_agents = 0
    for di, dept in enumerate(departments or []):
        dept_name = _text(dept.get("name"), 40)
        if not dept_name:
            continue
        dept_id = f"dept_{di}"
        agents = [a for a in (dept.get("agents") or []) if a.get("id")]
        nodes.append({
            "id": dept_id, "label": dept_name, "kind": "department",
            "sublabel": f"{len(agents)} agent{'s' if len(agents) != 1 else ''}",
        })
        edges.append({"source": root_id, "target": dept_id})

        # Only agents of THIS department can be parents (avoid cross-dept edges).
        present = {str(a["id"]) for a in agents}
        for a in agents:
            if total_agents >= _MAX_GRAPH_NODES:
                break
            total_agents += 1
            aid = f"a_{a['id']}"
            role = _text(a.get("role"), 40).replace("_", " ")
            node_type = str(a.get("node_type") or "specialist").lower()
            if node_type not in _ORG_NODE_KINDS:
                node_type = "specialist"
            nodes.append({
                "id": aid, "label": _text(a.get("name"), 40) or "Agent",
                "sublabel": role.replace(" ", " ").title() if role else None,
                "kind": node_type,
            })
            parent = str(a.get("parent_id") or "")
            if parent and parent in present:
                edges.append({"source": f"a_{parent}", "target": aid})
            else:
                edges.append({"source": dept_id, "target": aid})

    # A bare company node with no teams isn't worth a graph.
    if len(nodes) <= 1:
        return None, "no departments/agents to chart yet"

    return {
        "kind": "org_chart",
        "title": f"{company_name or 'Company'} — AI organization",
        "subtitle": f"{len([n for n in nodes if n['kind'] not in ('company', 'department')])} agents "
                    f"across {len([n for n in nodes if n['kind'] == 'department'])} team(s)",
        "nodes": nodes,
        "edges": edges,
    }, ""
