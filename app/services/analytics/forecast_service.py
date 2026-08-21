"""
Hallucination-free forecasting using numpy/pandas math.
Python calculates numbers - LLM only formats and explains.
"""
import re
from typing import Optional
from app.core.logger import get_logger

log = get_logger(__name__)


# ── Value parsing ──────────────────────────────────────────────────────────────

_SUFFIX_MAP = [
    ("crore", 1e7), ("cr",    1e7),
    ("lakh",  1e5), ("lac",   1e5), ("l", 1e5),
    ("million", 1e6), ("mn",  1e6), ("m", 1e6),
    ("billion", 1e9), ("bn",  1e9), ("b", 1e9),
    ("thousand", 1e3), ("k",  1e3),
]


def parse_value(val_str: str) -> Optional[float]:
    """
    Parse user-entered metric strings to float.
    Handles: '12L', '₹12K', '1.5Cr', '12,000', '$1.2M', '85%'
    """
    s = re.sub(r"[₹$€£,\s%]", "", str(val_str)).strip().lower()
    if not s:
        return None

    for suffix, mult in _SUFFIX_MAP:
        if s.endswith(suffix):
            try:
                return float(s[: -len(suffix)]) * mult
            except (ValueError, TypeError):
                continue

    try:
        return float(s)
    except (ValueError, TypeError):
        return None


def parse_kpi_entries(entries: list[str], metric_name: str) -> list[dict]:
    """
    Parse memory KPI entry strings into [{value, period}] dicts.
    Entry format: "KPI: {name} = {value} | Unit: {unit} | Period: {period}"
    """
    parsed = []
    name_lower = metric_name.lower()

    for content in entries:
        if name_lower not in content.lower():
            continue

        # Extract numeric value after '='
        val_match = re.search(r"=\s*([^|]+)", content)
        if not val_match:
            continue
        val = parse_value(val_match.group(1).strip())
        if val is None:
            continue

        # Extract period
        period = ""
        p_match = re.search(r"period:\s*([^|]+)", content, re.IGNORECASE)
        if p_match:
            period = p_match.group(1).strip()

        # Extract unit
        unit = ""
        u_match = re.search(r"unit:\s*([^|]+)", content, re.IGNORECASE)
        if u_match:
            unit = u_match.group(1).strip()

        parsed.append({"value": val, "period": period, "unit": unit})

    return parsed


# ── Core forecasting math ──────────────────────────────────────────────────────

def calculate_forecast(values: list[float], periods_ahead: int = 3) -> dict:
    """
    Given historical values (ordered oldest→newest), project N periods ahead.
    Returns conservative / expected / optimistic numbers with metadata.
    No LLM involved - pure math.
    """
    try:
        import numpy as np
    except ImportError:
        return {"error": "numpy not installed - run: pip install numpy pandas"}

    n = len(values)
    last = values[-1] if values else 0

    if n == 0:
        return {"error": "No numeric data points found. Ask user to share historical numbers first."}

    if n == 1:
        # Can't compute a trend from one point. Don't fabricate growth rates -
        # signal insufficient data so the caller uses live industry benchmarks
        # (web) for an explicitly-labelled estimate, or asks for more history.
        return {
            "method":           "insufficient_history",
            "data_points_used": 1,
            "last_known_value": last,
            "avg_growth_pct":   None,
            "note": (
                "Only 1 data point - a real trend needs at least 2. "
                "Estimate from the industry benchmarks provided, label it an "
                "estimate, and ask the user for more historical figures."
            ),
        }

    # Per-period growth rates
    arr = np.array(values, dtype=float)
    growth_rates = np.diff(arr) / np.where(arr[:-1] != 0, arr[:-1], 1.0)
    avg_g   = float(np.mean(growth_rates))
    std_g   = float(np.std(growth_rates)) if len(growth_rates) > 1 else abs(avg_g) * 0.20
    min_g   = float(np.min(growth_rates))

    # Linear trend via polyfit
    x      = np.arange(n, dtype=float)
    slope, intercept = np.polyfit(x, arr, 1)
    linear = float(intercept + slope * (n - 1 + periods_ahead))

    # Conservative: avg_g - 1 std (floor at min observed or 0 growth)
    c_rate = max(avg_g - std_g, min(min_g, 0))
    e_rate = avg_g
    o_rate = avg_g + std_g

    def project(rate: float) -> float:
        return round(max(last * ((1 + rate) ** periods_ahead), 0), 2)

    return {
        "conservative":     project(c_rate),
        "expected":         project(e_rate),
        "optimistic":       project(o_rate),
        "linear_trend":     round(max(linear, 0), 2),
        "avg_growth_pct":   round(avg_g * 100, 1),
        "std_growth_pct":   round(std_g * 100, 1),
        "method":           "growth_rate_regression",
        "data_points_used": n,
        "periods_ahead":    periods_ahead,
        "last_known_value": last,
    }


def horizon_to_periods(horizon: str) -> int:
    """Convert natural language horizon to number of periods (months by default)."""
    h = horizon.lower()

    # Explicit period counts
    for kw, n in [("year", 12), ("annual", 12), ("6 month", 6), ("half year", 6),
                  ("quarter", 3), ("q1", 3), ("q2", 3), ("q3", 3), ("q4", 3),
                  ("2 month", 2), ("month", 1), ("week", 1)]:
        if kw in h:
            return n

    # "next N months/quarters"
    m = re.search(r"(\d+)\s*(month|quarter|year)", h)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        if unit == "quarter": n *= 3
        if unit == "year":    n *= 12
        return n

    return 3  # default: 1 quarter


def format_forecast(result: dict, metric: str, unit: str, horizon: str) -> str:
    """Format the computed forecast into a clean, LLM-passable summary."""
    if "error" in result:
        return f"FORECAST ERROR: {result['error']}"

    unit_str = f" {unit}" if unit else ""
    method   = result.get("method", "calculated")
    note     = result.get("note", "")

    # Not enough history to compute projected numbers - be honest, don't fabricate.
    if method == "insufficient_history":
        last = result.get("last_known_value")
        last_str = f"{last:,.0f}{unit_str}" if last is not None else "unknown"
        return (
            f"FORECAST - {metric.upper()} for {horizon}\n"
            f"Method: insufficient_history | Data points: 1\n\n"
            f"  Last known value : {last_str}\n\n"
            f"  Note: {note}\n\n"
            "IMPORTANT: Do NOT invent precise projected numbers. Give a clearly-"
            "labelled rough estimate from the industry benchmarks, and ask the user "
            "to log more historical figures so a real forecast can be computed."
        )

    lines = [
        f"CALCULATED FORECAST - {metric.upper()} for {horizon}",
        f"Method: {method} | Data points: {result['data_points_used']}",
        f"",
        f"  Conservative : {result['conservative']:,.0f}{unit_str}",
        f"  Expected     : {result['expected']:,.0f}{unit_str}",
        f"  Optimistic   : {result['optimistic']:,.0f}{unit_str}",
    ]

    if result.get("linear_trend") is not None:
        lines.append(f"  Linear trend : {result['linear_trend']:,.0f}{unit_str}")

    if result.get("avg_growth_pct") is not None:
        lines.append(f"")
        lines.append(f"  Avg growth/period : {result['avg_growth_pct']:+.1f}%")
        if result.get("std_growth_pct"):
            lines.append(f"  Std deviation     : ±{result['std_growth_pct']:.1f}%")
        lines.append(f"  Last known value  : {result['last_known_value']:,.0f}{unit_str}")

    if note:
        lines.append(f"")
        lines.append(f"  Note: {note}")

    lines.append("")
    lines.append(
        "IMPORTANT: Present these exact numbers. Do NOT change or round them differently. "
        "Add brief context on what drives the range and 2-3 actions to hit 'Expected'."
    )

    return "\n".join(lines)


# ── Growth analytics (for growth_insight tool) ─────────────────────────────────

def analyze_task_velocity(tasks: list[dict]) -> dict:
    """
    Calculate task completion velocity from task list.
    Returns real numbers - not LLM guesses.
    """
    total    = len(tasks)
    done     = sum(1 for t in tasks if t.get("status") == "done")
    pending  = sum(1 for t in tasks if t.get("status") in ("pending", "in_progress"))
    blocked  = sum(1 for t in tasks if t.get("status") == "blocked")

    completion_rate = round((done / total * 100), 1) if total else 0.0

    # Group by department
    dept_counts: dict[str, dict] = {}
    for t in tasks:
        dept = t.get("department_name") or "Unassigned"
        if dept not in dept_counts:
            dept_counts[dept] = {"done": 0, "pending": 0, "total": 0}
        dept_counts[dept]["total"] += 1
        if t.get("status") == "done":
            dept_counts[dept]["done"] += 1
        else:
            dept_counts[dept]["pending"] += 1

    # Slowest dept = highest pending ratio
    slowest = max(
        dept_counts.items(),
        key=lambda x: x[1]["pending"] / max(x[1]["total"], 1),
        default=(None, {}),
    )

    return {
        "total_tasks":       total,
        "done":              done,
        "pending":           pending,
        "blocked":           blocked,
        "completion_rate":   completion_rate,
        "dept_breakdown":    dept_counts,
        "slowest_dept":      slowest[0],
    }


def analyze_kpi_trends(kpi_entries: list[str]) -> list[dict]:
    """
    For each unique metric found in KPI memory, calculate trend direction.
    Returns [{metric, data_points, trend, avg_growth_pct, last_value, unit}]
    No LLM involved.
    """
    try:
        import numpy as np
    except ImportError:
        return []

    # Group by metric name
    metric_pattern = re.compile(r"KPI:\s*([^=|]+?)\s*=", re.IGNORECASE)
    groups: dict[str, list] = {}

    for content in kpi_entries:
        m = metric_pattern.search(content)
        if not m:
            continue
        metric_name = m.group(1).strip().lower()

        val_m = re.search(r"=\s*([^|]+)", content)
        if not val_m:
            continue
        val = parse_value(val_m.group(1).strip())
        if val is None:
            continue

        unit_m = re.search(r"unit:\s*([^|]+)", content, re.IGNORECASE)
        unit = unit_m.group(1).strip() if unit_m else ""

        if metric_name not in groups:
            groups[metric_name] = []
        groups[metric_name].append({"value": val, "unit": unit})

    results = []
    for metric_name, points in groups.items():
        vals = [p["value"] for p in points]
        unit = points[-1]["unit"] if points else ""
        n    = len(vals)

        if n < 2:
            trend = "insufficient_data"
            avg_g = None
        else:
            arr  = np.array(vals, dtype=float)
            diffs = np.diff(arr) / np.where(arr[:-1] != 0, arr[:-1], 1.0)
            avg_g = float(np.mean(diffs)) * 100

            x = np.arange(n, dtype=float)
            slope = np.polyfit(x, arr, 1)[0]
            if slope > arr.mean() * 0.02:
                trend = "growing"
            elif slope < -arr.mean() * 0.02:
                trend = "declining"
            else:
                trend = "flat"

        results.append({
            "metric":          metric_name,
            "data_points":     n,
            "trend":           trend,
            "avg_growth_pct":  round(avg_g, 1) if avg_g is not None else None,
            "last_value":      vals[-1] if vals else None,
            "unit":            unit,
        })

    return sorted(results, key=lambda x: x["data_points"], reverse=True)


def format_growth_analytics(velocity: dict, trends: list[dict]) -> str:
    """Format computed analytics into a structured block for the LLM."""
    lines = ["COMPUTED ANALYTICS (Python-calculated - do not change these numbers)"]
    lines.append("")
    lines.append("TASK VELOCITY:")
    lines.append(f"  Total tasks    : {velocity['total_tasks']}")
    lines.append(f"  Done           : {velocity['done']}")
    lines.append(f"  Pending/Active : {velocity['pending']}")
    if velocity.get("blocked"):
        lines.append(f"  Blocked        : {velocity['blocked']}")
    lines.append(f"  Completion rate: {velocity['completion_rate']}%")
    if velocity.get("slowest_dept"):
        lines.append(f"  Slowest dept   : {velocity['slowest_dept']}")

    if velocity.get("dept_breakdown"):
        lines.append("  By department:")
        for dept, cnts in velocity["dept_breakdown"].items():
            rate = round(cnts["done"] / max(cnts["total"], 1) * 100, 0)
            lines.append(f"    {dept}: {cnts['done']}/{cnts['total']} done ({rate:.0f}%)")

    if trends:
        lines.append("")
        lines.append("KPI TRENDS (calculated):")
        for t in trends:
            trend_str = {"growing": "UP", "declining": "DOWN", "flat": "FLAT",
                         "insufficient_data": "?"}.get(t["trend"], t["trend"])
            g_str = f" | avg {t['avg_growth_pct']:+.1f}%/period" if t["avg_growth_pct"] is not None else ""
            last  = f"{t['last_value']:,.0f} {t['unit']}".strip() if t["last_value"] else "?"
            lines.append(
                f"  {t['metric']}: {trend_str}{g_str} | last={last} | n={t['data_points']}"
            )
    else:
        lines.append("")
        lines.append("KPI TRENDS: No metrics logged yet. Ask user to share numbers so you can log_metric.")

    lines.append("")
    lines.append(
        "Use the above computed data as the factual backbone of your growth analysis. "
        "Do NOT invent numbers. Add strategic reasoning, opportunities, and recommendations."
    )
    return "\n".join(lines)
