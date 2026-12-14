from __future__ import annotations

import ast
from pathlib import Path


ROOT = Path(__file__).parents[1]
COORD = ROOT / "custom_components" / "pool_pilot" / "coordinator.py"
FLOW = ROOT / "custom_components" / "pool_pilot" / "config_flow.py"
SELECT = ROOT / "custom_components" / "pool_pilot" / "select.py"
INIT = ROOT / "custom_components" / "pool_pilot" / "__init__.py"
CONST = ROOT / "custom_components" / "pool_pilot" / "const.py"
SERVICES = ROOT / "custom_components" / "pool_pilot" / "services.yaml"
CARD = ROOT / "custom_components" / "pool_pilot" / "www" / "pool-pilot-dashboard-card.js"
README = ROOT / "README.md"


def test_modified_python_files_are_valid() -> None:
    for path in (COORD, FLOW, SELECT, INIT, CONST):
        ast.parse(path.read_text(encoding="utf-8"))


def test_unavailable_pump_keeps_ownership_for_retry() -> None:
    src = COORD.read_text(encoding="utf-8")
    assert "def _controllable_pump_state" in src
    assert "self._state(pump) in BAD_STATES" in src

    smart = src[
        src.index("async def _async_scheduler_turn_pump_off_if_owned"):
        src.index("async def _async_auto_schedule_tick")
    ]
    assert "if pump_state is None:" in smart
    assert "return False" in smart
    assert smart.index("if pump_state is None:") < smart.index(
        "self._auto_schedule_owns_pump = False"
    )

    timed = src[
        src.index("async def _async_finish_auto_filter"):
        src.index("async def _async_restore_auto_filter_timer")
    ]
    unknown = timed[
        timed.index("if pump_state is None:"):
        timed.index("if pump_state is True:")
    ]
    assert "_auto_filter_end = None" not in unknown
    assert "_auto_filter_owns_pump = False" not in unknown
    assert "async_call_later" in unknown


def test_scheduler_does_not_start_unknown_pump() -> None:
    src = COORD.read_text(encoding="utf-8")
    tick = src[
        src.index("async def _async_auto_schedule_tick"):
        src.index("@property\n    def maintenance_mode")
    ]
    assert "if should_run and pump_is_on is False:" in tick
    assert "if should_run and pump_is_on is not True:" not in tick


def test_target_orp_is_saved_and_resolved() -> None:
    src = CARD.read_text(encoding="utf-8")
    assert 'target_orp: [`number.${p}_redox_cible`, `number.${p}_target_orp`]' in src
    fields = src[
        src.index("_saveSettings()"):
        src.index("const calls = []", src.index("_saveSettings()"))
    ]
    assert '"target_orp"' in fields


def test_weather_uses_single_supported_subscription_api() -> None:
    src = CARD.read_text(encoding="utf-8")
    assert 'type: "weather/subscribe_forecast"' in src
    assert 'type: "weather/forecast"' not in src
    assert 'type: "weather/get_forecasts"' not in src
    assert 'type: "execute_script"' not in src
    assert "connection.subscribeMessage" in src
    assert "disconnectedCallback()" in src
    assert "this._unsubscribeWeatherForecast();" in src


def test_new_journal_entry_clears_previous_selection() -> None:
    src = CARD.read_text(encoding="utf-8")
    panel = src[
        src.index('const nextPanel = b.dataset.panel || null;'):
        src.index('if (nextPanel === "expert"', src.index('const nextPanel = b.dataset.panel || null;'))
    ]
    assert 'nextPanel === "journalAdd" && this._panel === "journal"' in panel
    assert "this._selectedJournalId = null;" in panel
    assert "this._pendingJournalCat = null;" in panel


def test_options_flow_applies_filtering_mode_before_reload() -> None:
    src = FLOW.read_text(encoding="utf-8")
    apply_idx = src.index("await coordinator.async_set_auto_schedule_enabled(")
    update_idx = src.index("self.hass.config_entries.async_update_entry(")
    assert apply_idx < update_idx

    select_src = SELECT.read_text(encoding="utf-8")
    apply_idx = select_src.index("await self.coordinator.async_set_auto_schedule_enabled(")
    update_idx = select_src.index("self.hass.config_entries.async_update_entry(")
    assert apply_idx < update_idx


def test_optional_entities_use_suggested_values_and_can_be_removed() -> None:
    src = FLOW.read_text(encoding="utf-8")
    helper = src[
        src.index("def _optional_entity"):
        src.index("async def async_step_init")
    ]
    assert 'description={"suggested_value": current}' in helper
    assert "default=current" not in helper
    assert "if key not in user_input:" in src
    assert "new_data.pop(key, None)" in src


def test_strip_test_service_uses_real_chlorine_field_names() -> None:
    yaml = SERVICES.read_text(encoding="utf-8")
    strip = yaml[
        yaml.index("update_strip_test:"):
        yaml.index("set_notification_preferences:")
    ]
    assert "free_chlorine:" in strip
    assert "total_chlorine:" in strip
    assert "free_chlorine_slow:" not in strip
    assert "total_chlorine_slow:" not in strip

    backend = COORD.read_text(encoding="utf-8")
    assert '"free_chlorine_slow"' in backend
    assert '"total_chlorine_slow"' in backend


def test_promised_notifications_are_implemented_or_removed() -> None:
    coord = COORD.read_text(encoding="utf-8")
    assert "Pool Pilot — rappel test bandelette" in coord
    assert "Pool Pilot — filtration démarrée" in coord
    assert "Pool Pilot — filtration terminée" in coord
    assert "await self._handle_notifications(data)" in coord

    combined = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (COORD, FLOW, INIT, CONST, SERVICES, CARD, README)
    )
    assert "battery_low_enabled" not in combined
    assert "Batterie faible" not in README.read_text(encoding="utf-8")


def test_pump_control_removal_forces_scheduler_off_before_config_change() -> None:
    src = FLOW.read_text(encoding="utf-8")
    assert "pump_control_removed = (" in src
    assert 'requested_mode = "off"' in src
    stop_idx = src.index("await coordinator.async_stop_auto_filter(turn_off=True)")
    update_idx = src.index("self.hass.config_entries.async_update_entry(")
    assert stop_idx < update_idx


def test_manifest_and_runtime_versions_match() -> None:
    import json
    from runpy import run_path

    manifest = json.loads(
        (ROOT / "custom_components" / "pool_pilot" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["version"] == run_path(str(CONST))["VERSION"]
