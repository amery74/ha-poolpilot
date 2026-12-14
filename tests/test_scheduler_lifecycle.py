from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).parents[1]
COORDINATOR = ROOT / "custom_components" / "pool_pilot" / "coordinator.py"
INIT = ROOT / "custom_components" / "pool_pilot" / "__init__.py"
CARD = ROOT / "custom_components" / "pool_pilot" / "www" / "pool-pilot-dashboard-card.js"


def test_reload_cancels_startup_callback_and_awaits_shutdown() -> None:
    src = COORDINATOR.read_text(encoding="utf-8")
    assert "self._startup_unsub = async_call_later" in src
    assert "if self._startup_unsub:" in src
    assert "self._shutdown = True" in src
    assert "if self._shutdown:" in src
    assert "await coordinator.async_shutdown()" in INIT.read_text(encoding="utf-8")


def test_scheduler_ownership_and_timed_run_are_persisted() -> None:
    src = COORDINATOR.read_text(encoding="utf-8")
    for field in (
        '"auto_schedule_owns_pump"',
        '"auto_filter_start"',
        '"auto_filter_end"',
        '"auto_filter_owns_pump"',
    ):
        assert field in src
    assert "_async_restore_auto_filter_timer" in src
    assert "_async_finish_auto_filter" in src
    assert "await self._async_persist_state()" in src


def test_overnight_window_uses_window_start_as_cycle_day() -> None:
    src = COORDINATOR.read_text(encoding="utf-8")
    assert "if now < same_day_end:" in src
    assert "cycle_day = start.date().isoformat()" in src
    reset = src[
        src.index("def _reset_auto_day_if_needed"):
        src.index("def _auto_schedule_target_hours")
    ]
    assert "self._auto_schedule_owns_pump = False" not in reset


def test_timed_filter_only_stops_pool_pilot_owned_pump() -> None:
    src = COORDINATOR.read_text(encoding="utf-8")
    assert "owned = self._auto_filter_owns_pump" in src
    assert "and owned" in src
    assert "already_owned = self._auto_filter_owns_pump" in src


def test_old_callbacks_cannot_restart_after_shutdown() -> None:
    src = COORDINATOR.read_text(encoding="utf-8")
    startup = src[
        src.index("async def _async_startup_refresh_later"):
        src.index("async def async_shutdown")
    ]
    tick = src[
        src.index("async def _async_auto_schedule_tick"):
        src.index("@property\n    def maintenance_mode")
    ]
    assert startup.count("if self._shutdown:") >= 2
    assert "if self._shutdown:" in tick


def test_dashboard_measure_entity_is_declared_before_use() -> None:
    src = CARD.read_text(encoding="utf-8")
    action = src.index('const action = b.dataset.action || "toggle";')
    entity = src.index('const ent = b.dataset.entity || "";', action)
    measure = src.index('if (action === "measure")', action)
    assert action < entity < measure


def test_taylor_uses_lsi_attributes_with_strip_fallback() -> None:
    src = CARD.read_text(encoding="utf-8")
    assert 'const lsiEntity = this._autoPoolEntity(["lsi"]);' in src
    assert "const lsiAttrs = lsiState?.attributes || {};" in src
    assert "const stripAttrs =" in src
    for field in ("alkalinity", "calcium", "cya", "temperature"):
        assert f"lsiAttrs.{field}" in src
    assert "stripAttrs.alkalinity" in src
    assert "stripAttrs.calcium" in src
    assert "stripAttrs.cya" in src
    assert "stripAttrs.temperature" in src


def test_maintenance_stops_only_owned_timed_filtration() -> None:
    src = COORDINATOR.read_text(encoding="utf-8")
    maintenance = src[
        src.index("async def async_set_maintenance_mode"):
        src.index("async def async_start_recommended_filtration")
    ]
    assert "async_stop_auto_filter(turn_off=True)" in maintenance
    timed_stop = src[
        src.index("async def async_stop_auto_filter"):
        src.index("def _auto_filter_remaining_hours")
    ]
    assert "and owned" in timed_stop


def test_cycle_rollover_is_included_in_persisted_tick_state() -> None:
    src = COORDINATOR.read_text(encoding="utf-8")
    tick = src[
        src.index("async def _async_auto_schedule_tick"):
        src.index("@property\n    def maintenance_mode")
    ]
    assert tick.index("before = (") < tick.index("self._reset_auto_day_if_needed(now)")
    assert "if before != after:" in tick
    assert "await self._async_persist_state()" in tick


def test_background_callbacks_are_shutdown_guarded() -> None:
    src = COORDINATOR.read_text(encoding="utf-8")
    assert 'async def _async_daily_summary' in src
    daily = src[
        src.index("async def _async_daily_summary"):
        src.index("def _low_stock_recommendations")
    ]
    assert "if self._shutdown:" in daily


def test_scheduler_marks_ownership_before_turn_on_await() -> None:
    src = COORDINATOR.read_text(encoding="utf-8")
    tick = src[
        src.index("async def _async_auto_schedule_tick"):
        src.index("@property\n    def maintenance_mode")
    ]
    own = tick.index("self._auto_schedule_owns_pump = True")
    call = tick.index('"homeassistant", "turn_on"')
    assert own < call


def test_timed_run_persists_before_pump_turn_on() -> None:
    src = COORDINATOR.read_text(encoding="utf-8")
    block = src[
        src.index("async def async_start_auto_filter"):
        src.index("async def async_stop_auto_filter")
    ]
    persist = block.index("await self._async_persist_state()")
    call = block.index('"homeassistant", "turn_on"')
    assert persist < call


def test_measure_flash_only_follows_successful_call() -> None:
    src = CARD.read_text(encoding="utf-8")
    block = src[
        src.index('if (action === "measure")'):
        src.index('if (action === "auto_schedule")')
    ]
    assert "Promise.resolve(this._call(ent, \"press\"))" in block
    assert ".then(() => this._flashMeasureButton())" in block
    assert ".catch(" in block


def test_pump_commands_require_available_control_entity() -> None:
    src = COORDINATOR.read_text(encoding="utf-8")
    assert "def _controllable_pump_state" in src
    assert "self._state(pump) in BAD_STATES" in src
    assert "pump_is_on = self._controllable_pump_state()" in src
    finish = src[
        src.index("async def _async_finish_auto_filter"):
        src.index("async def _async_restore_auto_filter_timer")
    ]
    assert "pump_state = self._controllable_pump_state()" in finish
    assert "if pump_state is None:" in finish


def test_unavailable_timed_pump_keeps_ownership_and_end_time() -> None:
    src = COORDINATOR.read_text(encoding="utf-8")
    finish = src[
        src.index("async def _async_finish_auto_filter"):
        src.index("async def _async_restore_auto_filter_timer")
    ]
    unknown = finish[
        finish.index("if pump_state is None:"):
        finish.index("if pump_state is True:")
    ]
    assert "_auto_filter_end = None" not in unknown
    assert "_auto_filter_owns_pump = False" not in unknown
    assert "async_call_later" in unknown
