"""Execute the production filtration methods with Home Assistant I/O stubbed."""

import ast
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest


COMPONENT = Path(__file__).parents[1] / "custom_components" / "pool_pilot"
CONSTANTS = run_path(str(COMPONENT / "const.py"))
MODE = CONSTANTS["CONF_FILTERING_MODE"]
SWITCH = CONSTANTS["CONF_PUMP_SWITCH"]
STATE = CONSTANTS["CONF_PUMP_STATE"]
VOLUME = CONSTANTS["CONF_VOLUME_M3"]
NOW = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)


def load_methods(filename, class_name, *method_names, **dependencies):
    """Compile the selected definitions, preserving their production bodies."""
    path = COMPONENT / filename
    source = ast.parse(path.read_text(encoding="utf-8"))
    cls = next(
        node for node in source.body
        if isinstance(node, ast.ClassDef) and node.name == class_name
    )
    cls.bases = []
    cls.body = [node for node in cls.body if getattr(node, "name", None) in method_names]
    dependencies_in_source = [
        node for node in source.body
        if (isinstance(node, ast.ImportFrom) and node.module == "__future__")
        or getattr(node, "name", None) == "effective_filtering_mode"
    ]
    module = ast.Module(body=[*dependencies_in_source, cls], type_ignores=[])
    namespace = {**CONSTANTS, **dependencies}
    exec(compile(module, str(path), "exec"), namespace)
    return namespace


@pytest.fixture
def filtration():
    methods = load_methods(
        "coordinator.py", "PoolPilotCoordinator",
        "_state", "_is_on", "_pump_state_entity", "_pump_control_entity",
        "_controllable_pump_state", "_async_scheduler_turn_pump_off_if_owned",
        "_async_auto_schedule_tick",
        BAD_STATES={None, "", "unknown", "unavailable"},
        dt_util=SimpleNamespace(as_local=lambda value: value),
    )
    coordinator = methods["PoolPilotCoordinator"]()
    coordinator.config_entry = SimpleNamespace(
        data={SWITCH: "switch.pump", STATE: "binary_sensor.pump"},
        options={MODE: "auto"},
        title="Pool",
        runtime_data=coordinator,
    )
    coordinator.hass = SimpleNamespace(
        states={},
        services=SimpleNamespace(async_call=AsyncMock()),
        config_entries=SimpleNamespace(async_update_entry=Mock()),
    )
    coordinator._shutdown = False
    coordinator._maintenance_mode = False
    coordinator._auto_schedule_enabled = False
    coordinator._auto_schedule_day = NOW.date().isoformat()
    coordinator._auto_schedule_seconds_today = 0
    coordinator._auto_schedule_owns_pump = False
    coordinator._auto_schedule_last_tick = None
    coordinator._reset_auto_day_if_needed = Mock()
    coordinator._allowed_window_today = Mock(return_value=(NOW - timedelta(hours=1), NOW + timedelta(hours=1)))
    coordinator._async_refresh_forecast_daily_max = AsyncMock()
    coordinator._auto_schedule_target_hours = Mock(return_value=2)
    coordinator._async_persist_state = AsyncMock()
    coordinator._calculate = Mock()
    coordinator.async_set_updated_data = Mock()
    coordinator._handle_notifications = AsyncMock()
    return coordinator, methods["effective_filtering_mode"]


@pytest.mark.parametrize(
    ("switch", "sensor", "expected"),
    [
        ("on", "on", True), ("off", "off", False), ("on", "off", False),
        ("on", "unavailable", True), ("off", "unknown", False),
        ("unavailable", "on", None), (None, "on", None),
    ],
)
def test_pump_state(filtration, switch, sensor, expected):
    pump, _ = filtration
    pump.hass.states["switch.pump"] = SimpleNamespace(state=switch)
    pump.hass.states["binary_sensor.pump"] = SimpleNamespace(state=sensor)
    assert pump._controllable_pump_state() is expected


def test_scheduler_starts_pump_and_retries_stop_when_switch_returns(filtration):
    pump, _ = filtration
    pump._auto_schedule_enabled = True
    switch = SimpleNamespace(state="unavailable")
    pump.hass.states["switch.pump"] = switch
    call = pump.hass.services.async_call
    asyncio.run(pump._async_auto_schedule_tick(NOW))
    call.assert_not_awaited()

    switch.state = "off"
    asyncio.run(pump._async_auto_schedule_tick(NOW))
    call.assert_awaited_once_with("homeassistant", "turn_on", {"entity_id": "switch.pump"}, blocking=True)
    assert pump._auto_schedule_owns_pump

    call.reset_mock()
    pump._auto_schedule_enabled = False
    switch.state = "unavailable"
    asyncio.run(pump._async_auto_schedule_tick(NOW))
    call.assert_not_awaited()
    assert pump._auto_schedule_owns_pump

    switch.state = "on"
    asyncio.run(pump._async_auto_schedule_tick(NOW))
    call.assert_awaited_once_with("homeassistant", "turn_off", {"entity_id": "switch.pump"}, blocking=True)
    assert not pump._auto_schedule_owns_pump


@pytest.mark.parametrize(
    ("saved", "enabled", "expected"),
    [("auto", False, "off"), ("auto_intelligent", False, "off"),
     ("manual", False, "manual"), ("off", True, "auto")],
)
def test_select_shows_effective_mode(filtration, saved, enabled, expected):
    pump, effective_mode = filtration
    pump.config_entry.options[MODE] = saved
    pump._auto_schedule_enabled = enabled
    select_cls = load_methods(
        "select.py", "PoolPilotFilteringModeSelect", "current_option",
        effective_filtering_mode=effective_mode,
    )["PoolPilotFilteringModeSelect"]
    select = select_cls()
    select._entry = pump.config_entry
    assert select.current_option == expected


@pytest.mark.parametrize(
    ("enabled_on_open", "enabled_on_save", "submitted_mode", "expected_call"),
    [
        (False, False, "off", None),
        (True, False, "auto", None),
        (False, False, "auto", True),
        (True, True, "off", False),
    ],
)
def test_options_only_apply_explicit_mode_changes(
    filtration, enabled_on_open, enabled_on_save, submitted_mode, expected_call
):
    pump, effective_mode = filtration
    pump._auto_schedule_enabled = enabled_on_open
    pump.async_set_auto_schedule_enabled = AsyncMock()
    flow_cls = load_methods(
        "config_flow.py", "PoolPilotOptionsFlow", "__init__", "_current", "async_step_init",
        effective_filtering_mode=effective_mode,
    )["PoolPilotOptionsFlow"]
    flow = flow_cls(pump.config_entry)
    flow.hass = pump.hass
    flow.async_create_entry = Mock()

    pump._auto_schedule_enabled = enabled_on_save
    asyncio.run(flow.async_step_init({MODE: submitted_mode, SWITCH: "switch.pump", VOLUME: 42}))

    if expected_call is None:
        pump.async_set_auto_schedule_enabled.assert_not_awaited()
    else:
        pump.async_set_auto_schedule_enabled.assert_awaited_once_with(expected_call)
        assert flow.async_create_entry.call_args.kwargs["data"][MODE] == submitted_mode
    assert pump.hass.config_entries.async_update_entry.call_args.kwargs["data"][VOLUME] == 42
