"""
Spreadsheet Service — make an uploaded CSV/Excel actually analysable.

An LLM eyeballing raw cells miscounts and mis-sums; the point of this service is that
pandas does the arithmetic, deterministically, and the agent reasons over real results.

Two halves:
  - profile_bytes(): parse an uploaded file into a compact, real profile (shape, columns +
    dtypes, numeric summary stats, top categorical values, a few sample rows) and stash the
    raw bytes so deeper queries can run later. The profile is what gets injected into the
    agent's context — never the raw cells, never a huge base64 blob.
  - analyze(): run one deterministic pandas operation (aggregate / filter-count / top-n /
    value-counts / correlation) on the stashed file, for questions the profile can't answer.
"""

from __future__ import annotations

import io
import uuid
from pathlib import Path

from app.core.logger import get_logger

log = get_logger(__name__)

_STORE = Path(__file__).resolve().parents[2] / "storage" / "uploads"
_MAX_PROFILE_ROWS = 5        # sample rows shown in the profile
_MAX_CAT_VALUES = 5          # top values shown per categorical column
_MAX_COLS_DETAIL = 40        # stop dumping per-column detail beyond this many columns


def _read_any(name: str, data: bytes):
    """Load bytes into a DataFrame (or dict of them for multi-sheet xlsx). pandas only."""
    import pandas as pd

    low = name.lower()
    bio = io.BytesIO(data)
    if low.endswith((".xlsx", ".xls", ".xlsm")):
        # sheet_name=None → all sheets; we profile the first and note the rest.
        sheets = pd.read_excel(bio, sheet_name=None)
        return sheets
    # csv / tsv / txt — sniff the separator.
    sep = "\t" if low.endswith(".tsv") else None
    return pd.read_csv(bio, sep=sep, engine="python", on_bad_lines="skip")


def profile_bytes(name: str, data: bytes) -> dict:
    """Parse an uploaded spreadsheet → (profile text, file_id). Stores bytes for later.

    Returns {"success", "file_id", "name", "profile"} or {"success": False, "error"}.
    """
    if not data:
        return {"success": False, "error": "the file was empty"}
    try:
        import pandas as pd  # noqa: F401  (import proves the dependency is present)
        loaded = _read_any(name, data)
    except Exception as e:
        return {"success": False, "error": f"couldn't parse this spreadsheet: {e}"}

    # Normalise to a primary frame + a note about any other sheets.
    sheet_note = ""
    if isinstance(loaded, dict):
        if not loaded:
            return {"success": False, "error": "the workbook has no sheets"}
        names = list(loaded.keys())
        primary_name = names[0]
        df = loaded[primary_name]
        if len(names) > 1:
            sheet_note = (
                f"\nWorkbook has {len(names)} sheets: {', '.join(names)}. "
                f"Profiled the first ('{primary_name}'). Ask to analyse another by name."
            )
    else:
        df = loaded

    if df is None or df.shape[0] == 0:
        return {"success": False, "error": "the sheet has no rows of data"}

    file_id = uuid.uuid4().hex[:12]
    try:
        _STORE.mkdir(parents=True, exist_ok=True)
        (_STORE / f"{file_id}__{_safe(name)}").write_bytes(data)
    except Exception as e:
        # Storage failed — the profile is still useful, just no deeper queries.
        log.warning(f"spreadsheet stash failed: {e}")
        file_id = ""

    profile = _build_profile(df, name, file_id, sheet_note)
    return {"success": True, "file_id": file_id, "name": name, "profile": profile}


def _safe(name: str) -> str:
    keep = "".join(c if c.isalnum() or c in "._- " else "_" for c in name)
    return keep[-60:] or "sheet"


def _build_profile(df, name: str, file_id: str, sheet_note: str) -> str:
    import pandas as pd

    rows, cols = df.shape
    lines: list[str] = [
        f"SPREADSHEET: {name}"
        + (f"  (file_id: {file_id})" if file_id else ""),
        f"{rows:,} rows × {cols} columns.{sheet_note}",
        "",
        "COLUMNS:",
    ]
    for col in list(df.columns)[:_MAX_COLS_DETAIL]:
        s = df[col]
        dtype = str(s.dtype)
        nulls = int(s.isna().sum())
        null_note = f", {nulls} blank" if nulls else ""
        if pd.api.types.is_numeric_dtype(s) and s.notna().any():
            lines.append(
                f"  - {col} ({dtype}{null_note}): "
                f"min={_fmt(s.min())}, max={_fmt(s.max())}, "
                f"mean={_fmt(s.mean())}, sum={_fmt(s.sum())}"
            )
        else:
            top = s.dropna().astype(str).value_counts().head(_MAX_CAT_VALUES)
            vals = "; ".join(f"{k} ({v})" for k, v in top.items())
            lines.append(f"  - {col} ({dtype}{null_note}, {s.nunique()} unique): {vals}")
    if cols > _MAX_COLS_DETAIL:
        lines.append(f"  … and {cols - _MAX_COLS_DETAIL} more columns")

    lines.append("")
    lines.append(f"FIRST {min(_MAX_PROFILE_ROWS, rows)} ROWS:")
    try:
        lines.append(df.head(_MAX_PROFILE_ROWS).to_string(index=False, max_colwidth=24))
    except Exception:
        pass

    guide = (
        "\nThese figures were computed by pandas — they are exact, use them directly. "
        "For anything not shown (a group-by total, a filtered count, a ranking, a "
        "correlation), call analyze_spreadsheet with the file_id above rather than "
        "estimating from the sample rows."
        if file_id else
        "\nThese figures were computed by pandas — they are exact. (Deeper queries "
        "aren't available for this file — analyse from the profile.)"
    )
    return "\n".join(lines) + "\n" + guide


def _fmt(v) -> str:
    try:
        f = float(v)
        if f == int(f):
            return f"{int(f):,}"
        return f"{f:,.2f}"
    except (ValueError, TypeError):
        return str(v)


def load(file_id: str):
    """Load a previously-stashed spreadsheet back into a DataFrame, or None."""
    if not file_id:
        return None
    try:
        matches = list(_STORE.glob(f"{file_id}__*"))
        if not matches:
            return None
        path = matches[0]
        loaded = _read_any(path.name.split("__", 1)[1], path.read_bytes())
        if isinstance(loaded, dict):
            return next(iter(loaded.values()))
        return loaded
    except Exception as e:
        log.warning(f"spreadsheet load failed for {file_id}: {e}")
        return None


def analyze(file_id: str, operation: str, params: dict) -> dict:
    """One deterministic pandas operation on a stashed sheet.

    operation:
      summary                          → describe() over numeric columns
      value_counts {column, top?}      → frequency of values in a column
      aggregate {group_by?, column, agg}  → sum/mean/min/max/count, optionally per group
      filter_count {column, op, value} → how many rows match (>, <, >=, <=, ==, !=, contains)
      top {column, n?, ascending?}     → the n highest/lowest rows by a column
      correlation                      → pairwise correlation of numeric columns
    """
    df = load(file_id)
    if df is None:
        return {"success": False, "error": "that spreadsheet is no longer available — "
                "ask the user to re-attach it."}
    try:
        import pandas as pd
        op = (operation or "").strip().lower()

        if op == "summary":
            desc = df.describe(include="all").fillna("").astype(str)
            return {"success": True, "operation": op, "result": desc.to_dict()}

        if op == "value_counts":
            col = params["column"]
            top = int(params.get("top") or 15)
            vc = df[col].astype(str).value_counts().head(top)
            return {"success": True, "operation": op, "column": col,
                    "result": vc.to_dict()}

        if op == "aggregate":
            col = params["column"]
            agg = (params.get("agg") or "sum").lower()
            gb = params.get("group_by")
            if gb:
                res = getattr(df.groupby(gb)[col], agg)()
                return {"success": True, "operation": op, "group_by": gb,
                        "column": col, "agg": agg,
                        "result": res.sort_values(ascending=False).head(50).to_dict()}
            val = getattr(df[col], agg)()
            return {"success": True, "operation": op, "column": col, "agg": agg,
                    "result": _fmt(val)}

        if op == "filter_count":
            col, o, val = params["column"], params["op"], params["value"]
            s = df[col]
            if o in (">", "<", ">=", "<=", "==", "!="):
                num = pd.to_numeric(s, errors="coerce")
                import operator as _o
                fn = {">": _o.gt, "<": _o.lt, ">=": _o.ge, "<=": _o.le,
                      "==": _o.eq, "!=": _o.ne}[o]
                mask = fn(num, float(val))
            elif o == "contains":
                mask = s.astype(str).str.contains(str(val), case=False, na=False)
            else:
                return {"success": False, "error": f"unknown filter op '{o}'"}
            n = int(mask.sum())
            return {"success": True, "operation": op, "matched": n,
                    "of": int(len(df)), "condition": f"{col} {o} {val}"}

        if op == "top":
            col = params["column"]
            n = int(params.get("n") or 10)
            asc = bool(params.get("ascending"))
            res = df.sort_values(col, ascending=asc).head(n)
            return {"success": True, "operation": op, "column": col,
                    "ascending": asc,
                    "result": res.to_dict(orient="records")}

        if op == "correlation":
            num = df.select_dtypes("number")
            if num.shape[1] < 2:
                return {"success": False, "error": "need at least 2 numeric columns"}
            return {"success": True, "operation": op,
                    "result": num.corr().round(3).to_dict()}

        return {"success": False, "error": f"unknown operation '{operation}'"}
    except KeyError as e:
        return {"success": False, "error": f"no such column: {e}. Check the profile "
                "for the exact column names."}
    except Exception as e:
        return {"success": False, "error": f"analysis failed: {e}"}
