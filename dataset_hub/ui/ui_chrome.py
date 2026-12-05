"""Shared Streamlit UI chrome (no server admin controls).

Server start/stop lives in the Windows system tray (`hub_tray_app.py`),
not in the remote-facing Streamlit UI.

Also provides pyarrow-free table/chart helpers: on some locked-down Windows
hosts App Control blocks ``pyarrow.lib`` DLLs, which crashes ``st.dataframe`` /
``st.bar_chart`` / ``st.line_chart`` / ``st.scatter_chart`` / ``st.write(dict)``.
Prefer ``st.json`` for dict dumps and the ``safe_*`` helpers for tables/charts.
"""

from __future__ import annotations

from typing import Any, Mapping

import streamlit as st

# Kayıt Detay menüde yok; switch_page için screens/_Kayit_Detay.py durur.
# Yükseklik sıfırlamak flex menüyü üst üste bindiriyordu — sadece gizle.
_SHARED_CHROME_CSS = """
<style>
[data-testid="stSidebarNav"] a[href*="Kayit_Detay"],
[data-testid="stSidebarNav"] li:has(a[href*="Kayit_Detay"]),
[data-testid="stSidebarNav"] a[href*="kayit_detay"],
[data-testid="stSidebarNav"] li:has(a[href*="kayit_detay"]) {
  display: none !important;
}

[data-testid="stSidebar"] {
  background: #f7f8f6;
  border-right: 1px solid #e6ebe7;
}
[data-testid="stSidebarNav"] [data-testid="stNavSectionHeader"] {
  letter-spacing: 0.08em;
  text-transform: uppercase;
  font-size: 0.68rem;
  color: #6d7b74;
}
[data-testid="stSidebarNav"] a {
  border-radius: 8px;
}

.block-container {
  max-width: 1180px;
}
div[data-testid="stImage"] img {
  border-radius: 10px;
}
.gallery-day {
  margin: 0.85rem 0 0.15rem;
  font-size: 0.75rem;
  font-weight: 650;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: #6a7870;
}
.gallery-card-meta {
  margin: 0.35rem 0 0.15rem;
  font-size: 0.84rem;
  line-height: 1.35;
  color: #24302a;
}
.gallery-card-meta span {
  display: block;
  color: #5e6d65;
  font-size: 0.78rem;
}
.hub-hero {
  background: linear-gradient(135deg, #1a2f28 0%, #2d4a3e 55%, #3d5c4a 100%);
  color: #f4f7f5;
  padding: 1.35rem 1.5rem;
  border-radius: 14px;
  margin-bottom: 1rem;
}
.hub-hero h1 {
  margin: 0;
  font-size: 1.7rem;
  letter-spacing: -0.03em;
}
.hub-hero p {
  margin: 0.35rem 0 0;
  opacity: 0.88;
}
</style>
"""


def apply_shared_ui_chrome() -> None:
    """Inject shared nav CSS. Call after ``st.set_page_config`` on every page."""
    st.html(_SHARED_CHROME_CSS)


def _pyarrow_ok() -> bool:
    try:
        import pyarrow  # noqa: F401

        return True
    except Exception:
        return False


def _rows_from_data(data: Any) -> tuple[list[str], list[list[Any]]]:
    """Normalize dict/list/Series/DataFrame-like into (headers, rows)."""
    if data is None:
        return [], []
    if hasattr(data, "to_dict") and hasattr(data, "columns"):
        # pandas DataFrame — preserve named index (e.g., wavelength nm)
        idx_name = getattr(getattr(data, "index", None), "name", None)
        cols = list(data.columns)
        headers = ([str(idx_name)] if idx_name else []) + [str(c) for c in cols]
        rows = []
        for idx, series in data.iterrows():
            row = ([idx] if idx_name else []) + [series[c] for c in cols]
            rows.append(row)
        return headers, rows
    if hasattr(data, "index") and hasattr(data, "items") and not isinstance(data, Mapping):
        # pandas Series
        idx_name = getattr(getattr(data, "index", None), "name", None) or "index"
        val_name = getattr(data, "name", None) or "value"
        return [str(idx_name), str(val_name)], [[k, v] for k, v in data.items()]
    if isinstance(data, Mapping):
        return ["key", "value"], [[k, v] for k, v in data.items()]
    if isinstance(data, list):
        if not data:
            return [], []
        if isinstance(data[0], Mapping):
            headers: list[str] = []
            for row in data:
                for k in row:
                    if k not in headers:
                        headers.append(str(k))
            rows = [[row.get(h) for h in headers] for row in data]
            return headers, rows
        return ["value"], [[v] for v in data]
    return ["value"], [[data]]


def _markdown_table(headers: list[str], rows: list[list[Any]]) -> str:
    if not headers:
        return "_boş_"
    esc = lambda x: str(x if x is not None else "").replace("|", "\\|")
    head = "| " + " | ".join(esc(h) for h in headers) + " |"
    sep = "| " + " | ".join("---" for _ in headers) + " |"
    body = "\n".join(
        "| " + " | ".join(esc(c) for c in row) + " |" for row in rows
    )
    return "\n".join([head, sep, body]) if body else "\n".join([head, sep])


def safe_dataframe(data: Any, *, use_container_width: bool = True, **kwargs: Any) -> None:
    """``st.dataframe`` with markdown fallback when pyarrow DLL is blocked."""
    if _pyarrow_ok():
        try:
            st.dataframe(data, use_container_width=use_container_width, **kwargs)
            return
        except ImportError:
            pass
    headers, rows = _rows_from_data(data)
    st.markdown(_markdown_table(headers, rows))


def safe_bar_chart(data: Mapping[str, Any] | Any) -> None:
    """Horizontal count bars without Vega/pyarrow."""
    if isinstance(data, Mapping):
        items = [(str(k), float(v) if v is not None else 0.0) for k, v in data.items()]
    elif hasattr(data, "items"):
        items = [(str(k), float(v)) for k, v in data.items()]
    else:
        headers, rows = _rows_from_data(data)
        if len(headers) >= 2:
            items = [(str(r[0]), float(r[1] or 0)) for r in rows]
        else:
            st.write(data)
            return
    if not items:
        st.info("Veri yok")
        return
    if _pyarrow_ok():
        try:
            st.bar_chart({k: v for k, v in items})
            return
        except ImportError:
            pass
    max_v = max((v for _, v in items), default=0) or 1.0
    for label, value in sorted(items, key=lambda x: -x[1]):
        c1, c2 = st.columns([4, 1])
        with c1:
            st.caption(label)
            st.progress(min(1.0, value / max_v))
        with c2:
            st.markdown(
                f"<div style='font-family:IBM Plex Mono,monospace;padding-top:1.1rem'>"
                f"{int(value) if value == int(value) else value}</div>",
                unsafe_allow_html=True,
            )


def safe_line_chart(data: Any, **kwargs: Any) -> None:
    """``st.line_chart`` with table fallback when pyarrow is blocked."""
    if _pyarrow_ok():
        try:
            st.line_chart(data, **kwargs)
            return
        except ImportError:
            pass
    safe_dataframe(data)


def safe_scatter_chart(data: Any, **kwargs: Any) -> None:
    """``st.scatter_chart`` with table fallback when pyarrow is blocked."""
    if _pyarrow_ok():
        try:
            st.scatter_chart(data, **kwargs)
            return
        except ImportError:
            pass
    # Prefer x/y/label columns when present
    if hasattr(data, "columns"):
        cols = [c for c in ("label", "a", "b", "x", "y") if c in data.columns]
        if not cols:
            cols = list(data.columns)[:4]
        safe_dataframe(data[cols] if cols else data)
    else:
        safe_dataframe(data)


def safe_data_editor(data: Any, **kwargs: Any) -> Any:
    """``st.data_editor`` with read-only table fallback (returns original data)."""
    if _pyarrow_ok():
        try:
            return st.data_editor(data, **kwargs)
        except ImportError:
            pass
    st.warning(
        "Düzenleyici bu PC'de kapalı (pyarrow DLL App Control tarafından engelleniyor). "
        "Tablo salt okunur gösteriliyor."
    )
    safe_dataframe(data)
    return data
