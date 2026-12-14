"""Coordinator for Pool Pilot."""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging, math, uuid, json
from typing import Any, Callable
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, UnitOfTemperature
from homeassistant.core import HomeAssistant, Event, callback
from homeassistant.helpers.event import async_track_state_change_event, EventStateChangedData, async_call_later, async_track_time_interval, async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.components import persistent_notification
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util
from .const import *

_LOGGER = logging.getLogger(__name__)
BAD_STATES = {STATE_UNKNOWN, STATE_UNAVAILABLE, None, ""}

def effective_filtering_mode(entry: ConfigEntry) -> str:
    """Return the active mode, falling back to the saved inactive mode."""
    coordinator = getattr(entry, "runtime_data", None)
    if coordinator is not None and coordinator._auto_schedule_enabled:
        return "auto"
    saved_mode = entry.options.get(CONF_FILTERING_MODE, entry.data.get(CONF_FILTERING_MODE))
    return "manual" if saved_mode == "manual" else "off"


PRODUCT_CATEGORY_ALIASES = {
    "chlorine": "chlorine_slow",
    "chlore": "chlorine_slow",
    "slow_chlorine": "chlorine_slow",
    "chlore_lent": "chlorine_slow",
    "shock_chlorine": "chlorine_shock",
    "chlore_choc": "chlorine_shock",
    "liquid_chlorine": "chlorine_liquid",
    "chlore_liquide": "chlorine_liquid",
    "anti_algae": "algaecide",
    "anti_algues": "algaecide",
    "tac_plus": "alkalinity",
    "tac_minus": "alkalinity_minus",
    "th_plus": "hardness_plus",
    "th_minus": "hardness_minus",
    "oxygen": "active_oxygen",
    "oxygene_actif": "active_oxygen",
}

PRODUCT_CATEGORY_LABELS = {
    "ph_minus": "pH-",
    "ph_plus": "pH+",
    "chlorine_slow": "Chlore lent",
    "chlorine_shock": "Chlore choc",
    "chlorine_liquid": "Chlore liquide",
    "bromine": "Brome",
    "active_oxygen": "Oxygène actif",
    "alkalinity": "TAC+",
    "alkalinity_minus": "TAC-",
    "hardness_plus": "TH+",
    "hardness_minus": "TH-",
    "stabilizer": "Stabilisant",
    "algaecide": "Anti-algues",
    "clarifier": "Clarifiant",
    "flocculant": "Floculant",
    "wintering": "Hivernage",
    "salt": "Sel",
    "other": "Autre",
}

def normalize_product_category(category: Any) -> str:
    raw = str(category or "other").strip()
    return PRODUCT_CATEGORY_ALIASES.get(raw, raw)

STORAGE_VERSION = 1
STORAGE_KEY = f"{DOMAIN}_pool_house"

@dataclass
class ChemicalProduct:
    id: str
    name: str
    category: str
    dosage_quantity: float
    dosage_unit: str
    volume_basis_m3: float = 10.0
    effect_delta: float | None = None
    stock_quantity: float | None = None
    stock_unit: str | None = None
    notes: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChemicalProduct":
        raw_notes = data.get("notes")
        notes_payload: dict[str, Any] = {}
        if raw_notes:
            try:
                parsed = json.loads(raw_notes) if isinstance(raw_notes, str) else raw_notes
                if isinstance(parsed, dict):
                    notes_payload.update(parsed)
                else:
                    notes_payload["notes_text"] = str(raw_notes)
            except Exception:
                notes_payload["notes_text"] = str(raw_notes)
        # Accepte aussi les champs envoyés directement par la carte Pool House.
        for key in ("brand", "form", "unit_weight_g", "multifunction", "dissolution", "stabilized", "treatment_place", "shock_dose_amount", "initial_dose_amount"):
            if data.get(key) not in (None, ""):
                notes_payload[key] = data.get(key)
        notes = json.dumps(notes_payload, ensure_ascii=False) if notes_payload else None
        category = normalize_product_category(data.get("category") or data.get("product_type") or "other")
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex[:10]),
            name=str(data.get("name") or "Produit"),
            category=category,
            dosage_quantity=float(data.get("dosage_quantity") or data.get("normal_dose_amount") or 0),
            dosage_unit=str(data.get("dosage_unit") or data.get("dose_unit") or data.get("stock_unit") or "g"),
            volume_basis_m3=float(data.get("volume_basis_m3") or data.get("reference_volume_m3") or 10.0),
            effect_delta=float(data["effect_delta"]) if data.get("effect_delta") not in (None, "", 0) else None,
            stock_quantity=float(data["stock_quantity"]) if data.get("stock_quantity") not in (None, "") else None,
            stock_unit=str(data.get("stock_unit") or data.get("unit") or data.get("dosage_unit") or "g"),
            notes=notes,
        )

    def as_dict(self) -> dict[str, Any]:
        extra: dict[str, Any] = {}
        if self.notes:
            try:
                parsed = json.loads(self.notes)
                if isinstance(parsed, dict):
                    extra = parsed
            except Exception:
                extra = {"notes_text": self.notes}
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "category_label": PRODUCT_CATEGORY_LABELS.get(self.category, self.category),
            "dosage_quantity": self.dosage_quantity,
            "dosage_unit": self.dosage_unit,
            "volume_basis_m3": self.volume_basis_m3,
            "effect_delta": self.effect_delta,
            "stock_quantity": self.stock_quantity,
            "stock_unit": self.stock_unit,
            "notes": self.notes,
            **extra,
        }

@dataclass
class ProductRecommendation:
    product_id: str
    product_name: str
    category: str
    quantity: float
    unit: str
    reason: str
    aftercare: str = "Laisser filtrer puis contrôler à nouveau dans 24 h."
    stock_after: float | None = None
    stock_unit: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "product_id": self.product_id,
            "product_name": self.product_name,
            "category": self.category,
            "quantity": round(self.quantity, 2),
            "unit": self.unit,
            "reason": self.reason,
            "aftercare": self.aftercare,
            "stock_after": round(self.stock_after, 2) if self.stock_after is not None else None,
            "stock_unit": self.stock_unit,
        }

@dataclass
class TreatmentRecommendation:
    action: str
    title: str
    message: str
    treatment: str
    entity_id: str | None = None
    service: str | None = None
    icon: str = "mdi:information-outline"

    def as_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "title": self.title,
            "message": self.message,
            "treatment": self.treatment,
            "entity_id": self.entity_id,
            "service": self.service,
            "icon": self.icon,
        }

@dataclass
class PoolPilotData:
    water_temp_c: float | None = None
    ph: float | None = None
    orp: float | None = None
    free_chlorine: float | None = None
    estimated_free_chlorine: float | None = None
    active_chlorine: float | None = None
    active_chlorine_percent: float | None = None
    chlorine_mode_used: str = "unknown"
    chlorine_source: str = "unknown"
    disinfection_power: str = "unknown"
    lsi: float | None = None
    lsi_status: str = "unknown"
    phs: float | None = None
    minf: float | None = None
    tds: float | None = None
    taylor_status: str = "unknown"
    taylor_comment: str = ""
    alkalinity: float | None = None
    calcium: float | None = None
    cya: float | None = None
    salt: float | None = None
    strip_test: dict[str, Any] = field(default_factory=dict)
    raw_measurements: list[dict[str, Any]] = field(default_factory=list)
    maintenance_journal: list[dict[str, Any]] = field(default_factory=list)
    forecast_temp_c: float | None = None
    pump_on: bool | None = None
    heatpump_on: bool | None = None
    maintenance_mode: bool = False
    electrolyzer_type: str = ELECTROLYZER_TYPE_NONE
    electrolyzer_on: bool | None = None
    electrolyzer_output_percent: float | None = None
    electrolyzer_boost_on: bool | None = None
    electrolyzer_status: str | None = None
    recommended_filter_hours: float | None = None
    weather_factor: float = 1.0
    chemistry_status: str = "unknown"
    bathing_status: str = "unknown"
    action_summary: str = "Aucune donnée"
    alerts: list[str] = field(default_factory=list)
    pool_alerts: list[dict[str, Any]] = field(default_factory=list)
    algae_risk_score: float = 0.0
    algae_risk_level: str = "low"
    health_score: float = 100.0
    has_active_alert: bool = False
    alert_summary: str = "Aucune alerte"
    correction_active_until: datetime | None = None
    correction_summary: str | None = None
    vigilance: dict[str, Any] = field(default_factory=dict)
    recommendations: list[ProductRecommendation] = field(default_factory=list)
    treatment_recommendations: list[TreatmentRecommendation] = field(default_factory=list)
    pool_type: str = POOL_TYPE_CHLORINE
    products: list[ChemicalProduct] = field(default_factory=list)
    last_product_confirmed: str | None = None
    last_updated: datetime | None = None
    auto_filter_active: bool = False
    auto_filter_end: datetime | None = None
    auto_filter_remaining_hours: float | None = None
    auto_filter_summary: str = "idle"
    auto_schedule_enabled: bool = False
    auto_schedule_status: str = "disabled"
    auto_schedule_windows: list[dict[str, str]] = field(default_factory=list)
    auto_schedule_next_start: datetime | None = None
    auto_schedule_target_hours: float | None = None
    auto_schedule_done_hours: float | None = None
    filtration_progress_percent: float | None = None
    filtration_remaining_hours: float | None = None
    auto_schedule_end_limit: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)

class PoolPilotCoordinator(DataUpdateCoordinator[PoolPilotData]):
    config_entry: ConfigEntry
    _unsubscribe: Callable[[], None] | None = None

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, name=f"{DOMAIN}_{entry.entry_id}", update_interval=None)
        self.config_entry = entry
        self._last_product_confirmed: str | None = None
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{STORAGE_KEY}_{entry.entry_id}")
        self.products: dict[str, ChemicalProduct] = {}
        self._startup_unsub: Callable[[], None] | None = None
        self._shutdown: bool = False
        self._auto_filter_unsub: Callable[[], None] | None = None
        self._auto_filter_start: datetime | None = None
        self._auto_filter_end: datetime | None = None
        self._auto_filter_owns_pump: bool = False
        self._auto_schedule_enabled: bool = False
        self._maintenance_mode: bool = False
        self._auto_schedule_unsub: Callable[[], None] | None = None
        self._auto_schedule_owns_pump: bool = False
        self.strip_test: dict[str, Any] = {}
        self.raw_measurements: list[dict[str, Any]] = []
        self.maintenance_journal: list[dict[str, Any]] = []
        self._auto_schedule_day = None
        self._auto_schedule_seconds_today: float = 0.0
        self._auto_schedule_last_tick: datetime | None = None
        self._forecast_daily_max_c: float | None = None
        self._forecast_daily_max_date: str | None = None
        self._forecast_daily_source: str | None = None
        self._daily_summary_unsub: Callable[[], None] | None = None
        self._last_notified_alert_key: str | None = None
        self._last_notified_recommendation_key: str | None = None
        self._last_stock_low_day: str | None = None
        self._last_strip_reminder_day: str | None = None
        self._last_filtration_notification_state: str | None = None
        self._journal_alert_keys: set[str] = set()
        self._last_journal_summary_day: str | None = None

    @property
    def pool_name(self) -> str:
        return str(self.config_entry.data.get(CONF_POOL_NAME, "Piscine"))

    def option(self, key: str, default: Any) -> Any:
        return self.config_entry.options.get(key, self.config_entry.data.get(key, default))

    async def async_setup(self) -> None:
        # Keep Home Assistant startup non-blocking. Do not call weather services,
        # pump services, notification services, or heavy calculations while HA is booting.
        try:
            await self.async_load_products()
        except Exception:
            _LOGGER.exception("Pool Pilot: product storage load failed")
        try:
            await self.async_load_scheduler_state()
        except Exception:
            _LOGGER.exception("Pool Pilot: scheduler storage load failed")

        # Publish a minimal data object immediately so platforms can be created.
        self.async_set_updated_data(PoolPilotData(last_updated=dt_util.now()))

        entities = [self.config_entry.data.get(k) for k in (
            CONF_TEMP_ENTITY, CONF_PH_ENTITY, CONF_ORP_ENTITY, CONF_FC_ENTITY, CONF_TA_ENTITY,
            CONF_CH_ENTITY, CONF_CYA_ENTITY, CONF_SALT_ENTITY, CONF_PUMP_SWITCH, CONF_PUMP_STATE, CONF_HEATPUMP_ENTITY,
            CONF_WEATHER_ENTITY, CONF_FORECAST_TEMP_ENTITY)]
        entities = [e for e in entities if e]
        if entities:
            self._unsubscribe = async_track_state_change_event(self.hass, entities, self._async_state_changed)

        # Delay background jobs until after HA has had time to start. Keep the
        # unsubscribe callback so a config-entry reload cannot leave an old
        # coordinator alive in the background.
        self._shutdown = False
        self._startup_unsub = async_call_later(
            self.hass, 30, self._async_startup_refresh_later
        )

    async def _async_startup_refresh_later(self, _now=None) -> None:
        self._startup_unsub = None
        if self._shutdown:
            return
        try:
            await self._async_restore_auto_filter_timer()
        except Exception:
            _LOGGER.exception("Pool Pilot: timed filtration restore failed")
        if self._shutdown:
            return
        try:
            await self._async_refresh_forecast_daily_max()
        except Exception:
            _LOGGER.exception("Pool Pilot: startup weather refresh failed")
        try:
            await self.async_request_refresh()
        except Exception:
            _LOGGER.exception("Pool Pilot: startup data refresh failed")
        try:
            if self._shutdown:
                return
            if self._auto_schedule_unsub:
                self._auto_schedule_unsub()
            self._auto_schedule_unsub = async_track_time_interval(
                self.hass, self._async_auto_schedule_tick, timedelta(minutes=1)
            )
            self._setup_daily_summary_timer()
            await self._async_auto_schedule_tick(dt_util.now())
        except Exception:
            _LOGGER.exception("Pool Pilot: startup timer setup failed")

    async def async_shutdown(self) -> None:
        """Stop every callback owned by this coordinator and persist runtime state."""
        self._shutdown = True
        if self._startup_unsub:
            self._startup_unsub(); self._startup_unsub = None
        if self._unsubscribe:
            self._unsubscribe(); self._unsubscribe = None
        if self._auto_filter_unsub:
            self._auto_filter_unsub(); self._auto_filter_unsub = None
        if self._auto_schedule_unsub:
            self._auto_schedule_unsub(); self._auto_schedule_unsub = None
        if self._daily_summary_unsub:
            self._daily_summary_unsub(); self._daily_summary_unsub = None
        try:
            await self._async_persist_state()
        except Exception:
            _LOGGER.exception("Pool Pilot: failed to persist scheduler state during shutdown")


    def _notification_services(self) -> list[str]:
        raw = self.option(CONF_NOTIFY_MOBILE_SERVICES, "")
        if isinstance(raw, list):
            items = raw
        else:
            items = str(raw or "").replace(";", ",").split(",")
        services: list[str] = []
        for item in items:
            s = str(item or "").strip()
            if not s:
                continue
            if s.startswith("notify."):
                s = s.split(".", 1)[1]
            services.append(s)
        return services

    async def async_set_notification_preferences(self, **kwargs: Any) -> None:
        new_options = dict(self.config_entry.options)
        mapping = {
            "enabled": CONF_NOTIFICATIONS_ENABLED,
            "persistent": CONF_NOTIFY_PERSISTENT,
            "mobile_services": CONF_NOTIFY_MOBILE_SERVICES,
            "daily_summary_enabled": CONF_NOTIFY_DAILY_SUMMARY_ENABLED,
            "daily_summary_time": CONF_NOTIFY_DAILY_SUMMARY_TIME,
            "stock_low_enabled": CONF_NOTIFY_STOCK_LOW_ENABLED,
            "alerts_enabled": CONF_NOTIFY_ALERTS_ENABLED,
            "recommendations_enabled": CONF_NOTIFY_RECOMMENDATIONS_ENABLED,
            "filtration_enabled": CONF_NOTIFY_FILTRATION_ENABLED,
            "strip_test_enabled": CONF_NOTIFY_STRIP_TEST_ENABLED,
            "strip_test_days": CONF_NOTIFY_STRIP_TEST_DAYS,
        }
        for src, dst in mapping.items():
            if src in kwargs and kwargs[src] is not None:
                value = kwargs[src]
                if dst == CONF_NOTIFY_MOBILE_SERVICES and isinstance(value, list):
                    value = ",".join(str(v) for v in value if v)
                new_options[dst] = value
        self.hass.config_entries.async_update_entry(self.config_entry, options=new_options)
        if not self._shutdown:
            self._setup_daily_summary_timer()
            await self.async_request_refresh()

    async def async_send_test_notification(self) -> None:
        await self._send_notification("Test Pool Pilot", "Les notifications Pool Pilot sont correctement configurées.", tag="test", force=True)

    async def _send_notification(self, title: str, message: str, tag: str = "pool_pilot", force: bool = False) -> None:
        if self._shutdown:
            return
        if not force and not self.option(CONF_NOTIFICATIONS_ENABLED, DEFAULT_NOTIFICATIONS_ENABLED):
            return
        if self.option(CONF_NOTIFY_PERSISTENT, DEFAULT_NOTIFY_PERSISTENT):
            try:
                persistent_notification.async_create(self.hass, message, title=title, notification_id=f"pool_pilot_{tag}")
            except Exception:
                _LOGGER.exception("Unable to create Pool Pilot persistent notification")
        for service in self._notification_services():
            try:
                await self.hass.services.async_call(
                    "notify",
                    service,
                    {"title": title, "message": message, "data": {"tag": f"pool_pilot_{tag}"}},
                    blocking=False,
                )
            except Exception:
                _LOGGER.exception("Unable to send Pool Pilot mobile notification to %s", service)

    def _setup_daily_summary_timer(self) -> None:
        if self._shutdown:
            return
        if self._daily_summary_unsub:
            self._daily_summary_unsub()
            self._daily_summary_unsub = None
        if not self.option(CONF_NOTIFY_DAILY_SUMMARY_ENABLED, DEFAULT_NOTIFY_DAILY_SUMMARY_ENABLED):
            return
        raw = str(self.option(CONF_NOTIFY_DAILY_SUMMARY_TIME, DEFAULT_NOTIFY_DAILY_SUMMARY_TIME) or "09:00")
        try:
            hour, minute = [int(x) for x in raw.split(":")[:2]]
        except Exception:
            hour, minute = 9, 0
        self._daily_summary_unsub = async_track_time_change(self.hass, self._async_daily_summary, hour=hour, minute=minute, second=0)

    async def _async_daily_summary(self, now: datetime) -> None:
        if self._shutdown:
            return
        data = self.data or self._calculate()
        msg = [
            f"Qualité de l'eau : {round(data.health_score, 1)} %",
            f"Filtration recommandée : {self._fmt_quantity(data.recommended_filter_hours, 'h') if data.recommended_filter_hours is not None else '—'}",
        ]
        if data.recommendations:
            r = data.recommendations[0]
            msg.append(f"Action : ajouter {self._fmt_quantity(r.quantity, r.unit)} de {r.product_name}")
        elif data.alert_summary and data.has_active_alert:
            msg.append(data.alert_summary)
        else:
            msg.append("Rien à faire aujourd'hui.")
        await self._send_notification("Résumé Pool Pilot", "\n".join(msg), tag="daily_summary")

    def _low_stock_recommendations(self, data: PoolPilotData) -> list[str]:
        lows: list[str] = []
        for product in data.products:
            if product.stock_quantity is None:
                continue
            try:
                stock = float(product.stock_quantity)
            except Exception:
                continue
            if stock <= 0:
                lows.append(f"{product.name} : stock vide")
            elif stock <= 1:
                lows.append(f"{product.name} : stock faible ({stock:g} {product.stock_unit or ''})")
        return lows[:3]

    async def _handle_notifications(self, data: PoolPilotData) -> None:
        if not self.option(CONF_NOTIFICATIONS_ENABLED, DEFAULT_NOTIFICATIONS_ENABLED):
            return

        now = dt_util.now()
        today = now.date().isoformat()
        persist_markers = False

        primary = data.pool_alerts[0] if data.pool_alerts else None
        alert_key = str(primary.get("id") or primary.get("title")) if primary else None
        if (
            self.option(CONF_NOTIFY_ALERTS_ENABLED, DEFAULT_NOTIFY_ALERTS_ENABLED)
            and alert_key
            and alert_key != self._last_notified_alert_key
        ):
            self._last_notified_alert_key = alert_key
            msg = str(
                primary.get("summary")
                or primary.get("description")
                or data.alert_summary
                or "Alerte Pool Pilot"
            )
            if data.recommendations:
                r = data.recommendations[0]
                msg += f"\nAction : ajouter {self._fmt_quantity(r.quantity, r.unit)} de {r.product_name}."
            await self._send_notification(
                f"Pool Pilot — {primary.get('title', 'Alerte')}",
                msg,
                tag=f"alert_{alert_key}",
            )
            self.hass.bus.async_fire(
                "pool_pilot_alert_created",
                {
                    "entry_id": self.config_entry.entry_id,
                    "pool": self.pool_name,
                    "alert": primary,
                },
            )
        elif not alert_key and self._last_notified_alert_key:
            await self._send_notification(
                "Pool Pilot — alerte résolue",
                "L'alerte active est terminée.",
                tag="alert_resolved",
            )
            self.hass.bus.async_fire(
                "pool_pilot_alert_resolved",
                {"entry_id": self.config_entry.entry_id, "pool": self.pool_name},
            )
            self._last_notified_alert_key = None

        rec_key = None
        if data.recommendations:
            r = data.recommendations[0]
            rec_key = f"{r.product_id}:{round(float(r.quantity or 0), 3)}:{r.unit}"
        if (
            self.option(
                CONF_NOTIFY_RECOMMENDATIONS_ENABLED,
                DEFAULT_NOTIFY_RECOMMENDATIONS_ENABLED,
            )
            and rec_key
            and rec_key != self._last_notified_recommendation_key
        ):
            self._last_notified_recommendation_key = rec_key
            r = data.recommendations[0]
            await self._send_notification(
                "Pool Pilot — recommandation",
                f"Ajouter {self._fmt_quantity(r.quantity, r.unit)} de {r.product_name}.",
                tag="recommendation",
            )
            self.hass.bus.async_fire(
                "pool_pilot_recommendation_created",
                {
                    "entry_id": self.config_entry.entry_id,
                    "pool": self.pool_name,
                    "recommendation": r.as_dict(),
                },
            )
        elif not rec_key:
            self._last_notified_recommendation_key = None

        if (
            self.option(CONF_NOTIFY_STOCK_LOW_ENABLED, DEFAULT_NOTIFY_STOCK_LOW_ENABLED)
            and self._last_stock_low_day != today
        ):
            lows = self._low_stock_recommendations(data)
            if lows:
                self._last_stock_low_day = today
                await self._send_notification(
                    "Pool Pilot — stock faible", "\n".join(lows), tag="stock_low"
                )
                self.hass.bus.async_fire(
                    "pool_pilot_stock_low",
                    {
                        "entry_id": self.config_entry.entry_id,
                        "pool": self.pool_name,
                        "items": lows,
                    },
                )

        # Strip-test reminder, at most once per calendar day while overdue.
        if self.option(CONF_NOTIFY_STRIP_TEST_ENABLED, DEFAULT_NOTIFY_STRIP_TEST_ENABLED):
            reminder_days = int(
                self.option(CONF_NOTIFY_STRIP_TEST_DAYS, DEFAULT_NOTIFY_STRIP_TEST_DAYS)
                or DEFAULT_NOTIFY_STRIP_TEST_DAYS
            )
            reminder_days = max(1, min(30, reminder_days))
            updated = self._stored_datetime(self.strip_test.get("updated_at"))
            overdue = updated is None or (now - updated) >= timedelta(days=reminder_days)
            if overdue and self._last_strip_reminder_day != today:
                if updated is None:
                    message = "Aucun test bandelette n'est encore enregistré."
                else:
                    age_days = max(0, (now.date() - updated.date()).days)
                    message = (
                        f"Le dernier test bandelette date de {age_days} jour"
                        f"{'s' if age_days > 1 else ''}. Pensez à refaire un contrôle."
                    )
                await self._send_notification(
                    "Pool Pilot — rappel test bandelette",
                    message,
                    tag="strip_test_reminder",
                )
                self._last_strip_reminder_day = today
                persist_markers = True

        # Automatic-filtration notifications are transition-based and persisted.
        filtration_state = "idle"
        if self._auto_filter_end is not None:
            filtration_state = (
                "timed_stopping"
                if self._auto_filter_owns_pump and now >= self._auto_filter_end
                else "timed_running"
            )
        elif self._auto_schedule_owns_pump:
            filtration_state = "smart_running"
        elif self._auto_schedule_enabled and data.auto_schedule_status == "done":
            filtration_state = "smart_done"

        previous_filtration_state = self._last_filtration_notification_state
        if filtration_state != previous_filtration_state:
            if self.option(
                CONF_NOTIFY_FILTRATION_ENABLED,
                DEFAULT_NOTIFY_FILTRATION_ENABLED,
            ):
                if filtration_state in {"timed_running", "smart_running"} and previous_filtration_state not in {"timed_running", "smart_running"}:
                    await self._send_notification(
                        "Pool Pilot — filtration démarrée",
                        "La filtration automatique vient de démarrer.",
                        tag="filtration_started",
                    )
                elif filtration_state in {"idle", "smart_done"} and previous_filtration_state in {"timed_running", "timed_stopping", "smart_running"}:
                    await self._send_notification(
                        "Pool Pilot — filtration terminée",
                        "La filtration automatique est terminée.",
                        tag="filtration_finished",
                    )
            self._last_filtration_notification_state = filtration_state
            persist_markers = True

        if persist_markers:
            await self._async_persist_state()


    def _available_notify_services(self) -> list[str]:
        try:
            services = self.hass.services.async_services().get("notify", {})
        except Exception:
            services = {}
        result = []
        for name in sorted(services):
            if name.startswith("mobile_app_"):
                result.append(f"notify.{name}")
        for name in sorted(services):
            full = f"notify.{name}"
            if full not in result and name not in ("persistent_notification",):
                result.append(full)
        return result

    def notification_preferences(self) -> dict[str, Any]:
        return {
            "enabled": bool(self.option(CONF_NOTIFICATIONS_ENABLED, DEFAULT_NOTIFICATIONS_ENABLED)),
            "persistent": bool(self.option(CONF_NOTIFY_PERSISTENT, DEFAULT_NOTIFY_PERSISTENT)),
            "mobile_services": self._notification_services(),
            "available_mobile_services": self._available_notify_services(),
            "daily_summary_enabled": bool(self.option(CONF_NOTIFY_DAILY_SUMMARY_ENABLED, DEFAULT_NOTIFY_DAILY_SUMMARY_ENABLED)),
            "daily_summary_time": str(self.option(CONF_NOTIFY_DAILY_SUMMARY_TIME, DEFAULT_NOTIFY_DAILY_SUMMARY_TIME)),
            "stock_low_enabled": bool(self.option(CONF_NOTIFY_STOCK_LOW_ENABLED, DEFAULT_NOTIFY_STOCK_LOW_ENABLED)),
            "alerts_enabled": bool(self.option(CONF_NOTIFY_ALERTS_ENABLED, DEFAULT_NOTIFY_ALERTS_ENABLED)),
            "recommendations_enabled": bool(self.option(CONF_NOTIFY_RECOMMENDATIONS_ENABLED, DEFAULT_NOTIFY_RECOMMENDATIONS_ENABLED)),
            "filtration_enabled": bool(self.option(CONF_NOTIFY_FILTRATION_ENABLED, DEFAULT_NOTIFY_FILTRATION_ENABLED)),
            "strip_test_enabled": bool(self.option(CONF_NOTIFY_STRIP_TEST_ENABLED, DEFAULT_NOTIFY_STRIP_TEST_ENABLED)),
            "strip_test_days": int(self.option(CONF_NOTIFY_STRIP_TEST_DAYS, DEFAULT_NOTIFY_STRIP_TEST_DAYS) or DEFAULT_NOTIFY_STRIP_TEST_DAYS),
        }

    async def async_load_products(self) -> None:
        stored = await self._store.async_load() or {}
        self.products = {p.id: p for p in [ChemicalProduct.from_dict(x) for x in stored.get("products", [])]}
        self.strip_test = dict(stored.get("strip_test", {}))
        self.raw_measurements = list(stored.get("raw_measurements", []))
        self.maintenance_journal = list(stored.get("maintenance_journal", []))

    @staticmethod
    def _stored_datetime(value: Any) -> datetime | None:
        if not value:
            return None
        try:
            parsed = dt_util.parse_datetime(str(value))
            return dt_util.as_local(parsed) if parsed else None
        except Exception:
            return None

    async def async_load_scheduler_state(self) -> None:
        stored = await self._store.async_load() or {}
        self._auto_schedule_enabled = bool(stored.get("auto_schedule_enabled", False))
        self._maintenance_mode = bool(stored.get("maintenance_mode", False))
        self._journal_alert_keys = set(stored.get("journal_alert_keys", []))
        self._last_journal_summary_day = stored.get("last_journal_summary_day")
        self._last_strip_reminder_day = stored.get("last_strip_reminder_day")
        self._last_filtration_notification_state = stored.get("last_filtration_notification_state")
        self._auto_schedule_day = stored.get("auto_schedule_day")
        self._auto_schedule_seconds_today = float(stored.get("auto_schedule_seconds_today", 0.0) or 0.0)
        self._auto_schedule_owns_pump = bool(stored.get("auto_schedule_owns_pump", False))
        self._auto_filter_start = self._stored_datetime(stored.get("auto_filter_start"))
        self._auto_filter_end = self._stored_datetime(stored.get("auto_filter_end"))
        self._auto_filter_owns_pump = bool(stored.get("auto_filter_owns_pump", False))

    def _storage_payload(self) -> dict[str, Any]:
        return {
            "products": [p.as_dict() for p in self.products.values()],
            "auto_schedule_enabled": self._auto_schedule_enabled,
            "auto_schedule_owns_pump": self._auto_schedule_owns_pump,
            "auto_filter_start": self._auto_filter_start.isoformat() if self._auto_filter_start else None,
            "auto_filter_end": self._auto_filter_end.isoformat() if self._auto_filter_end else None,
            "auto_filter_owns_pump": self._auto_filter_owns_pump,
            "strip_test": self.strip_test,
            "raw_measurements": self.raw_measurements,
            "maintenance_journal": self.maintenance_journal,
            "auto_schedule_day": self._auto_schedule_day,
            "auto_schedule_seconds_today": self._auto_schedule_seconds_today,
            "maintenance_mode": self._maintenance_mode,
            "journal_alert_keys": sorted(self._journal_alert_keys),
            "last_journal_summary_day": self._last_journal_summary_day,
            "last_strip_reminder_day": self._last_strip_reminder_day,
            "last_filtration_notification_state": self._last_filtration_notification_state,
        }

    async def _async_persist_state(self) -> None:
        await self._store.async_save(self._storage_payload())

    async def async_save_products(self) -> None:
        await self._async_persist_state()
        self.async_set_updated_data(self._calculate())

    async def async_add_product(self, **data: Any) -> str:
        product = ChemicalProduct.from_dict(data)
        self.products[product.id] = product
        await self.async_save_products()
        return product.id

    async def async_update_product(self, **data: Any) -> str:
        """Update an existing Pool House product.

        This is intentionally tolerant: if the product does not exist yet, it is
        created with the supplied id. This allows the Lovelace editor pencil
        button to use a single save action.
        """
        product = ChemicalProduct.from_dict(data)
        self.products[product.id] = product
        await self.async_save_products()
        return product.id

    async def async_remove_product(self, product_id: str) -> None:
        self.products.pop(product_id, None)
        await self.async_save_products()

    async def async_set_product_stock(self, product_id: str, stock_quantity: float, stock_unit: str | None = None) -> None:
        if product_id not in self.products:
            raise ValueError(f"Produit inconnu: {product_id}")
        p = self.products[product_id]
        p.stock_quantity = float(stock_quantity)
        if stock_unit:
            p.stock_unit = stock_unit
        await self.async_save_products()

    async def async_confirm_product_added(self, product_id: str, quantity: float | None = None) -> None:
        if product_id not in self.products:
            raise ValueError(f"Produit inconnu: {product_id}")
        p = self.products[product_id]
        if quantity is None:
            rec = self._first_recommendation_for_category(p.category)
            quantity = rec.quantity if rec else p.dosage_quantity
        if p.stock_quantity is not None and p.stock_unit == p.dosage_unit:
            p.stock_quantity = max(0.0, p.stock_quantity - float(quantity))
        self._last_product_confirmed = f"{p.name}: {self._fmt_quantity(float(quantity), p.dosage_unit)} à {dt_util.now().strftime('%Y-%m-%d %H:%M')}"
        self._append_journal_entry("chemical", "Utilisation de produits chimiques", f"Ajout de {self._fmt_quantity(float(quantity), p.dosage_unit)} de {p.name}", product_id=p.id, product_name=p.name, quantity=float(quantity), unit=p.dosage_unit)
        await self.async_save_products()

    def confirm_product(self, category: str) -> None:
        rec = self._first_recommendation_for_category(category)
        if rec:
            self.hass.async_create_task(self.async_confirm_product_added(rec.product_id, rec.quantity))
        else:
            self._last_product_confirmed = f"{category} à {dt_util.now().strftime('%Y-%m-%d %H:%M')}"
            self.async_set_updated_data(self._calculate())



    def _journal_label(self, category: str) -> str:
        labels = {
            "water_quality": "Qualité de l'eau",
            "strip_test": "Nouveau test de bandelettes",
            "chemical": "Utilisation de produits chimiques",
            "stock": "Gestion des stocks",
            "equipment": "Nouvel équipement",
            "maintenance": "Entretien",
            "cleaning": "Nettoyage",
            "filter": "Lavage filtre",
            "drain": "Vidange de la piscine",
            "weather": "Événement climatique",
            "filtration": "Filtration",
            "note": "Note",
            "alert": "Alerte",
        }
        return labels.get(category, category or "Note")

    def _journal_color(self, category: str) -> str:
        colors = {
            "alert": "#ff1515",
            "water_quality": "#ff1515",
            "chemical": "#459be8",
            "stock": "#c414d9",
            "strip_test": "#2fcbd0",
            "equipment": "#b914d9",
            "maintenance": "#b914d9",
            "cleaning": "#b914d9",
            "filter": "#b914d9",
            "drain": "#2ea8df",
            "weather": "#f59f18",
            "filtration": "#2fcbd0",
            "note": "#64748b",
        }
        return colors.get(category, "#64748b")

    def _journal_icon(self, category: str) -> str:
        icons = {
            "alert": "mdi:close",
            "water_quality": "mdi:close",
            "chemical": "mdi:bottle-tonic-outline",
            "stock": "mdi:package-variant-closed",
            "strip_test": "mdi:test-tube",
            "equipment": "mdi:tools",
            "maintenance": "mdi:tools",
            "cleaning": "mdi:broom",
            "filter": "mdi:filter-outline",
            "drain": "mdi:water-percent",
            "weather": "mdi:weather-lightning",
            "filtration": "mdi:sync",
            "note": "mdi:note-text-outline",
        }
        return icons.get(category, "mdi:note-text-outline")

    def _append_journal_entry(self, category: str, title: str | None = None, description: str | None = None, **extra: Any) -> str:
        now = dt_util.now()
        entry_id = str(extra.pop("id", None) or uuid.uuid4().hex[:10])
        category = category or "note"
        entry = {
            "id": entry_id,
            "date": now.isoformat(),
            "datetime": now.strftime("%d/%m %H:%M"),
            "category": category,
            "category_label": self._journal_label(category),
            "title": title or self._journal_label(category),
            "description": description or "",
            "icon": self._journal_icon(category),
            "color": self._journal_color(category),
            **{k: v for k, v in extra.items() if v is not None},
        }
        self.maintenance_journal.insert(0, entry)
        self.maintenance_journal = self.maintenance_journal[:250]
        return entry_id

    async def async_add_journal_entry(self, **data: Any) -> str:
        category = str(data.get("category") or "note")
        title = data.get("title") or self._journal_label(category)
        description = data.get("description") or data.get("comment") or ""
        extra = {k: v for k, v in data.items() if k not in ("category", "title", "description", "comment")}
        entry_id = self._append_journal_entry(category, str(title), str(description), **extra)
        await self.async_save_products()
        return entry_id

    async def async_remove_journal_entry(self, entry_id: str) -> None:
        self.maintenance_journal = [e for e in self.maintenance_journal if str(e.get("id")) != str(entry_id)]
        await self.async_save_products()

    async def async_update_journal_entry(self, entry_id: str, **data: Any) -> None:
        now = dt_util.now()
        for entry in self.maintenance_journal:
            if str(entry.get("id")) == str(entry_id):
                if data.get("category"):
                    entry["category"] = str(data["category"])
                    entry["category_label"] = self._journal_label(entry["category"])
                    entry["icon"] = self._journal_icon(entry["category"])
                    entry["color"] = self._journal_color(entry["category"])
                if data.get("title") is not None:
                    entry["title"] = str(data.get("title") or self._journal_label(entry.get("category", "note")))
                if data.get("description") is not None or data.get("comment") is not None:
                    entry["description"] = str(data.get("description") if data.get("description") is not None else data.get("comment") or "")
                for key in ("quantity", "unit", "percent"):
                    if key in data:
                        entry[key] = data.get(key)
                entry["updated_at"] = now.isoformat()
                break
        await self.async_save_products()

    async def async_update_strip_test(self, **data: Any) -> None:
        """Save a manual strip-test / expert-mode measurement.

        The strip test is stored persistently in the integration Store, exposed
        through sensor.pool_pilot_strip_test attributes, and reused by Pool Pilot
        calculations for manual-only values such as TAC/TH/CYA.

        Live sensors remain the priority for pH / free chlorine when configured.
        Strip pH / free chlorine are used as fallback values when no live entity is
        available.
        """
        now = dt_util.now()

        aliases = {
            "ph": ("ph", "strip_ph"),
            "alkalinity": ("alkalinity", "tac", "strip_alkalinity"),
            "calcium": ("calcium", "hardness", "th", "strip_calcium"),
            "cya": ("cya", "stabilizer", "stabilisant", "strip_cya"),
            "free_chlorine": ("free_chlorine", "free_chlorine_slow", "chlorine_free", "chlore_libre", "strip_free_chlorine"),
            "total_chlorine": ("total_chlorine", "total_chlorine_slow", "chlorine_total", "chlore_total", "strip_total_chlorine"),
            "temperature": ("temperature", "temp", "strip_temperature"),
            "air_temperature": ("air_temperature", "air_temp", "temperature_air", "strip_air_temperature"),
        }

        cleaned: dict[str, Any] = {
            "updated_at": now.isoformat(),
            "updated_at_local": now.strftime("%d/%m/%Y %H:%M"),
            "source": "BAN",
        }

        for target, keys in aliases.items():
            value = None
            for key in keys:
                if data.get(key) not in (None, ""):
                    value = data.get(key)
                    break
            if value not in (None, ""):
                try:
                    cleaned[target] = float(value)
                except (TypeError, ValueError):
                    pass

        # Useful display conversions for the dashboard.
        if "alkalinity" in cleaned:
            cleaned["alkalinity_f"] = round(float(cleaned["alkalinity"]) / 10, 1)
        if "calcium" in cleaned:
            cleaned["calcium_f"] = round(float(cleaned["calcium"]) / 10, 1)

        self.strip_test.update(cleaned)

        row = {
            "datetime": now.strftime("%d/%m %H:%M"),
            "source": "BAN",
            "ph": cleaned.get("ph", self._float(self.config_entry.data.get(CONF_PH_ENTITY))),
            "orp": self._float(self.config_entry.data.get(CONF_ORP_ENTITY)),
            "temp": cleaned.get("temperature", self._temp_c(self.config_entry.data.get(CONF_TEMP_ENTITY))),
            "air_temperature": cleaned.get("air_temperature"),
            "alkalinity": cleaned.get("alkalinity"),
            "calcium": cleaned.get("calcium"),
            "cya": cleaned.get("cya"),
            "free_chlorine": cleaned.get("free_chlorine"),
            "total_chlorine": cleaned.get("total_chlorine"),
        }
        self.raw_measurements.insert(0, row)
        self.raw_measurements = self.raw_measurements[:50]
        details = []
        for label, key, unit in (
            ("pH", "ph", ""),
            ("TAC", "alkalinity", " ppm"),
            ("TH", "calcium", " ppm"),
            ("Stabilisant", "cya", " ppm"),
            ("Chlore libre", "free_chlorine", " ppm"),
            ("Chlore total", "total_chlorine", " ppm"),
            ("Température", "temperature", " °C"),
        ):
            if key in cleaned:
                details.append(f"{label}: {cleaned[key]}{unit}")
        self._append_journal_entry("strip_test", "Nouveau test de bandelettes", " · ".join(details), values=dict(cleaned))
        await self.async_save_products()

    async def async_set_auto_schedule_enabled(self, enabled: bool) -> None:
        """Enable or disable the daily recommended filtration planner."""
        self._auto_schedule_enabled = bool(enabled)
        if not self._auto_schedule_enabled:
            await self._async_scheduler_turn_pump_off_if_owned()
        await self.async_save_products()
        await self._async_auto_schedule_tick(dt_util.now())

    async def async_toggle_auto_schedule(self) -> None:
        await self.async_set_auto_schedule_enabled(not self._auto_schedule_enabled)

    def _parse_time_option(self, key: str, default: str) -> tuple[int, int]:
        """Parse HH:MM option safely."""
        raw = str(self.option(key, default) or default).strip()
        try:
            hour, minute = raw.split(":", 1)
            h = max(0, min(23, int(hour)))
            m = max(0, min(59, int(minute)))
            return h, m
        except Exception:
            h, m = default.split(":", 1)
            return int(h), int(m)

    def _allowed_window_today(
        self, reference: datetime | None = None
    ) -> tuple[datetime, datetime]:
        """Return the filtration window containing or following the reference time.

        For an overnight window such as 22:00 -> 06:00, times after midnight
        still belong to the window that started on the previous calendar day.
        """
        now = dt_util.as_local(reference or dt_util.now())
        today = now.date()
        base = dt_util.as_local(
            datetime.combine(today, datetime.min.time())
        ).replace(second=0, microsecond=0)
        placement = str(
            self.option(
                CONF_FILTRATION_PLACEMENT_MODE,
                DEFAULT_FILTRATION_PLACEMENT_MODE,
            )
        )
        if placement == FILTRATION_PLACEMENT_WINDOW:
            sh, sm = self._parse_time_option(CONF_AUTO_START_TIME, DEFAULT_AUTO_START_TIME)
            eh, em = self._parse_time_option(CONF_AUTO_END_TIME, DEFAULT_AUTO_END_TIME)
            start = base + timedelta(hours=sh, minutes=sm)
            same_day_end = base + timedelta(hours=eh, minutes=em)
            end = same_day_end
            if end <= start:
                end += timedelta(days=1)
                if now < same_day_end:
                    start -= timedelta(days=1)
                    end -= timedelta(days=1)
            return start, end

        try:
            data = self.data or self._calculate()
            target = float(data.recommended_filter_hours or 0.0)
        except Exception:
            target = 0.0
        target = min(24.0, max(0.1, target or 0.1))
        center_hour = float(self.option(CONF_FILTRATION_CENTER_HOUR, DEFAULT_FILTRATION_CENTER_HOUR))
        center_hour = max(0.0, min(23.5, center_hour))
        center = base + timedelta(hours=center_hour)
        start = center - timedelta(hours=target / 2)
        end = center + timedelta(hours=target / 2)
        day_end = base + timedelta(days=1)
        if start < base:
            end = min(day_end, end + (base - start))
            start = base
        if end > day_end:
            start = max(base, start - (end - day_end))
            end = day_end
        return start, end

    def _reset_auto_day_if_needed(self, reference: datetime | None = None) -> None:
        now = dt_util.as_local(reference or dt_util.now())
        start, _end = self._allowed_window_today(now)
        cycle_day = start.date().isoformat()
        if self._auto_schedule_day != cycle_day:
            self._auto_schedule_day = cycle_day
            self._auto_schedule_seconds_today = 0.0
            self._auto_schedule_last_tick = None
            # Keep pump ownership across a midnight boundary. The next tick
            # must still be able to stop a pump Pool Pilot started.

    def _auto_schedule_target_hours(self, recommended_hours: float | None = None) -> float:
        """Return the smart daily target, capped to 24h.

        During startup/_calculate(), avoid calling _calculate() recursively.
        """
        if recommended_hours is None:
            if self.data is not None:
                recommended_hours = self.data.recommended_filter_hours
            else:
                temp = self._temp_c(self.config_entry.data.get(CONF_TEMP_ENTITY))
                forecast = self._weather_forecast_temp()
                recommended_hours, _weather_factor = self._filter_hours(temp, forecast, None)
        target = float(recommended_hours or 0.0)
        target = max(0.0, min(target, 24.0))
        if str(self.option(CONF_FILTRATION_PLACEMENT_MODE, DEFAULT_FILTRATION_PLACEMENT_MODE)) == FILTRATION_PLACEMENT_WINDOW:
            start, end = self._allowed_window_today()
            target = min(target, max(0.0, (end - start).total_seconds() / 3600))
        return round(target, 2)

    def _today_schedule_windows(self) -> list[tuple[datetime, datetime]]:
        """Auto intelligent uses one allowed daily window.

        The pump starts at the beginning of the window, or immediately when the
        mode is enabled inside the window, then stops when the smart daily target
        is reached or at the end limit.
        """
        start, end = self._allowed_window_today()
        return [(start, end)]

    def _schedule_windows_as_dicts(self, recommended_hours: float | None = None) -> list[dict[str, str]]:
        done = round(self._auto_schedule_seconds_today / 3600, 2)
        target = self._auto_schedule_target_hours(recommended_hours)
        return [{"start": s.isoformat(), "end": e.isoformat(), "label": f"{s.strftime('%H:%M')} → {e.strftime('%H:%M')}", "target_hours": target, "done_hours": done} for s, e in self._today_schedule_windows()]

    def _next_schedule_start(self) -> datetime | None:
        if not self._auto_schedule_enabled:
            return None
        now = dt_util.now()
        self._reset_auto_day_if_needed(now)
        start, end = self._allowed_window_today(now)
        target = self._auto_schedule_target_hours()
        done = self._auto_schedule_seconds_today / 3600
        if now < start and done < target:
            return start
        if start <= now < end and done < target:
            return now
        return start + timedelta(days=1)

    def _entity_state_text(self, entity_id: str | None) -> str | None:
        if not entity_id:
            return None
        state = self.hass.states.get(entity_id)
        if state is None or state.state in BAD_STATES:
            return None
        return str(state.state)

    def _electrolyzer_snapshot(self) -> tuple[str, bool | None, float | None, bool | None, str | None]:
        etype = str(self.option(CONF_ELECTROLYZER_TYPE, DEFAULT_ELECTROLYZER_TYPE) or DEFAULT_ELECTROLYZER_TYPE)
        if etype not in ELECTROLYZER_TYPES:
            etype = DEFAULT_ELECTROLYZER_TYPE
        switch_entity = self.config_entry.data.get(CONF_ELECTROLYZER_SWITCH)
        output_entity = self.config_entry.data.get(CONF_ELECTROLYZER_OUTPUT_ENTITY)
        boost_entity = self.config_entry.data.get(CONF_ELECTROLYZER_BOOST_ENTITY)
        status_entity = self.config_entry.data.get(CONF_ELECTROLYZER_STATUS_ENTITY)
        output = self._float(output_entity)
        if output is not None:
            output = round(max(0.0, min(100.0, output)), 1)
        return (
            etype,
            self._is_on(switch_entity),
            output,
            self._is_on(boost_entity),
            self._entity_state_text(status_entity),
        )

    def _pump_control_entity(self) -> str | None:
        """Return the controllable pump entity, if configured."""
        entity_id = self.config_entry.data.get(CONF_PUMP_SWITCH)
        if not entity_id:
            return None
        domain = str(entity_id).split(".", 1)[0]
        return entity_id if domain in {"switch", "input_boolean"} else None

    def _pump_state_entity(self) -> str | None:
        """Return the entity used to read the pump state."""
        return (
            self.config_entry.data.get(CONF_PUMP_STATE)
            or self.config_entry.data.get(CONF_PUMP_SWITCH)
        )

    def _controllable_pump_state(self) -> bool | None:
        """Return pump on/off only when the control entity is available.

        A separate state sensor is useful for truth, but it must never make us
        issue commands through an unavailable switch/input_boolean.
        """
        pump = self._pump_control_entity()
        if not pump or self._state(pump) in BAD_STATES:
            return None
        state = self._is_on(self._pump_state_entity())
        return state if state is not None else self._is_on(pump)

    async def _async_scheduler_turn_pump_off_if_owned(self) -> bool:
        """Try to stop a smart-scheduler-owned pump.

        Returns True only when ownership can safely be released. If the state is
        unknown/unavailable, keep ownership so a later scheduler tick can retry.
        """
        pump = self._pump_control_entity()
        if self._shutdown:
            return False
        if not self._auto_schedule_owns_pump:
            return True
        if not pump:
            return False
        pump_state = self._controllable_pump_state()
        if pump_state is None:
            return False
        if pump_state is True:
            await self.hass.services.async_call(
                "homeassistant", "turn_off", {"entity_id": pump}, blocking=True
            )
        self._auto_schedule_owns_pump = False
        return True

    async def _async_auto_schedule_tick(self, now: datetime) -> None:
        """Run one smart-filtration reconciliation tick."""
        if self._shutdown:
            return
        if self._maintenance_mode:
            if self._auto_schedule_owns_pump:
                await self._async_scheduler_turn_pump_off_if_owned()
                await self._async_persist_state()
            return

        pump = self._pump_control_entity()
        if not pump:
            return

        now = dt_util.as_local(now)
        before = (
            self._auto_schedule_day,
            round(self._auto_schedule_seconds_today, 3),
            self._auto_schedule_owns_pump,
        )
        self._reset_auto_day_if_needed(now)
        start, end = self._allowed_window_today(now)
        await self._async_refresh_forecast_daily_max()
        if self._shutdown:
            return

        target_hours = self._auto_schedule_target_hours()
        done_hours = self._auto_schedule_seconds_today / 3600
        pump_is_on = self._controllable_pump_state()

        if (
            self._auto_schedule_enabled
            and self._auto_schedule_last_tick
            and pump_is_on is True
            and start <= now <= end
        ):
            delta = max(
                0,
                min(120, (now - self._auto_schedule_last_tick).total_seconds()),
            )
            self._auto_schedule_seconds_today += delta
            done_hours = self._auto_schedule_seconds_today / 3600
        self._auto_schedule_last_tick = now

        should_run = bool(
            self._auto_schedule_enabled
            and start <= now < end
            and done_hours < target_hours
        )
        if self._shutdown:
            return
        if should_run and pump_is_on is False:
            self._auto_schedule_owns_pump = True
            try:
                await self.hass.services.async_call(
                    "homeassistant", "turn_on", {"entity_id": pump}, blocking=True
                )
            except Exception:
                self._auto_schedule_owns_pump = False
                raise
        elif (not should_run) and self._auto_schedule_owns_pump:
            await self._async_scheduler_turn_pump_off_if_owned()

        after = (
            self._auto_schedule_day,
            round(self._auto_schedule_seconds_today, 3),
            self._auto_schedule_owns_pump,
        )
        if before != after:
            await self._async_persist_state()
        data = self._calculate()
        self.async_set_updated_data(data)
        try:
            await self._handle_notifications(data)
        except Exception:
            _LOGGER.exception("Pool Pilot: scheduler notification handling failed")

    @property
    def maintenance_mode(self) -> bool:
        return self._maintenance_mode

    async def async_set_maintenance_mode(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._maintenance_mode:
            return
        self._maintenance_mode = enabled
        if enabled:
            # Cancel only Pool Pilot-owned actions. Manual HA control remains available.
            self._auto_schedule_enabled = False
            await self._async_scheduler_turn_pump_off_if_owned()
            await self.async_stop_auto_filter(turn_off=True)
            self._append_journal_entry("maintenance", "Mode Maintenance activé", "Les automatismes Pool Pilot sont suspendus. Les mesures continuent d’être enregistrées.", entry_type="maintenance")
        else:
            self._append_journal_entry("maintenance", "Mode Maintenance désactivé", "Les automatismes Pool Pilot peuvent de nouveau être activés.", entry_type="maintenance")
        await self.async_save_products()
        await self.async_request_refresh()

    async def async_start_recommended_filtration(self) -> None:
        if self._maintenance_mode:
            raise ValueError("Pool Pilot est en mode Maintenance")
        """Enable the smart recommended filtration schedule and apply it immediately.

        This is the action behind "Lancer filtration recommandée":
        it must not only turn on the pump manually, it must enable Pool Pilot's
        automatic/intelligent scheduler so the state becomes active and the
        daily centered filtration logic owns the pump.
        """
        self._auto_schedule_enabled = True
        await self.async_save_products()
        await self._async_auto_schedule_tick(dt_util.now())
        await self.async_request_refresh()

    async def async_stop_recommended_filtration(self, turn_off: bool = True) -> None:
        """Disable the smart recommended filtration schedule and optionally stop the pump."""
        self._auto_schedule_enabled = False
        await self._async_scheduler_turn_pump_off_if_owned()
        await self.async_save_products()
        if turn_off:
            await self.async_stop_auto_filter(turn_off=True)
        await self.async_request_refresh()

    async def _async_finish_auto_filter(self, _now: datetime | None = None) -> None:
        """Finish a persisted timed filtration run, retrying if pump state is unknown."""
        if self._shutdown:
            return
        if self._auto_filter_unsub:
            self._auto_filter_unsub()
            self._auto_filter_unsub = None

        pump = self._pump_control_entity()
        owned = self._auto_filter_owns_pump
        if owned:
            if not pump:
                await self._async_persist_state()
                return
            pump_state = self._controllable_pump_state()
            if pump_state is None:
                # Keep end time and ownership; retry when the entity comes back.
                self._auto_filter_unsub = async_call_later(
                    self.hass, 60, self._async_finish_auto_filter
                )
                await self._async_persist_state()
                return
            if pump_state is True:
                await self.hass.services.async_call(
                    "homeassistant", "turn_off", {"entity_id": pump}, blocking=True
                )

        self._auto_filter_start = None
        self._auto_filter_end = None
        self._auto_filter_owns_pump = False
        await self._async_persist_state()
        await self.async_request_refresh()

    async def _async_restore_auto_filter_timer(self) -> None:
        """Re-arm a timed filtration run after restart or config-entry reload."""
        if self._shutdown or not self._auto_filter_end:
            return
        if self._auto_filter_unsub:
            self._auto_filter_unsub()
            self._auto_filter_unsub = None
        remaining = (self._auto_filter_end - dt_util.now()).total_seconds()
        if remaining <= 0:
            await self._async_finish_auto_filter()
            return
        self._auto_filter_unsub = async_call_later(
            self.hass, remaining, self._async_finish_auto_filter
        )

    async def async_start_auto_filter(self, duration_hours: float | None = None) -> None:
        """Start a persisted timed filtration run."""
        if self._maintenance_mode:
            raise ValueError("Pool Pilot est en mode Maintenance")
        pump = self._pump_control_entity()
        if not pump:
            raise ValueError("Aucune commande de pompe pilotable n’est configurée")
        data = self.data or self._calculate()
        hours = float(duration_hours or data.recommended_filter_hours or 0)
        min_h = float(self.option(CONF_MIN_FILTER_HOURS, DEFAULT_MIN_FILTER_HOURS))
        max_h = float(self.option(CONF_MAX_FILTER_HOURS, DEFAULT_MAX_FILTER_HOURS))
        hours = max(0.1, min(max_h, max(hours, min_h)))

        if self._auto_filter_unsub:
            self._auto_filter_unsub()
            self._auto_filter_unsub = None

        now = dt_util.now()
        pump_is_on = self._controllable_pump_state()
        if pump_is_on is None:
            raise ValueError("État de la pompe indisponible, impossible de démarrer la filtration")
        already_owned = self._auto_filter_owns_pump
        self._auto_filter_start = now
        self._auto_filter_end = now + timedelta(hours=hours)
        self._auto_filter_owns_pump = already_owned or pump_is_on is not True
        await self._async_persist_state()

        if pump_is_on is not True:
            try:
                await self.hass.services.async_call(
                    "homeassistant", "turn_on", {"entity_id": pump}, blocking=True
                )
            except Exception:
                self._auto_filter_start = None
                self._auto_filter_end = None
                self._auto_filter_owns_pump = False
                await self._async_persist_state()
                raise

        if self._shutdown:
            return
        remaining = max(
            0.0, (self._auto_filter_end - dt_util.now()).total_seconds()
        )
        self._auto_filter_unsub = async_call_later(
            self.hass, remaining, self._async_finish_auto_filter
        )
        await self._async_persist_state()
        await self.async_request_refresh()

    async def async_stop_auto_filter(self, turn_off: bool = True) -> None:
        """Cancel timed filtration and only stop a pump Pool Pilot owns.

        If the pump state is unavailable, keep ownership/end-time and retry
        instead of forgetting a pump that may still be running.
        """
        if self._auto_filter_unsub:
            self._auto_filter_unsub()
            self._auto_filter_unsub = None

        pump = self._pump_control_entity()
        owned = self._auto_filter_owns_pump
        if turn_off and owned:
            if not pump:
                await self._async_persist_state()
                return
            pump_state = self._controllable_pump_state()
            if pump_state is None:
                if self._auto_filter_end is None or self._auto_filter_end > dt_util.now():
                    self._auto_filter_end = dt_util.now()
                self._auto_filter_unsub = async_call_later(
                    self.hass, 60, self._async_finish_auto_filter
                )
                await self._async_persist_state()
                return
            if pump_state is True:
                await self.hass.services.async_call(
                    "homeassistant", "turn_off", {"entity_id": pump}, blocking=True
                )

        self._auto_filter_start = None
        self._auto_filter_end = None
        self._auto_filter_owns_pump = False
        await self._async_persist_state()
        await self.async_request_refresh()

    def _auto_filter_remaining_hours(self) -> float | None:
        if not self._auto_filter_end:
            return None
        remaining = (self._auto_filter_end - dt_util.now()).total_seconds() / 3600
        return round(max(0.0, remaining), 2)

    @callback
    def _async_state_changed(self, event: Event[EventStateChangedData]) -> None:
        if self._shutdown:
            return
        self.async_set_updated_data(self._calculate())

    async def _async_refresh_forecast_daily_max(self) -> None:
        """Cache today's maximum forecast temperature from the weather integration.

        This avoids using the live/current Meteo-France temperature for the
        filtration target. The smart filtration must be based on the daily max
        forecast so the recommended duration stays stable during the day.
        """
        if self._shutdown:
            return
        entity_id = self.config_entry.data.get(CONF_WEATHER_ENTITY)
        today = dt_util.now().date().isoformat()
        if self._forecast_daily_max_date == today and self._forecast_daily_max_c is not None:
            return

        self._forecast_daily_max_c = None
        self._forecast_daily_max_date = today
        self._forecast_daily_source = None

        if not entity_id:
            return

        weather_state = self.hass.states.get(entity_id)
        if weather_state is None or weather_state.state in BAD_STATES:
            _LOGGER.debug("Pool Pilot: weather entity %s unavailable, skipping forecast refresh", entity_id)
            return

        async def call_forecast(kind: str) -> list[dict[str, Any]]:
            try:
                response = await self.hass.services.async_call(
                    "weather",
                    "get_forecasts",
                    {"type": kind, "entity_id": entity_id},
                    blocking=True,
                    return_response=True,
                )
            except TypeError:
                response = None
            except Exception:
                _LOGGER.debug("Unable to fetch %s weather forecast for %s", kind, entity_id, exc_info=True)
                response = None
            if isinstance(response, dict):
                payload = response.get(entity_id) or next(iter(response.values()), None)
                if isinstance(payload, dict) and isinstance(payload.get("forecast"), list):
                    return payload["forecast"]
            return []

        forecasts = await call_forecast("daily")
        if not forecasts:
            forecasts = await call_forecast("hourly")

        temps: list[float] = []
        for item in forecasts:
            if not isinstance(item, dict):
                continue
            raw_dt = item.get("datetime") or item.get("time") or item.get("native_datetime")
            item_date = None
            if raw_dt:
                try:
                    item_date = dt_util.parse_datetime(str(raw_dt))
                    if item_date:
                        item_date = dt_util.as_local(item_date).date().isoformat()
                except Exception:
                    item_date = None
            if item_date and item_date != today:
                continue
            for key in ("temperature", "native_temperature"):
                val = item.get(key)
                try:
                    if val is not None:
                        temps.append(float(val))
                except (TypeError, ValueError):
                    pass

        if temps:
            self._forecast_daily_max_c = max(temps)
            self._forecast_daily_source = "weather.get_forecasts"
            return

        # Legacy fallback: old weather entities sometimes expose forecast in attributes.
        st = self.hass.states.get(entity_id)
        forecasts_attr = st.attributes.get("forecast") if st else None
        if isinstance(forecasts_attr, list):
            for item in forecasts_attr:
                if not isinstance(item, dict):
                    continue
                raw_dt = item.get("datetime") or item.get("time")
                item_date = None
                if raw_dt:
                    try:
                        parsed = dt_util.parse_datetime(str(raw_dt))
                        if parsed:
                            item_date = dt_util.as_local(parsed).date().isoformat()
                    except Exception:
                        item_date = None
                if item_date and item_date != today:
                    continue
                for key in ("temperature", "native_temperature"):
                    val = item.get(key)
                    try:
                        if val is not None:
                            temps.append(float(val))
                    except (TypeError, ValueError):
                        pass
        if temps:
            self._forecast_daily_max_c = max(temps)
            self._forecast_daily_source = "weather.attributes.forecast"

    async def _sync_automatic_journal(self, data: PoolPilotData) -> None:
        if self._shutdown:
            return
        active_keys: set[str] = set()
        for alert in data.pool_alerts:
            key = str(alert.get("id") or alert.get("title") or alert.get("message") or "alert")
            active_keys.add(key)
            if key not in self._journal_alert_keys:
                self._append_journal_entry("alert", str(alert.get("title") or "Alerte Pool Pilot"), str(alert.get("message") or alert.get("description") or ""), alert_key=key, entry_type="alert")
        self._journal_alert_keys = active_keys
        today = dt_util.now().date().isoformat()
        if self._last_journal_summary_day != today and dt_util.now().hour >= 23:
            done = round(self._auto_schedule_seconds_today / 3600, 2)
            self._append_journal_entry("filtration", "Récapitulatif quotidien", f"Filtration réalisée : {done:g} h. État de l’eau : {data.chemistry_status}. Alertes actives : {len(data.pool_alerts)}.", entry_type="summary", summary_day=today)
            self._last_journal_summary_day = today
        await self.async_save_products()

    async def _async_update_data(self) -> PoolPilotData:
        if self._shutdown:
            return self.data or PoolPilotData(last_updated=dt_util.now())
        try:
            await self._async_refresh_forecast_daily_max()
        except Exception:
            _LOGGER.exception("Pool Pilot: weather forecast refresh failed")
        data = self._calculate()
        try:
            await self._sync_automatic_journal(data)
        except Exception:
            _LOGGER.exception("Pool Pilot: automatic journal update failed")
        try:
            await self._handle_notifications(data)
        except Exception:
            _LOGGER.exception("Pool Pilot: notification handling failed")
        return data

    def _state(self, entity_id: str | None) -> Any:
        if not entity_id: return None
        st = self.hass.states.get(entity_id)
        return st.state if st else None

    def _float(self, entity_id: str | None) -> float | None:
        val = self._state(entity_id)
        if val in BAD_STATES: return None
        try: return float(str(val).replace(",", "."))
        except (TypeError, ValueError): return None

    def _temp_c(self, entity_id: str | None) -> float | None:
        val = self._float(entity_id)
        if val is None: return None
        st = self.hass.states.get(entity_id) if entity_id else None
        unit = st.attributes.get("unit_of_measurement") if st else None
        if unit == UnitOfTemperature.FAHRENHEIT or unit == "°F":
            return (val - 32) * 5 / 9
        return val

    def _is_on(self, entity_id: str | None) -> bool | None:
        val = self._state(entity_id)
        if val in BAD_STATES: return None
        return str(val).lower() in {"on", "heat", "heating", "cool", "auto", "open"}

    def _cover_closed(self, entity_id: str | None) -> bool | None:
        val = self._state(entity_id)
        if val in BAD_STATES: return None
        return str(val).lower() in {"on", "closed", "ferme", "fermée", "true"}

    def _weather_forecast_temp(self) -> float | None:
        """Return the daily maximum forecast temperature, never the live temp."""
        today = dt_util.now().date().isoformat()
        if self._forecast_daily_max_date == today and self._forecast_daily_max_c is not None:
            return self._forecast_daily_max_c
        # Optional explicit forecast sensor fallback, if configured by the user.
        return self._temp_c(self.config_entry.data.get(CONF_FORECAST_TEMP_ENTITY))

    def _filter_hours(self, water_temp: float | None, forecast: float | None, covered: bool | None) -> tuple[float | None, float]:
        if water_temp is None: return None, 1.0
        coef = float(self.option(CONF_FILTER_COEF, DEFAULT_FILTER_COEF))
        min_h = float(self.option(CONF_MIN_FILTER_HOURS, DEFAULT_MIN_FILTER_HOURS))
        max_h = float(self.option(CONF_MAX_FILTER_HOURS, DEFAULT_MAX_FILTER_HOURS))
        base = water_temp / coef
        factor = 1.0
        temp_ref = max(water_temp, forecast or water_temp)
        if temp_ref >= 32: factor += 0.35
        elif temp_ref >= 28: factor += 0.20
        elif temp_ref >= 24: factor += 0.10
        if covered is True: factor -= 0.10
        hours = max(min_h, min(max_h, base * factor))
        return round(hours, 1), round(factor, 2)

    def _algae_risk(self, water_temp: float | None, ph: float | None, orp: float | None, fc: float | None, weather_factor: float) -> tuple[float, str, list[str]]:
        score = 0.0
        reasons: list[str] = []

        if water_temp is not None:
            if water_temp >= 30:
                score += 25; reasons.append("eau très chaude")
            elif water_temp >= 28:
                score += 18; reasons.append("eau chaude")
            elif water_temp >= 26:
                score += 10; reasons.append("eau tiède")

        disinfection_mode = self._disinfection_mode()
        if disinfection_mode == MEASUREMENT_MODE_ORP:
            target_orp = float(self.option(CONF_TARGET_ORP, DEFAULT_TARGET_ORP))
            if orp is not None:
                if orp < target_orp - 100:
                    score += 35; reasons.append("RedOx très faible")
                elif orp < target_orp - 50:
                    score += 22; reasons.append("RedOx faible")
            else:
                score += 8; reasons.append("désinfection non mesurée")
        else:
            target_fc = float(self.option(CONF_TARGET_FC, DEFAULT_TARGET_FC))
            if fc is not None:
                if fc < max(0.5, target_fc * 0.4):
                    score += 35; reasons.append("chlore libre très faible")
                elif fc < max(0.8, target_fc * 0.7):
                    score += 25; reasons.append("chlore libre faible")
            elif orp is None:
                score += 8; reasons.append("désinfection non mesurée")

        if ph is not None:
            if ph < 6.8 or ph > 8.0:
                score += 15; reasons.append("pH hors plage")
            elif ph < 7.0 or ph > 7.7:
                score += 8; reasons.append("pH à surveiller")

        if weather_factor >= 1.35:
            score += 12; reasons.append("météo très favorable")
        elif weather_factor >= 1.2:
            score += 8; reasons.append("météo favorable")

        # Penalize only when the water is warm enough. Cold water should not trigger
        # a green algae warning by itself.
        if water_temp is not None and water_temp < 24:
            score = min(score, 35)

        score = round(max(0.0, min(100.0, score)), 1)
        if score >= 80:
            level = "very_high"
        elif score >= 60:
            level = "high"
        elif score >= 35:
            level = "watch"
        else:
            level = "low"
        return score, level, reasons

    def _build_vigilance(self, temp: float | None, ph: float | None, orp: float | None, fc: float | None, algae_score: float, algae_level: str, weather_factor: float, chemistry_status: str) -> dict[str, Any]:
        """Explain why Pool Pilot may be in vigilance even without a hard alert."""
        points: list[dict[str, Any]] = []
        score = 0.0

        def add(kind: str, title: str, message: str, value: Any = None, contribution: float = 0.0, icon: str = "mdi:alert-circle-outline") -> None:
            nonlocal score
            contribution = max(0.0, float(contribution))
            score += contribution
            points.append({
                "id": kind,
                "title": title,
                "message": message,
                "value": value,
                "contribution": round(contribution, 1),
                "icon": icon,
            })

        if temp is not None:
            if temp >= 30:
                add("hot_water", "Eau très chaude", "La température augmente la consommation de désinfectant et le risque d’algues.", f"{round(temp,1)} °C", 28, "mdi:thermometer-alert")
            elif temp >= 28:
                add("warm_water", "Eau chaude", "L’eau est chaude : le risque biologique augmente si la désinfection baisse.", f"{round(temp,1)} °C", 18, "mdi:thermometer")
            elif temp >= 26:
                add("mild_warm_water", "Température à surveiller", "L’eau est dans une zone favorable à une consommation plus rapide du désinfectant.", f"{round(temp,1)} °C", 8, "mdi:thermometer")

        if ph is not None:
            target = float(self.option(CONF_TARGET_PH, DEFAULT_TARGET_PH))
            if ph >= 7.7 or ph <= 7.0:
                add("ph_near_limit", "pH proche d’une limite", "Le pH reste exploitable mais s’éloigne de la cible.", round(ph,2), 16, "mdi:ph")
            elif abs(ph - target) >= 0.25:
                add("ph_drift", "pH en dérive", "Le pH s’éloigne progressivement de la valeur cible.", round(ph,2), 8, "mdi:ph")

        disinfection_mode = self._disinfection_mode()
        if disinfection_mode == MEASUREMENT_MODE_ORP:
            target_orp = float(self.option(CONF_TARGET_ORP, DEFAULT_TARGET_ORP))
            if orp is not None:
                if orp < target_orp - 50:
                    add("orp_watch", "RedOx à surveiller", "Le RedOx est nettement inférieur à la cible configurée.", f"{round(orp)} mV", 18, "mdi:chart-bell-curve")
                elif orp < target_orp:
                    add("orp_margin", "RedOx sous la cible", "Le RedOx est légèrement inférieur à la cible configurée.", f"{round(orp)} mV", 8, "mdi:chart-bell-curve")
        elif fc is not None:
            target_fc = float(self.option(CONF_TARGET_FC, DEFAULT_TARGET_FC))
            if fc < max(0.8, target_fc * 0.75):
                add("chlorine_near_low", "Chlore proche de la limite basse", "Le chlore est encore utilisable mais la marge de sécurité diminue.", f"{round(fc,2)} ppm", 18, "mdi:water-plus")
            elif fc < target_fc:
                add("chlorine_below_target", "Chlore sous la cible", "Le chlore est légèrement inférieur à la cible configurée.", f"{round(fc,2)} ppm", 8, "mdi:water-plus")

        if algae_score >= 45:
            add("algae_risk_watch", "Risque d’algues en hausse", "Le score algues reste sous le seuil d’alerte mais progresse.", f"{round(algae_score,1)} %", 20, "mdi:leaf")
        elif algae_score >= 30:
            add("algae_risk_low_watch", "Risque biologique à surveiller", "Les conditions commencent à devenir favorables au développement d’algues.", f"{round(algae_score,1)} %", 10, "mdi:leaf")

        if weather_factor >= 1.25:
            add("weather_factor", "Météo défavorable", "La météo augmente le besoin de filtration ou de surveillance.", round(weather_factor,2), 12, "mdi:weather-partly-cloudy")

        if chemistry_status == "unknown":
            add("missing_data", "Données incomplètes", "Certaines mesures sont absentes, Pool Pilot reste prudent.", None, 10, "mdi:help-circle-outline")

        score = round(max(0.0, min(100.0, score)), 1)
        if score >= 60:
            level = "high"
            title = "Vigilance renforcée"
        elif score >= 30:
            level = "watch"
            title = "Vigilance en cours"
        else:
            level = "ok"
            title = "Tout va bien"

        summary = "Aucun seuil critique n’est dépassé." if level != "ok" else "Aucun point de vigilance significatif détecté."
        if points and level != "ok":
            summary = "Pool Pilot surveille plusieurs indicateurs proches de leur zone de vigilance."

        return {
            "active": level != "ok",
            "score": score,
            "level": level,
            "title": title,
            "summary": summary,
            "points": points,
            "why_not_alert": "Les seuils d’alerte ne sont pas franchis. Aucune correction urgente n’est nécessaire." if level != "ok" else "",
            "advice": [
                "Maintenir la filtration automatique.",
                "Contrôler l’évolution demain ou après la prochaine mesure.",
                "Vérifier le pH et la désinfection si la température continue de monter.",
            ] if level != "ok" else [],
        }

    def _health_score(self, chemistry_status: str, algae_score: float, pool_alerts: list[dict[str, Any]]) -> float:
        score = 100.0
        if chemistry_status == "warning":
            score -= 25
        elif chemistry_status == "unknown":
            score -= 10
        score -= min(35, algae_score * 0.35)
        score -= min(20, len([a for a in pool_alerts if a.get("level") == "warning"]) * 8)
        return round(max(0.0, min(100.0, score)), 1)


    def _scenario_steps(self, alert_id: str, product_name: str | None = None, product_qty: float | None = None, product_unit: str | None = None) -> list[str]:
        if alert_id == "green_algae_risk":
            pool_type = self._pool_type()
            qty = f"{round(product_qty, 2)} {product_unit} de " if product_qty is not None and product_unit else ""
            if pool_type == POOL_TYPE_SALT:
                first = "Renforcez temporairement la production de l’électrolyseur et utilisez le mode Boost s’il est disponible."
            elif pool_type == POOL_TYPE_BROMINE:
                first = f"Renforcez le traitement au brome{(' avec ' + qty + product_name) if product_name else ''}."
            elif pool_type == POOL_TYPE_ACTIVE_OXYGEN:
                first = f"Renforcez le traitement à l’oxygène actif{(' avec ' + qty + product_name) if product_name else ''}."
            else:
                product = product_name or "chlore choc"
                first = f"Réalisez un traitement au chlore choc avec {qty}{product}."
            return [
                first,
                "Contrôlez le pH avant le traitement et ajustez-le si nécessaire.",
                "Brossez les parois et le fond du bassin.",
                "Laissez la filtration fonctionner en continu pendant 24 à 48 h.",
            ]
        if alert_id == "water_cold":
            return [
                "Activez la pompe à chaleur si vous souhaitez remonter la température.",
                "Vérifiez la consigne de chauffage.",
                "Laissez la filtration fonctionner normalement.",
            ]
        if alert_id == "water_hot":
            return [
                "Activez le mode refroidissement de la pompe à chaleur si disponible.",
                "Augmentez la filtration pendant les heures les plus chaudes.",
                "Contrôlez le pH et la désinfection quotidiennement.",
            ]
        if alert_id == "storm":
            return [
                "Sortez immédiatement les baigneurs de l'eau.",
                "Retirez les bouées et les objets pouvant s'envoler. Le capteur peut rester dans la piscine.",
                "Vérifiez le niveau d'eau et abaissez la ligne d'eau d'environ 3 cm si nécessaire.",
                "En cas de forte activité électrique, coupez l'alimentation de la pompe et des équipements électriques.",
                "Après l'orage, contrôlez le pH et la désinfection puis relancez la filtration si elle a été arrêtée.",
            ]
        if alert_id == "flipr_battery_low":
            return [
                "Remplacez ou rechargez la batterie du capteur.",
                "Vérifiez que le capteur remonte de nouveau ses mesures.",
            ]
        if alert_id == "stock_low":
            return [
                "Réapprovisionnez le produit indiqué dans le Pool House.",
                "Mettez à jour le stock après achat.",
            ]
        return ["Suivez les recommandations Pool Pilot."]

    def _shock_treatment_recommendation(self) -> tuple[str | None, float | None, str | None]:
        """Return a compatible product/dose for a high algae risk.

        Salt pools do not receive an automatic chlorine-product recommendation:
        their primary response is electrolyzer production / Boost.
        """
        pool_type = self._pool_type()
        if pool_type == POOL_TYPE_SALT:
            return None, None, None
        if pool_type == POOL_TYPE_BROMINE:
            product = self._best_product("bromine")
        elif pool_type == POOL_TYPE_ACTIVE_OXYGEN:
            product = self._best_product("active_oxygen")
        else:
            product = self._best_product("chlorine_shock") or self._best_product("chlorine_liquid")
            if product is None:
                for candidate in self.products.values():
                    name = (candidate.name or "").lower()
                    cat = normalize_product_category(candidate.category or "").lower()
                    if "choc" in name or "shock" in name or cat == "chlorine_shock":
                        product = candidate
                        break
        if product is None:
            return None, None, None
        qty = self._dose_for_product(product, 1.0)
        return product.name, round(qty, 2) if qty else None, product.dosage_unit

    def _build_pool_alerts(self, water_temp: float | None, ph: float | None, orp: float | None, fc: float | None, weather_factor: float) -> list[dict[str, Any]]:
        alerts: list[dict[str, Any]] = []
        min_temp = float(self.option(CONF_WATER_TEMP_ALERT_MIN, DEFAULT_WATER_TEMP_ALERT_MIN))
        max_temp = float(self.option(CONF_WATER_TEMP_ALERT_MAX, DEFAULT_WATER_TEMP_ALERT_MAX))

        if water_temp is not None and water_temp < min_temp:
            alerts.append({
                "id": "water_cold",
                "type": "temperature",
                "level": "info",
                "title": "Eau trop froide",
                "message": f"Température de l'eau inférieure au seuil mini ({min_temp} °C).",
                "icon": "mdi:snowflake",
                "badge": "snowflake",
                "color": "white",
                "steps": self._scenario_steps("water_cold"),
                "action_type": "heatpump",
            })

        if water_temp is not None and water_temp > max_temp:
            alerts.append({
                "id": "water_hot",
                "type": "temperature",
                "level": "warning",
                "title": "Eau trop chaude",
                "message": f"Température de l'eau supérieure au seuil maxi ({max_temp} °C).",
                "icon": "mdi:thermometer",
                "badge": "thermometer",
                "color": "white",
                "steps": self._scenario_steps("water_hot"),
                "action_type": "heatpump_cooling",
            })

        algae_score, algae_level, algae_reasons = self._algae_risk(water_temp, ph, orp, fc, weather_factor)
        threshold = float(self.option(CONF_ALGAE_RISK_SENSITIVITY, DEFAULT_ALGAE_RISK_SENSITIVITY))
        if algae_score >= threshold:
            shock_product, shock_quantity, shock_unit = self._shock_treatment_recommendation()
            alerts.append({
                "id": "green_algae_risk",
                "type": "water_quality",
                "level": "warning" if algae_score < 80 else "critical",
                "title": "Risque d'algues vertes",
                "message": "Surveillez l'eau : " + (", ".join(algae_reasons) if algae_reasons else "conditions favorables") + ".",
                "icon": "mdi:leaf",
                "badge": "leaf",
                "color": "white",
                "score": algae_score,
                "risk_level": algae_level,
                "reasons": algae_reasons,
                "product_name": shock_product,
                "quantity": shock_quantity,
                "unit": shock_unit,
                "steps": self._scenario_steps("green_algae_risk", shock_product, shock_quantity, shock_unit),
                "action_type": "electrolyzer_boost" if self._pool_type() == POOL_TYPE_SALT else "treatment_boost",
            })

        return alerts



    def _record_live_measurement(self, ph: float | None, orp: float | None, temp: float | None, fc: float | None) -> None:
        """Store the latest live sensor/Flipr measurement in raw_measurements.

        A row is added only when values change enough or after a short interval,
        so history follows real sensor updates without filling with duplicates.
        """
        now = dt_util.now()
        row = {
            "datetime": now.strftime("%d/%m %H:%M"),
            "updated_at": now.isoformat(),
            "source": "BLE",
            "ph": round(ph, 2) if ph is not None else None,
            "orp": round(orp, 1) if orp is not None else None,
            "temp": round(temp, 2) if temp is not None else None,
            "free_chlorine": round(fc, 2) if fc is not None else None,
        }
        if row["ph"] is None and row["orp"] is None and row["temp"] is None and row["free_chlorine"] is None:
            return

        last = self.raw_measurements[0] if self.raw_measurements else None
        should_add = True
        if last and last.get("source") in ("live", "BLE"):
            try:
                last_time = dt_util.parse_datetime(str(last.get("updated_at") or "")) if last.get("updated_at") else None
            except Exception:
                last_time = None
            age = (now - dt_util.as_local(last_time)).total_seconds() if last_time else 999999
            same = (
                last.get("ph") == row["ph"]
                and last.get("orp") == row["orp"]
                and last.get("temp") == row["temp"]
                and last.get("free_chlorine") == row["free_chlorine"]
            )
            # Avoid duplicates: a live/BLE row is added only when values actually change.
            should_add = not same

        if should_add:
            self.raw_measurements.insert(0, row)
            self.raw_measurements = self.raw_measurements[:50]

    def _chemistry_status(self, ph: float | None, orp: float | None, fc: float | None) -> tuple[str, list[str]]:
        alerts: list[str] = []
        if ph is None and orp is None and fc is None: return "unknown", alerts
        status = "ok"
        target_ph = float(self.option(CONF_TARGET_PH, DEFAULT_TARGET_PH))
        if ph is not None:
            if ph > target_ph + 0.25:
                alerts.append("pH haut: correction pH- recommandée"); status = "warning"
            elif ph < target_ph - 0.25:
                alerts.append("pH bas: correction pH+ recommandée"); status = "warning"
        disinfection_mode = self._disinfection_mode()
        if disinfection_mode == MEASUREMENT_MODE_ORP:
            if orp is not None:
                target_orp = float(self.option(CONF_TARGET_ORP, DEFAULT_TARGET_ORP))
                if orp < target_orp - 50:
                    alerts.append(f"RedOx bas: {orp:.0f} mV, cible {target_orp:.0f} mV"); status = "warning"
                elif orp > target_orp + 150:
                    alerts.append(f"RedOx élevé: {orp:.0f} mV, cible {target_orp:.0f} mV"); status = "warning"
        elif fc is not None:
            target_fc = float(self.option(CONF_TARGET_FC, DEFAULT_TARGET_FC))
            if fc < target_fc * 0.75:
                alerts.append("Chlore libre bas: ajout de désinfectant recommandé"); status = "warning"
        return status, alerts

    def _fmt_quantity(self, qty: float, unit: str) -> str:
        if unit == "g" and qty >= 1000:
            return f"{round(qty/1000, 2)} kg"
        if unit == "ml" and qty >= 1000:
            return f"{round(qty/1000, 2)} L"
        if float(qty).is_integer():
            return f"{int(qty)} {unit}"
        return f"{round(qty, 2)} {unit}"

    def _best_product(self, category: str) -> ChemicalProduct | None:
        for p in self.products.values():
            if p.category == category:
                return p
        return None

    def _first_recommendation_for_category(self, category: str) -> ProductRecommendation | None:
        category = normalize_product_category(category)
        data = self.data or self._calculate()
        for rec in data.recommendations:
            if normalize_product_category(rec.category) == category:
                return rec
        return None

    def _dose_for_product(self, product: ChemicalProduct, delta_steps: float = 1.0) -> float:
        volume = float(self.config_entry.data.get(CONF_VOLUME_M3) or 0)
        if volume <= 0 or product.volume_basis_m3 <= 0:
            return 0.0
        return product.dosage_quantity * (volume / product.volume_basis_m3) * delta_steps

    def _pool_type(self) -> str:
        raw = str(self.config_entry.data.get(CONF_POOL_TYPE, POOL_TYPE_CHLORINE) or POOL_TYPE_CHLORINE).lower()
        return raw if raw in POOL_TYPES else POOL_TYPE_CHLORINE

    def _preferred_disinfection_product(self) -> ChemicalProduct | None:
        """Return a product compatible with the configured primary treatment."""
        pool_type = self._pool_type()
        if pool_type == POOL_TYPE_BROMINE:
            return self._best_product("bromine")
        if pool_type == POOL_TYPE_ACTIVE_OXYGEN:
            return self._best_product("active_oxygen")
        if pool_type == POOL_TYPE_SALT:
            return None
        return self._best_product("chlorine_slow") or self._best_product("chlorine_liquid")

    def _build_treatment_recommendations(self, fc: float | None, orp: float | None) -> list[TreatmentRecommendation]:
        """Build non-product actions, mainly for salt/electrolyzer pools."""
        pool_type = self._pool_type()
        recs: list[TreatmentRecommendation] = []
        mode = self._disinfection_mode()
        target_orp = float(self.option(CONF_TARGET_ORP, DEFAULT_TARGET_ORP))
        target_fc = float(self.option(CONF_TARGET_FC, DEFAULT_TARGET_FC))
        low = (orp is not None and orp < target_orp - 50) if mode == MEASUREMENT_MODE_ORP else (fc is not None and fc < target_fc * 0.75)
        high = (orp is not None and orp > target_orp + 150) if mode == MEASUREMENT_MODE_ORP else (fc is not None and fc > target_fc * 1.5)
        if pool_type == POOL_TYPE_SALT:
            boost_entity = self.config_entry.data.get(CONF_ELECTROLYZER_BOOST_ENTITY)
            output_entity = self.config_entry.data.get(CONF_ELECTROLYZER_OUTPUT_ENTITY)
            if low:
                if boost_entity:
                    recs.append(TreatmentRecommendation(
                        action="electrolyzer_boost", title="Désinfection à renforcer",
                        message="Activez temporairement le mode Boost de l’électrolyseur.",
                        treatment=pool_type, entity_id=boost_entity, service="turn_on", icon="mdi:lightning-bolt"))
                elif output_entity:
                    recs.append(TreatmentRecommendation(
                        action="electrolyzer_increase", title="Désinfection à renforcer",
                        message="Augmentez temporairement la production de l’électrolyseur.",
                        treatment=pool_type, entity_id=output_entity, icon="mdi:chart-line"))
                else:
                    recs.append(TreatmentRecommendation(
                        action="electrolyzer_increase", title="Désinfection à renforcer",
                        message="Augmentez temporairement la production de l’électrolyseur ou activez son mode Boost.",
                        treatment=pool_type, icon="mdi:lightning-bolt"))
            elif high:
                recs.append(TreatmentRecommendation(
                    action="electrolyzer_reduce", title="Désinfection élevée",
                    message="Réduisez temporairement la production de l’électrolyseur et contrôlez de nouveau la mesure.",
                    treatment=pool_type, entity_id=output_entity, icon="mdi:chart-line-variant"))
        return recs

    def _build_recommendations(self, ph: float | None, fc: float | None, orp: float | None, algae_score: float | None = None) -> list[ProductRecommendation]:
        recs: list[ProductRecommendation] = []
        target_ph = float(self.option(CONF_TARGET_PH, DEFAULT_TARGET_PH))
        target_fc = float(self.option(CONF_TARGET_FC, DEFAULT_TARGET_FC))
        target_orp = float(self.option(CONF_TARGET_ORP, DEFAULT_TARGET_ORP))
        disinfection_mode = self._disinfection_mode()
        if ph is not None and ph > target_ph + 0.25:
            product = self._best_product("ph_minus")
            if product:
                steps = abs(ph - target_ph) / (product.effect_delta or 0.1)
                qty = self._dose_for_product(product, steps)
                recs.append(ProductRecommendation(product.id, product.name, product.category, qty, product.dosage_unit, f"pH actuel {ph:.2f}, cible {target_ph:.2f}.", stock_after=(product.stock_quantity - qty) if product.stock_quantity is not None and product.stock_unit == product.dosage_unit else None, stock_unit=product.stock_unit))
        if ph is not None and ph < target_ph - 0.25:
            product = self._best_product("ph_plus")
            if product:
                steps = abs(target_ph - ph) / (product.effect_delta or 0.1)
                qty = self._dose_for_product(product, steps)
                recs.append(ProductRecommendation(product.id, product.name, product.category, qty, product.dosage_unit, f"pH actuel {ph:.2f}, cible {target_ph:.2f}.", stock_after=(product.stock_quantity - qty) if product.stock_quantity is not None and product.stock_unit == product.dosage_unit else None, stock_unit=product.stock_unit))
        if disinfection_mode == MEASUREMENT_MODE_ORP:
            if orp is not None and orp < target_orp - 50:
                product = self._preferred_disinfection_product()
                if product:
                    qty = self._dose_for_product(product, 1.0)
                    recs.append(ProductRecommendation(product.id, product.name, product.category, qty, product.dosage_unit, f"RedOx {orp:.0f} mV, cible {target_orp:.0f} mV : désinfection à renforcer.", stock_after=(product.stock_quantity - qty) if product.stock_quantity is not None and product.stock_unit == product.dosage_unit else None, stock_unit=product.stock_unit))
        elif fc is not None and fc < target_fc * 0.75:
            product = self._preferred_disinfection_product()
            if product:
                delta = max(target_fc - fc, 0.1)
                steps = delta / (product.effect_delta or 1.0)
                qty = self._dose_for_product(product, steps)
                recs.append(ProductRecommendation(product.id, product.name, product.category, qty, product.dosage_unit, f"Chlore libre {fc:.2f} ppm, cible {target_fc:.2f} ppm.", stock_after=(product.stock_quantity - qty) if product.stock_quantity is not None and product.stock_unit == product.dosage_unit else None, stock_unit=product.stock_unit))
        # En cas de risque d'algues élevé, ne proposer qu'un produit compatible
        # avec le traitement principal. Une piscine au sel privilégie l'électrolyseur/Boost.
        try:
            current_algae_score = float(algae_score or 0)
        except Exception:
            current_algae_score = 0.0
        if current_algae_score >= float(self.option(CONF_ALGAE_RISK_SENSITIVITY, DEFAULT_ALGAE_RISK_SENSITIVITY)):
            pool_type = self._pool_type()
            shock = None
            aftercare = "Laissez la filtration fonctionner 24 à 48 h puis contrôlez de nouveau la désinfection."
            if pool_type == POOL_TYPE_CHLORINE:
                shock = self._best_product("chlorine_shock") or self._best_product("chlorine_liquid")
                aftercare = "Laissez la filtration fonctionner 24 à 48 h et contrôlez le chlore après traitement."
            elif pool_type == POOL_TYPE_BROMINE:
                shock = self._best_product("bromine")
            elif pool_type == POOL_TYPE_ACTIVE_OXYGEN:
                shock = self._best_product("active_oxygen")
            if shock and not any(r.product_id == shock.id for r in recs):
                qty = self._dose_for_product(shock, 1.0)
                recs.insert(0, ProductRecommendation(shock.id, shock.name, shock.category, qty, shock.dosage_unit, "Risque d’algues élevé : renforcez le traitement principal.", aftercare=aftercare, stock_after=(shock.stock_quantity - qty) if shock.stock_quantity is not None and shock.stock_unit == shock.dosage_unit else None, stock_unit=shock.stock_unit))
        return recs

    def _strip_or_entity_float(self, strip_key: str, entity_id: str | None, prefer_strip: bool = False) -> float | None:
        """Return a value from strip test or live entity.

        For automatically measured values, live entity wins by default.
        For manual-only values such as TAC/TH/CYA, strip wins.
        """
        strip_value = self.strip_test.get(strip_key)
        entity_value = self._float(entity_id)
        if prefer_strip:
            return strip_value if strip_value is not None else entity_value
        return entity_value if entity_value is not None else strip_value


    def _disinfection_mode(self) -> str:
        """Return the configured measurement strategy, constrained by treatment."""
        if self._pool_type() in (POOL_TYPE_BROMINE, POOL_TYPE_ACTIVE_OXYGEN):
            return MEASUREMENT_MODE_ORP
        raw = str(self.option(CONF_DISINFECTION_MODE, DEFAULT_DISINFECTION_MODE) or "").lower()
        if raw in DISINFECTION_MODES:
            return raw
        # Migration from the former measured/estimated option.
        return "chlorine" if self._chlorine_mode() == "measured" else "orp"

    def _chlorine_mode(self) -> str:
        raw = self.option(CONF_FREE_CHLORINE_MODE, DEFAULT_FREE_CHLORINE_MODE)
        if raw in (True, "true", "measured", "sensor", "capteur"):
            return "measured"
        if raw in ("estimated", "orp", "estimate", "estimé", "estime"):
            return "estimated"
        return "measured"

    def _estimated_free_chlorine(self, orp: float | None, ph: float | None, temp: float | None) -> float | None:
        """Estimate free chlorine from ORP + pH + temperature.

        This is an empirical Nernst-style estimator calibrated for pool ranges.
        It is intentionally conservative and intended as a fallback when no free
        chlorine sensor is available.
        """
        if orp is None or ph is None:
            return None
        try:
            temp_c = 25.0 if temp is None else float(temp)
            # ORP corrected around pH 7.4 and 25 °C. 650 mV ~= 1 ppm reference.
            corrected_orp = float(orp) + 55.0 * (7.4 - float(ph)) + 0.4 * (25.0 - temp_c)
            fc = 10 ** ((corrected_orp - 650.0) / 120.0)
            return round(max(0.0, min(20.0, fc)), 2)
        except Exception:
            return None

    def _active_chlorine(self, fc: float | None, ph: float | None, temp: float | None, cya: float | None) -> tuple[float | None, float | None, str]:
        """Estimate active chlorine HOCl from FC, pH, temperature and CYA.

        Uses the HOCl/OCl- acid dissociation relationship with a simplified CYA
        reduction factor.  Result is an operational indicator, not a laboratory
        measurement.
        """
        if fc is None or ph is None:
            return None, None, "unknown"
        try:
            temp_c = 25.0 if temp is None else float(temp)
            # HOCl pKa decreases slightly when temperature rises.
            pka = 7.54 - 0.028 * (temp_c - 25.0)
            free_fraction = 1.0 / (1.0 + 10 ** (float(ph) - pka))
            cya_ppm = max(0.0, float(cya or 0.0))
            # CYA binds most chlorine.  Conservative pool-operation approximation.
            cya_factor = 1.0 / (1.0 + 0.18 * cya_ppm)
            fraction = max(0.0, min(1.0, free_fraction * cya_factor))
            hocl = max(0.0, float(fc) * fraction)
            if hocl >= 0.05:
                power = "bon"
            elif hocl >= 0.02:
                power = "moyen"
            else:
                power = "faible"
            return round(hocl, 4), round(fraction * 100.0, 2), power
        except Exception:
            return None, None, "unknown"


    def _lsi_status_comment(self, status: str, lsi: float | None) -> tuple[str, str]:
        if lsi is None or status == "incomplet":
            return "incomplet", "Données insuffisantes : renseignez pH, température, TAC, TH et stabilisant pour obtenir un bilan complet."
        if status == "corrosive":
            return status, "Eau corrosive : augmentez progressivement le pouvoir tampon ou la dureté si nécessaire, puis contrôlez le pH."
        if status == "agressive":
            return status, "Eau légèrement agressive : surveillez TAC, TH et pH afin de revenir proche de l’équilibre."
        if status == "equilibree":
            return status, "Eau équilibrée : le bilan hydrique est proche de l’idéal."
        if status == "entartrante":
            return status, "Eau légèrement entartrante : surveillez le pH, le TAC et la dureté pour limiter les dépôts."
        return status, "Risque de tartre élevé : corrigez pH, TAC ou dureté avant apparition de dépôts."

    def _mineralization_tds(self, salt: float | None) -> tuple[float, float]:
        # Valeur par défaut piscine non salée. Si la salinité est disponible, elle est ajoutée.
        tds = 1000.0 + max(0.0, float(salt or 0.0))
        return round(tds, 0), round(tds, 0)

    def _lsi(self, ph: float | None, temp: float | None, alkalinity: float | None, calcium: float | None, salt: float | None) -> tuple[float | None, str, float | None, float | None, float | None, str]:
        """Calculate Taylor/Langelier water balance in the backend.

        Returns LSI, status, saturation pH (pHs), MINF/TDS and a human comment.
        The Lovelace card only displays these backend values.
        """
        tds, minf = self._mineralization_tds(salt)
        if ph is None or alkalinity is None or calcium is None or alkalinity <= 0 or calcium <= 0:
            _, comment = self._lsi_status_comment("incomplet", None)
            return None, "incomplet", None, minf, tds, comment
        try:
            temp_c = 25.0 if temp is None else float(temp)
            temp_k = temp_c + 273.15
            A = (math.log10(max(tds, 1.0)) - 1.0) / 10.0
            B = -13.12 * math.log10(temp_k) + 34.55
            C = math.log10(max(float(calcium), 1.0)) - 0.4
            D = math.log10(max(float(alkalinity), 1.0))
            phs = round((9.3 + A + B) - (C + D), 2)
            lsi = round(float(ph) - phs, 2)
            if lsi < -0.5:
                status = "corrosive"
            elif lsi < -0.1:
                status = "agressive"
            elif lsi <= 0.1:
                status = "equilibree"
            elif lsi <= 0.5:
                status = "entartrante"
            else:
                status = "tres_entartrante"
            _, comment = self._lsi_status_comment(status, lsi)
            return lsi, status, phs, minf, tds, comment
        except Exception:
            _, comment = self._lsi_status_comment("incomplet", None)
            return None, "incomplet", None, minf, tds, comment

    def _calculate(self) -> PoolPilotData:
        d = self.config_entry.data
        temp = self._temp_c(d.get(CONF_TEMP_ENTITY))
        forecast = self._weather_forecast_temp()
        ph = self._strip_or_entity_float("ph", d.get(CONF_PH_ENTITY), prefer_strip=False)
        orp = self._float(d.get(CONF_ORP_ENTITY))
        fc_measured = self._strip_or_entity_float("free_chlorine", d.get(CONF_FC_ENTITY), prefer_strip=False)
        ta = self._strip_or_entity_float("alkalinity", d.get(CONF_TA_ENTITY), prefer_strip=True)
        ch = self._strip_or_entity_float("calcium", d.get(CONF_CH_ENTITY), prefer_strip=True)
        cya = self._strip_or_entity_float("cya", d.get(CONF_CYA_ENTITY), prefer_strip=True)
        salt = self._float(d.get(CONF_SALT_ENTITY))
        chlorine_mode = self._chlorine_mode()
        disinfection_mode = self._disinfection_mode()
        pool_type = self._pool_type()
        chlorine_applicable = pool_type in (POOL_TYPE_CHLORINE, POOL_TYPE_SALT)
        estimated_fc = self._estimated_free_chlorine(orp, ph, temp) if chlorine_applicable else None

        if not chlorine_applicable:
            fc = None
            chlorine_mode_used = "not_applicable"
            chlorine_source = "ORP / RedOx"
        elif disinfection_mode == "orp":
            fc = estimated_fc
            chlorine_mode_used = "estimated"
            chlorine_source = "ORP + pH"
        elif disinfection_mode == "hybrid":
            fc = fc_measured if fc_measured is not None else estimated_fc
            chlorine_mode_used = "measured" if fc_measured is not None else "estimated"
            chlorine_source = "capteur + ORP" if fc_measured is not None else "ORP + pH"
        elif chlorine_mode == "estimated" or fc_measured is None:
            fc = estimated_fc
            chlorine_mode_used = "estimated"
            chlorine_source = "ORP + pH"
        else:
            fc = fc_measured
            chlorine_mode_used = "measured"
            chlorine_source = "capteur"
        active_chlorine, active_chlorine_percent, disinfection_power = self._active_chlorine(fc, ph, temp, cya) if chlorine_applicable else (None, None, "not_applicable")
        lsi, lsi_status, phs, minf, tds, taylor_comment = self._lsi(ph, temp, ta, ch, salt)
        pump_on = self._is_on(self._pump_state_entity())
        hp_on = self._is_on(d.get(CONF_HEATPUMP_ENTITY))
        electrolyzer_type, electrolyzer_on, electrolyzer_output, electrolyzer_boost, electrolyzer_status = self._electrolyzer_snapshot()
        hours, weather_factor = self._filter_hours(temp, forecast, None)
        self._record_live_measurement(ph, orp, temp, fc)

        # Meteo-France yellow vigilance is informational only. Pool Pilot alerts are
        # built from pool chemistry/temperature/algae conditions here; storm weather
        # must only become a Pool Pilot alert from orange level or higher in the card/integration logic.
        pool_alerts = self._build_pool_alerts(temp, ph, orp, fc, weather_factor)
        algae_score, algae_level, algae_reasons = self._algae_risk(temp, ph, orp, fc, weather_factor)
        chemistry_status, alerts = self._chemistry_status(ph, orp, fc)
        recs = self._build_recommendations(ph, fc, orp, algae_score)
        treatment_recs = self._build_treatment_recommendations(fc, orp)
        for a in pool_alerts:
            if a.get('title'):
                alerts.append(str(a.get('title')))
        for rec in recs:
            alerts.append(f"Ajouter {self._fmt_quantity(rec.quantity, rec.unit)} de {rec.product_name}")
        for rec in treatment_recs:
            alerts.append(rec.message)
        bathing = "unknown"
        if chemistry_status == "ok" and temp is not None:
            bathing = "ideal" if 24 <= temp <= 30 else "ok"
        elif chemistry_status == "warning":
            bathing = "avoid"
        base_actions = []
        if hours is not None:
            base_actions.append("Filtration recommandée")
        if alerts:
            base_actions.extend(alerts[:2])
        if hp_on and pump_on is False:
            base_actions.append("PAC active sans pompe détectée")
        if treatment_recs:
            base_actions.insert(0, treatment_recs[0].message)

        auto_remaining = self._auto_filter_remaining_hours()
        auto_active = auto_remaining is not None and auto_remaining > 0
        schedule_windows = self._schedule_windows_as_dicts(hours) if self._auto_schedule_enabled else []
        schedule_next = self._next_schedule_start() if self._auto_schedule_enabled else None
        schedule_target = self._auto_schedule_target_hours() if self._auto_schedule_enabled else None
        schedule_done = round(self._auto_schedule_seconds_today / 3600, 2) if self._auto_schedule_enabled else None
        start, end = self._allowed_window_today()
        schedule_status = "disabled"
        auto_filter_summary = "idle"
        if self._auto_schedule_enabled:
            now = dt_util.now()
            if schedule_target is not None and schedule_done is not None and schedule_done >= schedule_target:
                schedule_status = "done"
                auto_filter_summary = "Filtration intelligente terminée"
            elif start <= now < end and pump_on is True:
                schedule_status = "running"
                auto_filter_summary = "Filtration intelligente en cours"
            else:
                schedule_status = "waiting"
                auto_filter_summary = "Filtration intelligente programmée"
        if auto_active:
            auto_filter_summary = "Filtration automatique en cours"

        progress_target = schedule_target if schedule_target is not None else (float(hours or 0.0) if hours is not None else None)
        progress_done = schedule_done if schedule_done is not None else (round(max(0.0, ((dt_util.now() - self._auto_filter_start).total_seconds() / 3600)), 2) if self._auto_filter_start else 0.0)
        progress_percent = None
        progress_remaining = None
        if progress_target is not None and progress_target > 0:
            progress_percent = round(max(0.0, min(100.0, (float(progress_done or 0.0) / progress_target) * 100.0)), 1)
            progress_remaining = round(max(0.0, progress_target - float(progress_done or 0.0)), 2)

        actions = []
        if auto_filter_summary != "idle":
            actions.append(auto_filter_summary)
        actions.extend(base_actions)
        health_score = self._health_score(chemistry_status, algae_score, pool_alerts)
        vigilance = self._build_vigilance(temp, ph, orp, fc, algae_score, algae_level, weather_factor, chemistry_status)
        has_active_alert = bool(pool_alerts or recs or treatment_recs)
        if recs:
            alert_summary = "Recommandation produit"
        elif treatment_recs:
            alert_summary = "Recommandation de traitement"
        elif pool_alerts:
            alert_summary = "Alerte Pool Pilot"
        else:
            alert_summary = "Aucune alerte"
        correction_active_until = None
        correction_summary = None
        center_hour = float(self.option(CONF_FILTRATION_CENTER_HOUR, DEFAULT_FILTRATION_CENTER_HOUR))
        center_hour = max(0.0, min(23.5, center_hour))
        placement_mode = str(self.option(CONF_FILTRATION_PLACEMENT_MODE, DEFAULT_FILTRATION_PLACEMENT_MODE))
        available_hours = round(max(0.0, (end - start).total_seconds() / 3600), 2)
        scheduled_hours = min(float(hours or 0.0), available_hours) if placement_mode == FILTRATION_PLACEMENT_WINDOW else float(hours or 0.0)
        detail = {
            "mode": "auto",
            "disinfection_mode": disinfection_mode,
            "pool_type": pool_type,
            "start": start.strftime("%H:%M"),
            "end": end.strftime("%H:%M"),
            "window_label": f"{start.strftime('%H:%M')} → {end.strftime('%H:%M')}",
            "placement_mode": placement_mode,
            "center_hour": center_hour if placement_mode == FILTRATION_PLACEMENT_CENTERED else None,
            "center_label": f"Centrée sur {center_hour:g} h" if placement_mode == FILTRATION_PLACEMENT_CENTERED else None,
            "earliest_start": self.option(CONF_AUTO_START_TIME, DEFAULT_AUTO_START_TIME) if placement_mode == FILTRATION_PLACEMENT_WINDOW else None,
            "latest_end": self.option(CONF_AUTO_END_TIME, DEFAULT_AUTO_END_TIME) if placement_mode == FILTRATION_PLACEMENT_WINDOW else None,
            "requested_hours": hours,
            "scheduled_hours": round(scheduled_hours, 2),
            "window_capacity_hours": available_hours,
            "duration_constrained": bool(hours is not None and scheduled_hours + 0.01 < float(hours)),
            "water_temp_c": temp,
            "forecast_temp_c": forecast,
            "forecast_source": self._forecast_daily_source,
            "weather_factor": weather_factor,
            "maintenance_mode": self._maintenance_mode,
            "filtration_progress_percent": progress_percent,
            "filtration_remaining_hours": progress_remaining,
            "base_hours": round((temp / float(self.option(CONF_FILTER_COEF, DEFAULT_FILTER_COEF))), 2) if temp is not None else None,
        }
        return PoolPilotData(
            water_temp_c=temp,
            ph=ph,
            orp=orp,
            free_chlorine=fc,
            estimated_free_chlorine=estimated_fc,
            active_chlorine=active_chlorine,
            active_chlorine_percent=active_chlorine_percent,
            chlorine_mode_used=chlorine_mode_used,
            chlorine_source=chlorine_source,
            disinfection_power=disinfection_power,
            lsi=lsi,
            lsi_status=lsi_status,
            phs=phs,
            minf=minf,
            tds=tds,
            taylor_status=lsi_status,
            taylor_comment=taylor_comment,
            alkalinity=ta,
            calcium=ch,
            cya=cya,
            salt=salt,
            strip_test=dict(self.strip_test),
            raw_measurements=list(self.raw_measurements),
            maintenance_journal=list(self.maintenance_journal),
            forecast_temp_c=forecast,
            pump_on=pump_on,
            heatpump_on=hp_on,
            maintenance_mode=self._maintenance_mode,
            electrolyzer_type=electrolyzer_type,
            electrolyzer_on=electrolyzer_on,
            electrolyzer_output_percent=electrolyzer_output,
            electrolyzer_boost_on=electrolyzer_boost,
            electrolyzer_status=electrolyzer_status,
            recommended_filter_hours=hours,
            weather_factor=weather_factor,
            chemistry_status=chemistry_status,
            bathing_status=bathing,
            action_summary=" · ".join(actions) if actions else "Aucune action",
            alerts=alerts,
            pool_alerts=pool_alerts,
            algae_risk_score=algae_score,
            algae_risk_level=algae_level,
            health_score=health_score,
            has_active_alert=has_active_alert,
            alert_summary=alert_summary,
            correction_active_until=correction_active_until,
            correction_summary=correction_summary,
            vigilance=vigilance,
            recommendations=recs,
            treatment_recommendations=treatment_recs,
            pool_type=self._pool_type(),
            products=list(self.products.values()),
            last_product_confirmed=self._last_product_confirmed,
            last_updated=dt_util.now(),
            auto_filter_active=auto_active,
            auto_filter_end=self._auto_filter_end,
            auto_filter_remaining_hours=auto_remaining,
            auto_filter_summary=auto_filter_summary,
            auto_schedule_enabled=self._auto_schedule_enabled,
            auto_schedule_status=schedule_status,
            auto_schedule_windows=schedule_windows,
            auto_schedule_next_start=schedule_next,
            auto_schedule_target_hours=schedule_target,
            auto_schedule_done_hours=schedule_done,
            filtration_progress_percent=progress_percent,
            filtration_remaining_hours=progress_remaining,
            auto_schedule_end_limit=end.strftime("%H:%M"),
            detail=detail,
        )
