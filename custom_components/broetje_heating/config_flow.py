"""Config flow for Brötje Heatpump integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.helpers.selector import (
    EntityFilterSelectorConfig,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .arbeitszahl import valid_baseline_pair
from .const import (
    CONF_ARBEITSZAHL_ELECTRICAL_BASELINE,
    CONF_ARBEITSZAHL_THERMAL_BASELINE,
    CONF_EXTERNAL_ROOM_SENSOR_AGGREGATION,
    CONF_EXTERNAL_ROOM_SENSOR_ENTITY_IDS,
    CONF_EXTERNAL_ROOM_SENSOR_TIMEOUT,
    CONF_EXTERNAL_ROOM_SENSOR_WRITE_INTERVAL,
    CONF_EXTERNAL_ROOM_SENSORS,
    CONF_IWR_FEATURES,
    CONF_IWR_FEATURES_SOURCE,
    CONF_IWR_ZONE_DETAILS,
    CONF_REGISTER_SCAN_INITIAL,
    CONF_SCAN_INTERVAL,
    CONF_SCAN_INTERVAL_FAST,
    CONF_SCAN_INTERVAL_NORMAL,
    CONF_SCAN_INTERVAL_SLOW,
    CONF_UNIT_ID,
    CONF_ZONES,
    DEFAULT_EXTERNAL_ROOM_SENSOR_TIMEOUT,
    DEFAULT_EXTERNAL_ROOM_SENSOR_WRITE_INTERVAL,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL_FAST,
    DEFAULT_SCAN_INTERVAL_SLOW,
    DEFAULT_UNIT_ID,
    DOMAIN,
    EXTERNAL_ROOM_SENSOR_AGGREGATION_AVERAGE,
    EXTERNAL_ROOM_SENSOR_AGGREGATION_MAX,
    EXTERNAL_ROOM_SENSOR_AGGREGATION_MIN,
    FEATURE_BMS,
    FEATURE_BUFFER_TANK,
    FEATURE_CASCADE,
    FEATURE_COOLING,
    FEATURE_HYBRID,
    FEATURE_SOLAR,
    FEATURE_THERMODYNAMIC_WATER_HEATER,
    IWR_FEATURES_SOURCE_MANUAL,
    MODBUS_REQUEST_RETRIES,
    MODBUS_REQUEST_TIMEOUT_SECONDS,
)
from .devices import CONF_DEVICE_TYPE, DEVICE_MODELS, DeviceType
from .iwr_setup import (
    ZONE_ROLE_HEATING,
    SerializedModbusDiscoveryReader,
    detect_iwr_setup,
)
from .register_scan import validate_scan_passes, validate_scan_request

_LOGGER = logging.getLogger(__name__)

STEP_CONNECTION_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_PORT, default=DEFAULT_PORT): int,
        vol.Required(CONF_UNIT_ID, default=DEFAULT_UNIT_ID): int,
    }
)


class CannotConnect(Exception):
    """Error to indicate we cannot connect."""


def _normalize_feature_selection(
    selected: dict[str, Any] | None,
) -> dict[str, bool]:
    """Return feature flags with explicit bool defaults."""
    selected = selected or {}
    return {
        FEATURE_HYBRID: bool(selected.get(FEATURE_HYBRID, False)),
        FEATURE_CASCADE: bool(selected.get(FEATURE_CASCADE, False)),
        FEATURE_COOLING: bool(selected.get(FEATURE_COOLING, False)),
        FEATURE_BUFFER_TANK: bool(selected.get(FEATURE_BUFFER_TANK, False)),
        FEATURE_SOLAR: bool(selected.get(FEATURE_SOLAR, False)),
        FEATURE_THERMODYNAMIC_WATER_HEATER: bool(
            selected.get(FEATURE_THERMODYNAMIC_WATER_HEATER, False)
        ),
        FEATURE_BMS: bool(selected.get(FEATURE_BMS, False)),
    }


def _build_iwr_setup_schema(
    zone_options: list[SelectOptionDict],
    preselected: list[str],
    features: dict[str, bool],
) -> vol.Schema:
    """Build a voluptuous schema for zone + feature selection."""
    return vol.Schema(
        {
            vol.Required("zones", default=preselected): SelectSelector(
                SelectSelectorConfig(
                    options=zone_options,
                    multiple=True,
                    mode=SelectSelectorMode.LIST,
                )
            ),
            vol.Required(
                FEATURE_HYBRID, default=features.get(FEATURE_HYBRID, False)
            ): bool,
            vol.Required(
                FEATURE_CASCADE, default=features.get(FEATURE_CASCADE, False)
            ): bool,
            vol.Required(
                FEATURE_COOLING, default=features.get(FEATURE_COOLING, False)
            ): bool,
            vol.Required(
                FEATURE_BUFFER_TANK,
                default=features.get(FEATURE_BUFFER_TANK, False),
            ): bool,
            vol.Required(
                FEATURE_THERMODYNAMIC_WATER_HEATER,
                default=features.get(FEATURE_THERMODYNAMIC_WATER_HEATER, False),
            ): bool,
            vol.Required(FEATURE_BMS, default=features.get(FEATURE_BMS, False)): bool,
        }
    )


def _parse_zone_selection(user_input: dict[str, Any]) -> list[int]:
    """Parse zone selection from form input, returning sorted 1-based zone numbers."""
    return sorted(int(z) for z in user_input["zones"])


def _external_room_sensor_field(zone: int) -> str:
    """Return the config-flow field name for an external room sensor source."""
    return f"zone_{zone}_external_room_sensor"


def _external_room_sensor_aggregation_field(zone: int) -> str:
    """Return the config-flow field name for an external room sensor aggregation."""
    return f"zone_{zone}_external_room_sensor_aggregation"


def _external_room_sensor_write_interval_field(zone: int) -> str:
    """Return the config-flow field name for the external room sensor write interval."""
    return f"zone_{zone}_external_room_sensor_write_interval"


def _external_room_sensor_timeout_field(zone: int) -> str:
    """Return the config-flow field name for the external room sensor timeout."""
    return f"zone_{zone}_external_room_sensor_timeout"


def _heating_zones_from_details(
    zones: list[int], zone_details: dict[str, Any] | None
) -> list[int]:
    """Return only heating zones from the configured zone set."""
    zone_details = zone_details or {}
    return [
        zone
        for zone in zones
        if zone_details.get(str(zone), {}).get("role", ZONE_ROLE_HEATING)
        == ZONE_ROLE_HEATING
    ]


def _aggregation_options() -> list[SelectOptionDict]:
    """Return the selectable aggregation strategies."""
    return [
        SelectOptionDict(
            value=EXTERNAL_ROOM_SENSOR_AGGREGATION_AVERAGE,
            label="Durchschnitt",
        ),
        SelectOptionDict(value=EXTERNAL_ROOM_SENSOR_AGGREGATION_MIN, label="Minimum"),
        SelectOptionDict(value=EXTERNAL_ROOM_SENSOR_AGGREGATION_MAX, label="Maximum"),
    ]


def _build_external_room_sensor_schema(
    zones: list[int],
    configured: dict[str, Any] | None,
) -> vol.Schema:
    """Build a schema for optional external room-temperature source entities."""
    configured = configured or {}
    aggregation_options = _aggregation_options()
    schema: dict[Any, Any] = {}

    for zone in zones:
        zone_config = configured.get(str(zone), {})
        if isinstance(zone_config, str):
            zone_config = {
                CONF_EXTERNAL_ROOM_SENSOR_ENTITY_IDS: [zone_config],
                CONF_EXTERNAL_ROOM_SENSOR_AGGREGATION: EXTERNAL_ROOM_SENSOR_AGGREGATION_AVERAGE,
                CONF_EXTERNAL_ROOM_SENSOR_WRITE_INTERVAL: DEFAULT_EXTERNAL_ROOM_SENSOR_WRITE_INTERVAL,
                CONF_EXTERNAL_ROOM_SENSOR_TIMEOUT: DEFAULT_EXTERNAL_ROOM_SENSOR_TIMEOUT,
            }
        elif not isinstance(zone_config, dict):
            zone_config = {}

        schema[
            vol.Optional(
                _external_room_sensor_field(zone),
                default=zone_config.get(CONF_EXTERNAL_ROOM_SENSOR_ENTITY_IDS, []),
            )
        ] = EntitySelector(
            EntitySelectorConfig(
                multiple=True,
                filter=EntityFilterSelectorConfig(
                    domain="sensor",
                    device_class="temperature",
                ),
            )
        )
        schema[
            vol.Optional(
                _external_room_sensor_aggregation_field(zone),
                default=zone_config.get(
                    CONF_EXTERNAL_ROOM_SENSOR_AGGREGATION,
                    EXTERNAL_ROOM_SENSOR_AGGREGATION_AVERAGE,
                ),
            )
        ] = SelectSelector(
            SelectSelectorConfig(
                options=aggregation_options,
                multiple=False,
                mode=SelectSelectorMode.LIST,
            )
        )
        # Home Assistant renders the aggregation field as a native dropdown
        # directly below the entity selector in the same form.
        schema[
            vol.Optional(
                _external_room_sensor_write_interval_field(zone),
                default=zone_config.get(
                    CONF_EXTERNAL_ROOM_SENSOR_WRITE_INTERVAL,
                    DEFAULT_EXTERNAL_ROOM_SENSOR_WRITE_INTERVAL,
                ),
            )
        ] = vol.All(int, vol.Range(min=15, max=3600))
        schema[
            vol.Optional(
                _external_room_sensor_timeout_field(zone),
                default=zone_config.get(
                    CONF_EXTERNAL_ROOM_SENSOR_TIMEOUT,
                    DEFAULT_EXTERNAL_ROOM_SENSOR_TIMEOUT,
                ),
            )
        ] = vol.All(int, vol.Range(min=300, max=86400))

    return vol.Schema(schema)


def _parse_external_room_sensor_selection(
    zones: list[int], user_input: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    """Normalize external room sensor selections from a flow form."""
    selected: dict[str, dict[str, Any]] = {}
    for zone in zones:
        raw_entities = user_input.get(_external_room_sensor_field(zone), [])
        if isinstance(raw_entities, str):
            raw_entities = [raw_entities]
        if not isinstance(raw_entities, list):
            continue

        entity_ids = [
            entity_id.strip()
            for entity_id in raw_entities
            if isinstance(entity_id, str) and entity_id.strip()
        ]
        if not entity_ids:
            continue

        aggregation = user_input.get(
            _external_room_sensor_aggregation_field(zone),
            EXTERNAL_ROOM_SENSOR_AGGREGATION_AVERAGE,
        )
        if aggregation not in {
            EXTERNAL_ROOM_SENSOR_AGGREGATION_AVERAGE,
            EXTERNAL_ROOM_SENSOR_AGGREGATION_MIN,
            EXTERNAL_ROOM_SENSOR_AGGREGATION_MAX,
        }:
            aggregation = EXTERNAL_ROOM_SENSOR_AGGREGATION_AVERAGE

        selected[str(zone)] = {
            CONF_EXTERNAL_ROOM_SENSOR_ENTITY_IDS: entity_ids,
            CONF_EXTERNAL_ROOM_SENSOR_AGGREGATION: aggregation,
            CONF_EXTERNAL_ROOM_SENSOR_WRITE_INTERVAL: int(
                user_input.get(
                    _external_room_sensor_write_interval_field(zone),
                    DEFAULT_EXTERNAL_ROOM_SENSOR_WRITE_INTERVAL,
                )
            ),
            CONF_EXTERNAL_ROOM_SENSOR_TIMEOUT: int(
                user_input.get(
                    _external_room_sensor_timeout_field(zone),
                    DEFAULT_EXTERNAL_ROOM_SENSOR_TIMEOUT,
                )
            ),
        }
    return selected


# ---------------------------------------------------------------------------
# Options flow
# ---------------------------------------------------------------------------


class BroetjeOptionsFlow(OptionsFlow):
    """Handle options for Brötje Heatpump."""

    def __init__(self) -> None:
        """Initialize options flow."""
        self._zone_options: list[SelectOptionDict] = []
        self._preselected: list[str] = []
        self._detected_setup: dict[str, Any] | None = None
        self._selected_zones: list[int] = []

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Entry point: show menu for IWR, or go straight to general for ISR."""
        device_type = self.config_entry.data.get(CONF_DEVICE_TYPE)
        if device_type == DeviceType.IWR.value:
            return self.async_show_menu(
                step_id="init",
                menu_options=[
                    "general",
                    "zone_config",
                    "external_room_sensors",
                    "arbeitszahl",
                    "register_scan",
                ],
            )
        return await self.async_step_general(user_input)

    async def async_step_general(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage polling profile interval options."""
        if user_input is not None:
            return self.async_create_entry(
                data={**self.config_entry.options, **user_input}
            )

        fast_interval = self.config_entry.options.get(
            CONF_SCAN_INTERVAL_FAST, DEFAULT_SCAN_INTERVAL_FAST
        )
        normal_interval = self.config_entry.options.get(
            CONF_SCAN_INTERVAL_NORMAL,
            self.config_entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        )
        slow_interval = self.config_entry.options.get(
            CONF_SCAN_INTERVAL_SLOW, DEFAULT_SCAN_INTERVAL_SLOW
        )

        return self.async_show_form(
            step_id="general",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SCAN_INTERVAL_FAST, default=fast_interval
                    ): vol.All(int, vol.Range(min=10, max=3600)),
                    vol.Required(
                        CONF_SCAN_INTERVAL_NORMAL, default=normal_interval
                    ): vol.All(int, vol.Range(min=10, max=3600)),
                    vol.Required(
                        CONF_SCAN_INTERVAL_SLOW, default=slow_interval
                    ): vol.All(int, vol.Range(min=10, max=3600)),
                }
            ),
        )

    async def async_step_zone_config(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Zone configuration sub-menu: autodetect or manual."""
        return self.async_show_menu(
            step_id="zone_config",
            menu_options=["zones_auto", "zones_manual"],
        )

    async def async_step_zones_auto(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Autodetect zones via the running coordinator."""
        if user_input is not None:
            return await self._async_save_iwr_setup(user_input)

        coordinator = self.config_entry.runtime_data
        self._detected_setup = await coordinator.async_detect_iwr_setup()
        zone_info = self._detected_setup["zone_info"]

        self._zone_options = [
            SelectOptionDict(value=str(z["zone"]), label=z["label"]) for z in zone_info
        ]
        self._preselected = [str(z) for z in self._detected_setup[CONF_ZONES]]

        return self.async_show_form(
            step_id="zones_auto",
            data_schema=_build_iwr_setup_schema(
                self._zone_options,
                self._preselected,
                _normalize_feature_selection(self._detected_setup["features"]),
            ),
        )

    async def async_step_zones_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manually select zones with current zones pre-checked."""
        if user_input is not None:
            return await self._async_save_iwr_setup(user_input)

        coordinator = self.config_entry.runtime_data
        try:
            self._detected_setup = await coordinator.async_detect_iwr_setup()
        except Exception:
            _LOGGER.exception("Manual IWR setup detection failed")
            self._detected_setup = {
                "zone_info": [],
                CONF_ZONES: self.config_entry.data.get(CONF_ZONES, [1]),
                "features": self.config_entry.data.get(CONF_IWR_FEATURES, {}),
                "zone_details": self.config_entry.data.get(CONF_IWR_ZONE_DETAILS, {}),
            }

        current_zones = self.config_entry.data.get(
            CONF_ZONES, self._detected_setup[CONF_ZONES]
        )
        self._zone_options = [
            SelectOptionDict(value=str(z), label=f"Zone {z}") for z in range(1, 13)
        ]
        self._preselected = [str(z) for z in current_zones]

        return self.async_show_form(
            step_id="zones_manual",
            data_schema=_build_iwr_setup_schema(
                self._zone_options,
                self._preselected,
                _normalize_feature_selection(
                    self._detected_setup["features"]
                    or self.config_entry.data.get(CONF_IWR_FEATURES, {})
                ),
            ),
        )

    async def _async_save_iwr_setup(
        self, user_input: dict[str, Any]
    ) -> ConfigFlowResult:
        """Save selected zones and feature groups to entry.data and reload."""
        zones = _parse_zone_selection(user_input)
        features = _normalize_feature_selection(user_input)
        zone_details = (self._detected_setup or {}).get(
            "zone_details", self.config_entry.data.get(CONF_IWR_ZONE_DETAILS, {})
        )
        new_data = {
            **self.config_entry.data,
            CONF_ZONES: zones,
            CONF_IWR_FEATURES: features,
            CONF_IWR_FEATURES_SOURCE: IWR_FEATURES_SOURCE_MANUAL,
            CONF_IWR_ZONE_DETAILS: zone_details,
        }
        self.hass.config_entries.async_update_entry(self.config_entry, data=new_data)
        self.hass.async_create_task(
            self.hass.config_entries.async_reload(self.config_entry.entry_id)
        )
        return self.async_create_entry(data=self.config_entry.options)

    async def async_step_external_room_sensors(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure optional Home Assistant source entities for room-temperature sync."""
        zone_details = self.config_entry.data.get(CONF_IWR_ZONE_DETAILS, {})
        zones = _heating_zones_from_details(
            sorted(self.config_entry.data.get(CONF_ZONES, [])),
            zone_details,
        )
        configured = self.config_entry.options.get(
            CONF_EXTERNAL_ROOM_SENSORS,
            self.config_entry.data.get(CONF_EXTERNAL_ROOM_SENSORS, {}),
        )

        if not zones:
            new_options = {
                **self.config_entry.options,
                CONF_EXTERNAL_ROOM_SENSORS: {},
            }
            self.hass.config_entries.async_update_entry(
                self.config_entry, options=new_options
            )
            return self.async_create_entry(data=new_options)

        if user_input is not None:
            new_options = {
                **self.config_entry.options,
                CONF_EXTERNAL_ROOM_SENSORS: _parse_external_room_sensor_selection(
                    zones, user_input
                ),
            }
            self.hass.config_entries.async_update_entry(
                self.config_entry, options=new_options
            )
            self.hass.async_create_task(
                self.hass.config_entries.async_reload(self.config_entry.entry_id)
            )
            return self.async_create_entry(data=new_options)

        return self.async_show_form(
            step_id="external_room_sensors",
            data_schema=_build_external_room_sensor_schema(zones, configured),
        )

    async def async_step_arbeitszahl(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure local counter baselines for the cumulative working ratio."""
        if user_input is not None:
            electrical = user_input.get(CONF_ARBEITSZAHL_ELECTRICAL_BASELINE)
            thermal = user_input.get(CONF_ARBEITSZAHL_THERMAL_BASELINE)
            if not valid_baseline_pair(electrical, thermal):
                return self.async_show_form(
                    step_id="arbeitszahl",
                    data_schema=self._arbeitszahl_schema(),
                    errors={"base": "baseline_pair_required"},
                )
            new_options = {
                **self.config_entry.options,
                CONF_ARBEITSZAHL_ELECTRICAL_BASELINE: electrical,
                CONF_ARBEITSZAHL_THERMAL_BASELINE: thermal,
            }
            self.hass.config_entries.async_update_entry(
                self.config_entry, options=new_options
            )
            self.hass.async_create_task(
                self.hass.config_entries.async_reload(self.config_entry.entry_id)
            )
            return self.async_create_entry(data=new_options)

        return self.async_show_form(
            step_id="arbeitszahl", data_schema=self._arbeitszahl_schema()
        )

    async def async_step_register_scan(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show actions for the optional explicit read-only register scan."""
        return self.async_show_menu(
            step_id="register_scan",
            menu_options=[
                "register_scan_start",
                "register_scan_status",
                "register_scan_cancel",
            ],
        )

    async def async_step_register_scan_start(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Start a bounded FC03/FC04 raw-register scan."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                start, end, register_types, request_budget = validate_scan_request(
                    user_input["start_address"],
                    user_input["end_address"],
                    user_input["register_types"],
                    user_input["request_budget"],
                )
                passes = validate_scan_passes(user_input.get("passes", 1))
                started = self.config_entry.runtime_data.async_start_register_scan(
                    start, end, register_types, request_budget, passes
                )
            except (KeyError, ValueError):
                errors["base"] = "invalid_scan_range"
            else:
                if not started:
                    errors["base"] = "scan_already_running_or_unavailable"
                else:
                    return await self.async_step_register_scan_status()

        return self.async_show_form(
            step_id="register_scan_start",
            data_schema=vol.Schema(
                {
                    vol.Required("start_address", default=0): vol.All(
                        int, vol.Range(min=0, max=65535)
                    ),
                    vol.Required("end_address", default=65535): vol.All(
                        int, vol.Range(min=0, max=65535)
                    ),
                    vol.Required("request_budget", default=300000): vol.All(
                        int, vol.Range(min=1000, max=300000)
                    ),
                    vol.Required("passes", default=1): vol.All(
                        int, vol.Range(min=1, max=10)
                    ),
                    vol.Required(
                        "register_types", default=["holding", "input"]
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(value="holding", label="FC03 holding"),
                                SelectOptionDict(value="input", label="FC04 input"),
                            ],
                            multiple=True,
                            mode=SelectSelectorMode.LIST,
                        )
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_register_scan_status(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Display status; submitting the empty form refreshes the snapshot."""
        status = self.config_entry.runtime_data.register_scan_status()
        return self.async_show_form(
            step_id="register_scan_status",
            data_schema=vol.Schema({}),
            description_placeholders={
                "status": str(status.get("state", "idle")),
                "progress": (
                    f"{status.get('processed_registers', 0)} / "
                    f"{status.get('total_registers', 0)}"
                ),
                "current": (
                    f"Pass {status.get('current_pass', 0)}/{status.get('passes', 1)} · "
                    f"{status.get('current_register_type') or '—'} "
                    f"{status.get('current_address', '—')}"
                ),
                "result_file": status.get("result_file", "—"),
                "last_error": status.get("last_error") or "—",
                "requests": (
                    f"{status.get('request_count', 0)} / "
                    f"{status.get('request_budget', 0)}"
                ),
            },
        )

    async def async_step_register_scan_cancel(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask before cancelling, then return to the refreshed status view."""
        if user_input is not None:
            if user_input.get("confirm_cancel", False):
                await self.config_entry.runtime_data.async_cancel_register_scan()
            return await self.async_step_register_scan_status()
        return self.async_show_form(
            step_id="register_scan_cancel",
            data_schema=vol.Schema(
                {vol.Required("confirm_cancel", default=False): bool}
            ),
        )

    def _arbeitszahl_schema(self) -> vol.Schema:
        """Build optional baseline fields; both must be set or both omitted."""
        number_selector = NumberSelector(
            NumberSelectorConfig(min=0, step=0.01, mode=NumberSelectorMode.BOX)
        )
        return vol.Schema(
            {
                vol.Optional(
                    CONF_ARBEITSZAHL_ELECTRICAL_BASELINE,
                    default=self.config_entry.options.get(
                        CONF_ARBEITSZAHL_ELECTRICAL_BASELINE
                    ),
                ): vol.Any(None, number_selector),
                vol.Optional(
                    CONF_ARBEITSZAHL_THERMAL_BASELINE,
                    default=self.config_entry.options.get(
                        CONF_ARBEITSZAHL_THERMAL_BASELINE
                    ),
                ): vol.Any(None, number_selector),
            }
        )


# ---------------------------------------------------------------------------
# Config flow
# ---------------------------------------------------------------------------


class BroetjeHeatpumpConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Brötje Heatpump."""

    VERSION = 3
    MINOR_VERSION = 6

    @staticmethod
    def async_get_options_flow(
        config_entry: ConfigEntry,
    ) -> BroetjeOptionsFlow:
        """Get the options flow handler."""
        return BroetjeOptionsFlow()

    def __init__(self) -> None:
        """Initialize the flow."""
        self._device_type: DeviceType | None = None
        self._connection_data: dict[str, Any] = {}
        self._zone_options: list[SelectOptionDict] = []
        self._preselected: list[str] = []
        self._detected_setup: dict[str, Any] | None = None
        self._selected_zones: list[int] = []

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle device type selection via menu."""
        return self.async_show_menu(
            step_id="user",
            menu_options=["isr", "iwr"],
        )

    async def async_step_isr(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle ISR connection setup."""
        self._device_type = DeviceType.ISR
        return await self._async_step_connection(user_input)

    async def async_step_iwr(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle IWR connection setup."""
        self._device_type = DeviceType.IWR
        return await self._async_step_connection(user_input)

    async def _async_step_connection(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle connection details (shared by ISR and IWR steps)."""
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                await self._test_connection(
                    user_input[CONF_HOST],
                    user_input[CONF_PORT],
                    user_input[CONF_UNIT_ID],
                )
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"
            else:
                if self._device_type == DeviceType.IWR:
                    self._connection_data = user_input
                    return await self.async_step_iwr_zone_method()

                return await self._async_create_entry(user_input)

        return self.async_show_form(
            step_id=self._device_type.value,
            data_schema=STEP_CONNECTION_DATA_SCHEMA,
            errors=errors,
        )

    async def async_step_iwr_zone_method(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Zone configuration method menu: autodetect or manual."""
        return self.async_show_menu(
            step_id="iwr_zone_method",
            menu_options=["iwr_zones_auto", "iwr_zones_manual"],
        )

    async def async_step_iwr_zones_auto(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Autodetect zones and present multi-select with pre-checked active zones."""
        if user_input is not None:
            self._selected_zones = _parse_zone_selection(user_input)
            self._connection_data[CONF_ZONES] = self._selected_zones
            self._connection_data[CONF_IWR_FEATURES] = _normalize_feature_selection(
                user_input
            )
            self._connection_data[CONF_IWR_FEATURES_SOURCE] = IWR_FEATURES_SOURCE_MANUAL
            if self._detected_setup is not None:
                self._connection_data[CONF_IWR_ZONE_DETAILS] = self._detected_setup[
                    "zone_details"
                ]
            return await self.async_step_iwr_external_room_sensors()

        from pymodbus.client import AsyncModbusTcpClient

        client = AsyncModbusTcpClient(
            host=self._connection_data[CONF_HOST],
            port=self._connection_data[CONF_PORT],
            timeout=MODBUS_REQUEST_TIMEOUT_SECONDS,
            retries=MODBUS_REQUEST_RETRIES,
        )
        try:
            connected = await client.connect()
            if not connected:
                _LOGGER.error("Zone detection: failed to connect to Modbus device")
            reader = SerializedModbusDiscoveryReader(
                client, self._connection_data[CONF_UNIT_ID]
            )
            self._detected_setup = await detect_iwr_setup(reader)
        finally:
            client.close()

        zone_info = self._detected_setup["zone_info"]
        self._zone_options = [
            SelectOptionDict(value=str(z["zone"]), label=z["label"]) for z in zone_info
        ]
        self._preselected = [str(z) for z in self._detected_setup[CONF_ZONES]]

        return self.async_show_form(
            step_id="iwr_zones_auto",
            data_schema=_build_iwr_setup_schema(
                self._zone_options,
                self._preselected,
                _normalize_feature_selection(self._detected_setup["features"]),
            ),
        )

    async def async_step_iwr_zones_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manually select zones from all 12 options."""
        if user_input is not None:
            self._selected_zones = _parse_zone_selection(user_input)
            self._connection_data[CONF_ZONES] = self._selected_zones
            self._connection_data[CONF_IWR_FEATURES] = _normalize_feature_selection(
                user_input
            )
            self._connection_data[CONF_IWR_FEATURES_SOURCE] = IWR_FEATURES_SOURCE_MANUAL
            if self._detected_setup is not None:
                self._connection_data[CONF_IWR_ZONE_DETAILS] = self._detected_setup[
                    "zone_details"
                ]
            return await self.async_step_iwr_external_room_sensors()

        from pymodbus.client import AsyncModbusTcpClient

        client = AsyncModbusTcpClient(
            host=self._connection_data[CONF_HOST],
            port=self._connection_data[CONF_PORT],
            timeout=MODBUS_REQUEST_TIMEOUT_SECONDS,
            retries=MODBUS_REQUEST_RETRIES,
        )
        try:
            connected = await client.connect()
            if connected:
                reader = SerializedModbusDiscoveryReader(
                    client, self._connection_data[CONF_UNIT_ID]
                )
                self._detected_setup = await detect_iwr_setup(reader)
        finally:
            client.close()

        self._zone_options = [
            SelectOptionDict(value=str(z), label=f"Zone {z}") for z in range(1, 13)
        ]

        return self.async_show_form(
            step_id="iwr_zones_manual",
            data_schema=_build_iwr_setup_schema(
                self._zone_options,
                [str(z) for z in (self._detected_setup or {}).get(CONF_ZONES, [])],
                _normalize_feature_selection(
                    (self._detected_setup or {}).get("features", {})
                ),
            ),
        )

    async def async_step_iwr_external_room_sensors(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure optional Home Assistant sensor sources during initial setup."""
        zones = self._selected_zones or self._connection_data.get(CONF_ZONES, [])
        zone_details = self._connection_data.get(CONF_IWR_ZONE_DETAILS, {})
        heating_zones = _heating_zones_from_details(zones, zone_details)
        configured = self._connection_data.get(CONF_EXTERNAL_ROOM_SENSORS, {})

        if not heating_zones:
            self._connection_data[CONF_EXTERNAL_ROOM_SENSORS] = {}
            return await self.async_step_iwr_register_scan()

        if user_input is not None:
            self._connection_data[CONF_EXTERNAL_ROOM_SENSORS] = (
                _parse_external_room_sensor_selection(heating_zones, user_input)
            )
            return await self.async_step_iwr_register_scan()

        return self.async_show_form(
            step_id="iwr_external_room_sensors",
            data_schema=_build_external_room_sensor_schema(heating_zones, configured),
        )

    async def async_step_iwr_register_scan(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Optionally queue a raw GTW-08 scan after the integration loads."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("start_initial_register_scan", False):
                try:
                    start, end, register_types, request_budget = validate_scan_request(
                        user_input["start_address"],
                        user_input["end_address"],
                        user_input["register_types"],
                        user_input["request_budget"],
                    )
                    passes = validate_scan_passes(user_input.get("passes", 1))
                except (KeyError, ValueError):
                    errors["base"] = "invalid_scan_range"
                else:
                    self._connection_data[CONF_REGISTER_SCAN_INITIAL] = {
                        "start_address": start,
                        "end_address": end,
                        "register_types": list(register_types),
                        "request_budget": request_budget,
                        "passes": passes,
                    }
            if not errors:
                return await self._async_create_entry(self._connection_data)

        return self.async_show_form(
            step_id="iwr_register_scan",
            data_schema=vol.Schema(
                {
                    vol.Required("start_initial_register_scan", default=False): bool,
                    vol.Required("start_address", default=0): vol.All(
                        int, vol.Range(min=0, max=65535)
                    ),
                    vol.Required("end_address", default=65535): vol.All(
                        int, vol.Range(min=0, max=65535)
                    ),
                    vol.Required("request_budget", default=300000): vol.All(
                        int, vol.Range(min=1000, max=300000)
                    ),
                    vol.Required("passes", default=1): vol.All(
                        int, vol.Range(min=1, max=10)
                    ),
                    vol.Required(
                        "register_types", default=["holding", "input"]
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(value="holding", label="FC03 holding"),
                                SelectOptionDict(value="input", label="FC04 input"),
                            ],
                            multiple=True,
                            mode=SelectSelectorMode.LIST,
                        )
                    ),
                }
            ),
            errors=errors,
        )

    async def _async_create_entry(
        self, connection_data: dict[str, Any]
    ) -> ConfigFlowResult:
        """Create a config entry from validated connection data."""
        device_type = self._device_type.value
        unique_id = f"broetje_{device_type}_{connection_data[CONF_HOST]}_{connection_data[CONF_UNIT_ID]}"
        await self.async_set_unique_id(unique_id)
        self._abort_if_unique_id_configured()

        model_name = DEVICE_MODELS[self._device_type]
        data = {**connection_data, CONF_DEVICE_TYPE: device_type}

        return self.async_create_entry(
            title=f"Brötje {model_name} ({connection_data[CONF_HOST]})",
            data=data,
        )

    async def _test_connection(self, host: str, port: int, unit_id: int) -> None:
        """Test if we can connect to the Modbus device."""
        from pymodbus.client import AsyncModbusTcpClient

        client = AsyncModbusTcpClient(
            host=host,
            port=port,
            timeout=MODBUS_REQUEST_TIMEOUT_SECONDS,
            retries=MODBUS_REQUEST_RETRIES,
        )

        try:
            _LOGGER.debug("Attempting to connect to %s:%s", host, port)

            connected = await client.connect()
            if not connected:
                _LOGGER.error("Failed to connect to %s:%s", host, port)
                raise CannotConnect(f"Failed to connect to {host}:{port}")

            _LOGGER.info("Connection test successful for %s:%s", host, port)

        except OSError as err:
            _LOGGER.error("OS error during connection test: %s", err)
            raise CannotConnect(str(err)) from err
        finally:
            client.close()
