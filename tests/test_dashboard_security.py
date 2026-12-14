"""Regression checks for bundled Dashboard HTML escaping."""
from pathlib import Path

JS = (
    Path(__file__).parents[1]
    / "custom_components"
    / "pool_pilot"
    / "www"
    / "pool-pilot-dashboard-card.js"
)


def _source() -> str:
    return JS.read_text(encoding="utf-8")


def test_dashboard_has_html_escape_helper() -> None:
    src = _source()
    assert "_esc(value)" in src
    for escaped in ("&amp;", "&lt;", "&gt;", "&quot;", "&#39;"):
        assert escaped in src


def test_alert_and_vigilance_user_values_are_escaped() -> None:
    src = _source()
    required = (
        "this._esc(s)",
        "this._esc(icon)",
        "this._esc(title)",
        'this._esc(c.title || "Piscine")',
        "this._esc(message)",
        "this._esc(p.icon",
        "this._esc(p.title",
        "this._esc(p.message",
        "this._esc(why)",
        "this._esc(a)",
    )
    for token in required:
        assert token in src


def test_control_and_measurement_values_are_escaped() -> None:
    src = _source()
    required = (
        "this._esc(c.pump_entity",
        "this._esc(c.heatpump_entity",
        "this._esc(c.electrolyzer_entity",
        "this._esc(entity ||",
        "this._esc(last)",
        "this._esc(air)",
        "this._esc(uv)",
        "this._esc(date)",
        "this._esc(comment)",
        "this._esc(this._historySourceLabel",
    )
    for token in required:
        assert token in src


def test_product_editor_fields_remain_escaped() -> None:
    src = _source()
    assert 'value="${this._esc(id || "")}"' in src
    assert 'this._esc(this._field("friendly_name"' in src
    assert 'this._esc(this._field("brand"' in src
