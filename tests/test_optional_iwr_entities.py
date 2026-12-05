"""Source and builder checks for manufacturer-documented optional modules."""

import ast
import csv
import importlib.util
import json
import logging
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "custom_components.broetje_heating"
COORDINATOR_SOURCE = ROOT / "custom_components/broetje_heating/coordinator.py"


def _load_optional_module():
    package = types.ModuleType(PACKAGE)
    package.__path__ = [str(ROOT / "custom_components/broetje_heating")]
    sys.modules[PACKAGE] = package
    devices = types.ModuleType(f"{PACKAGE}.devices")
    devices.__path__ = [str(ROOT / "custom_components/broetje_heating/devices")]
    sys.modules[devices.__name__] = devices
    spec = importlib.util.spec_from_file_location(
        f"{PACKAGE}.devices.iwr_optional",
        ROOT / "custom_components/broetje_heating/devices/iwr_optional.py",
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _register_encoder():
    tree = ast.parse(COORDINATOR_SOURCE.read_text(encoding="utf-8"))
    coordinator = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "BroetjeModbusCoordinator"
    )
    encoder = next(
        node
        for node in coordinator.body
        if isinstance(node, ast.FunctionDef) and node.name == "_encode_register_value"
    )
    encoder.decorator_list = []
    namespace = {}
    module = ast.Module(body=[encoder], type_ignores=[])
    exec(  # noqa: S102
        compile(ast.fix_missing_locations(module), str(COORDINATOR_SOURCE), "exec"),
        namespace,
    )
    return namespace["_encode_register_value"]


def test_optional_specs_build_source_backed_read_only_sensor_maps() -> None:
    module = _load_optional_module()
    registers, sensors, enums = module.build_optional_iwr_maps()
    assert len(module.OPTIONAL_IWR_SENSOR_SPECS) == 101
    assert len(registers) == len(sensors) == 101
    assert len({spec["address"] for spec in module.OPTIONAL_IWR_SENSOR_SPECS}) == 101
    assert all(config["register"] in registers for config in sensors.values())
    assert all("writable" not in config for config in registers.values())
    assert all(registers[key]["source_access"] in {"R", "R/W"} for key in registers)
    assert all(
        spec["data_type"]
        in {"uint8", "int8", "int16", "uint16", "uint32", "enum8", "bool"}
        for spec in module.OPTIONAL_IWR_SENSOR_SPECS
    )
    assert all(
        sensors[key]["enum_map"] in enums
        for key in sensors
        if "enum_map" in sensors[key]
    )


def test_optional_register_csv_rows_match_generated_maps() -> None:
    module = _load_optional_module()
    addresses = {spec["address"]: spec for spec in module.OPTIONAL_IWR_SENSOR_SPECS}
    with (ROOT / "custom_components/broetje_heating/register_map.csv").open(
        newline=""
    ) as handle:
        rows = list(csv.DictReader(handle))
    for address, spec in addresses.items():
        matches = [row for row in rows if row["register"] == str(address)]
        assert matches, address
        row = next(
            (item for item in matches if item["ha_sensor_name"] == spec["key"]), None
        )
        assert row is not None, address
        assert row["datatype"] == spec["data_type"], address
        assert row["rw_spec"] == spec["source_access"], address
        if spec["key"] in {
            "manufacturer_bms_21020_raw",
            "manufacturer_bms_21021_raw",
            "manufacturer_bms_21022_raw",
            "manufacturer_bms_21023_raw",
            "manufacturer_bms_21025_raw",
            "manufacturer_bms_21026_ep014",
        } or spec["key"] in {
            "manufacturer_bms_21024_raw",
            "manufacturer_bms_21028_ap110",
            "manufacturer_bms_21030_gp017",
        }:
            assert row["rw_implemented"].startswith("RW "), address
        else:
            assert row["rw_implemented"] == "R", address


def test_optional_translation_keys_exist_in_both_locales() -> None:
    module = _load_optional_module()
    keys = {spec["key"] for spec in module.OPTIONAL_IWR_SENSOR_SPECS}
    for locale in ("en", "de"):
        translations = json.loads(
            (
                ROOT / f"custom_components/broetje_heating/translations/{locale}.json"
            ).read_text()
        )
        sensor_keys = translations["entity"]["sensor"]
        assert keys <= sensor_keys.keys()


def test_optional_features_are_filtered_independently() -> None:
    source = (ROOT / "custom_components/broetje_heating/devices/iwr.py").read_text()
    tree = ast.parse(source)
    wanted = {"_feature_for_register", "_filter_iwr_register_map"}
    methods = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name in wanted
    ]
    namespace = {
        "FEATURE_CASCADE": "cascade",
        "FEATURE_HYBRID": "hybrid",
        "FEATURE_BUFFER_TANK": "buffer_tank",
        "FEATURE_SOLAR": "solar",
        "FEATURE_THERMODYNAMIC_WATER_HEATER": "thermodynamic_water_heater",
        "FEATURE_BMS": "bms",
        "FEATURE_COOLING": "cooling",
        "SUBDEV_CASCADE": "cascade",
        "SUBDEV_BUFFER_TANK": "buffer_tank",
        "SUBDEV_SOLAR": "solar",
        "SUBDEV_THERMODYNAMIC_WATER_HEATER": "thermodynamic_water_heater",
        "SUBDEV_BMS": "bms",
        "SUBDEV_HYBRID": "hybrid",
        "_is_zone_key_allowed": lambda *_args, **_kwargs: True,
    }
    module = ast.Module(body=methods, type_ignores=[])
    exec(compile(ast.fix_missing_locations(module), "iwr.py", "exec"), namespace)  # noqa: S102
    classify = namespace["_feature_for_register"]
    filter_map = namespace["_filter_iwr_register_map"]
    fixtures = {
        "manufacturer_cascade_7001": {"address": 7001, "sub_device": "cascade"},
        "manufacturer_hybrid_462": {"address": 462, "sub_device": "hybrid"},
        "manufacturer_solar_8114": {"address": 8114, "sub_device": "solar"},
        "manufacturer_thermodynamic_water_heater_9006": {
            "address": 9006,
            "sub_device": "thermodynamic_water_heater",
        },
        "manufacturer_bms_21024": {"address": 21024, "sub_device": "bms"},
    }
    assert filter_map(fixtures, {}, None) == {}
    for key, config in fixtures.items():
        feature = classify(key, config)
        assert feature
        assert set(filter_map(fixtures, {feature: True}, None)) == {key}


def test_cascade_producer_switch_interval_is_gated_and_bounded() -> None:
    module = _load_iwr_module()
    config = module.get_iwr_device_config(features={module.FEATURE_CASCADE: True})
    register = config["register_map"]["cascade_producer_switch_interval"]
    number = config["numbers"]["cascade_producer_switch_interval"]
    assert register["address"] == 7012
    assert register["data_type"] == "uint16"
    assert register["count"] == 1
    assert register["writable"] is True
    assert (register["min"], register["max"]) == (1, 9999)
    assert (number["unit"], number["mode"]) == ("h", "box")

    without_cascade = module.get_iwr_device_config(
        features={module.FEATURE_CASCADE: False}
    )
    assert "cascade_producer_switch_interval" not in without_cascade["register_map"]
    assert "cascade_producer_switch_interval" not in without_cascade["numbers"]


def test_cascade_interval_catalog_row_matches_source_spec() -> None:
    with (ROOT / "custom_components/broetje_heating/register_map.csv").open(
        newline=""
    ) as handle:
        rows = list(csv.DictReader(handle))
    row = next(item for item in rows if item["register"] == "7012")
    assert row["datatype"] == "uint16"
    assert row["unit"] == "h"
    assert row["min_max"] == "1-9999"
    assert row["rw_spec"] == "R/W"
    assert "RW entity" in row["rw_implemented"]


def test_complex_and_conflicting_catalog_entries_are_explicitly_unsupported() -> None:
    with (ROOT / "custom_components/broetje_heating/register_map.csv").open(
        newline=""
    ) as handle:
        rows = list(csv.DictReader(handle))
    by_name = {row["ha_sensor_name"]: row for row in rows}
    schedule = by_name["source_zones x12_689_zone1"]
    assert schedule["datatype"] == "octet_string"
    assert schedule["size"] == "10"
    assert schedule["rw_spec"] == "R/W"
    assert "unsupported" in schedule["rw_implemented"]
    cp280 = by_name["source_zones x12_981_zone1"]
    assert "conflict" in cp280["rw_implemented"]
    assert "universal model gate" in cp280["rw_implemented"]
    cp280_rows = [row for row in rows if row["display_code"] == "CP280 to CP289"]
    assert len(cp280_rows) == 12
    assert all("conflict" in row["rw_implemented"] for row in cp280_rows)
    zone_programs = [
        row
        for row in rows
        if row["category"] == "Zones X12" and row["datatype"] == "octet_string"
    ]
    buffer_programs = [
        row
        for row in rows
        if row["category"] == "BufferTank" and row["datatype"] == "octet_string"
    ]
    assert len(zone_programs) == 372
    assert len(buffer_programs) == 7
    reset = next(row for row in rows if row["register"] == "200")
    assert "destructive" in reset["rw_implemented"]


def test_zone_dhw_temperatures_are_read_only_typed_sensors() -> None:
    module = _load_iwr_module()
    registers = module._build_zone_registers([1, 3])
    sensors = module._build_zone_sensors([1, 3])
    for key, address in (
        ("zone1_dhw_tank_temp_bottom", 1119),
        ("zone1_dhw_tank_temp_top", 1120),
        ("zone3_dhw_tank_temp_bottom", 2143),
        ("zone3_dhw_tank_temp_top", 2144),
    ):
        register = registers[key]
        assert register["address"] == address
        assert register["data_type"] == "int16"
        assert "writable" not in register
        assert key in sensors


def _load_iwr_module():
    package_name = PACKAGE
    package = types.ModuleType(package_name)
    package.__path__ = [str(ROOT / "custom_components/broetje_heating")]
    sys.modules[package_name] = package
    devices = types.ModuleType(f"{package_name}.devices")
    devices.__path__ = [str(ROOT / "custom_components/broetje_heating/devices")]
    sys.modules[devices.__name__] = devices

    const_spec = importlib.util.spec_from_file_location(
        f"{package_name}.const", ROOT / "custom_components/broetje_heating/const.py"
    )
    assert const_spec and const_spec.loader
    const_module = importlib.util.module_from_spec(const_spec)
    sys.modules[const_spec.name] = const_module
    const_spec.loader.exec_module(const_module)

    optional_spec = importlib.util.spec_from_file_location(
        f"{package_name}.devices.iwr_optional",
        ROOT / "custom_components/broetje_heating/devices/iwr_optional.py",
    )
    assert optional_spec and optional_spec.loader
    optional_module = importlib.util.module_from_spec(optional_spec)
    sys.modules[optional_spec.name] = optional_module
    optional_spec.loader.exec_module(optional_module)

    iwr_spec = importlib.util.spec_from_file_location(
        f"{package_name}.devices.iwr",
        ROOT / "custom_components/broetje_heating/devices/iwr.py",
    )
    assert iwr_spec and iwr_spec.loader
    iwr_module = importlib.util.module_from_spec(iwr_spec)
    sys.modules[iwr_spec.name] = iwr_module
    iwr_spec.loader.exec_module(iwr_module)
    return iwr_module


def test_defrost_sensor_is_independent_of_hybrid_feature_gate() -> None:
    module = _load_iwr_module()
    hybrid_entities = {
        "sensors": {"hybrid_cop", "hybrid_cop_threshold"},
        "selects": {"hybrid_mode_selected"},
        "numbers": {"hybrid_electricity_cost_high_tariff"},
    }

    without_hybrid = module.get_iwr_device_config(zones=[], features={"hybrid": False})
    assert "heat_pump_defrost" in without_hybrid["register_map"]
    assert "heat_pump_defrost" in without_hybrid["sensors"]
    hybrid_registers = set().union(*hybrid_entities.values())
    assert not (hybrid_registers & without_hybrid["register_map"].keys())
    for entity_type, keys in hybrid_entities.items():
        assert not (keys & without_hybrid[entity_type].keys())

    with_hybrid = module.get_iwr_device_config(zones=[], features={"hybrid": True})
    assert "heat_pump_defrost" in with_hybrid["sensors"]
    assert hybrid_registers <= with_hybrid["register_map"].keys()
    for entity_type, keys in hybrid_entities.items():
        assert keys <= with_hybrid[entity_type].keys()


def test_optional_default_features_and_solar_autodetection_gate() -> None:
    iwr_tree = ast.parse(
        (ROOT / "custom_components/broetje_heating/devices/iwr.py").read_text()
    )
    config_builder = next(
        node
        for node in ast.walk(iwr_tree)
        if isinstance(node, ast.FunctionDef) and node.name == "get_iwr_device_config"
    )
    default_features = next(
        node.value
        for node in ast.walk(config_builder)
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "features"
            for target in node.targets
        )
        and isinstance(node.value, ast.Dict)
    )
    optional_defaults = {
        ast.unparse(key): ast.literal_eval(value)
        for key, value in zip(
            default_features.keys, default_features.values, strict=True
        )
        if ast.unparse(key)
        in {"FEATURE_SOLAR", "FEATURE_THERMODYNAMIC_WATER_HEATER", "FEATURE_BMS"}
    }
    assert optional_defaults == {
        "FEATURE_SOLAR": False,
        "FEATURE_THERMODYNAMIC_WATER_HEATER": False,
        "FEATURE_BMS": False,
    }

    coordinator_tree = ast.parse(
        (ROOT / "custom_components/broetje_heating/coordinator.py").read_text()
    )
    detect = next(
        node
        for node in ast.walk(coordinator_tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "_detect_sub_devices"
    )
    calls = [node for node in ast.walk(detect) if isinstance(node, ast.Call)]
    probe = next(
        call.lineno
        for call in calls
        if isinstance(call.func, ast.Attribute)
        and call.func.attr == "_read_registers"
        and call.args
        and ast.literal_eval(call.args[0]) == 8114
    )
    apply_config = next(
        call.lineno
        for call in calls
        if isinstance(call.func, ast.Attribute)
        and call.func.attr == "_apply_device_config"
    )
    assert apply_config > probe
    assert not any(
        isinstance(call.func, ast.Attribute)
        and call.func.attr == "_read_registers"
        and call.args
        and ast.literal_eval(call.args[0]) in {9001, 21020}
        for call in calls
    )


def test_optional_signed_decoding_and_sentinels() -> None:
    source_path = ROOT / "custom_components/broetje_heating/coordinator.py"
    tree = ast.parse(source_path.read_text())
    method = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "_process_register_value"
    )
    sentinels = next(
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.target.id == "_SENTINEL_VALUES"
    )
    sentinel_map = ast.literal_eval(sentinels)
    namespace = {
        "Any": object,
        "_LOGGER": logging.getLogger(__name__),
        "_SENTINEL_VALUES": sentinel_map,
    }
    exec(  # noqa: S102
        compile(
            ast.fix_missing_locations(ast.Module(body=[method], type_ignores=[])),
            "coordinator.py",
            "exec",
        ),
        namespace,
    )

    class Decoder:
        @staticmethod
        def _get_sentinel_values(config, data_type):
            return set(config.get("sentinel_values", sentinel_map[data_type]))

    decode = namespace["_process_register_value"]
    decoder = Decoder()
    assert decode(decoder, [0x00FF], {"data_type": "uint8", "scale": 1}) is None
    assert decode(decoder, [0x00FF], {"data_type": "enum8", "scale": 1}) is None
    assert decode(decoder, [0x00FE], {"data_type": "int8", "scale": 0.1}) == -0.2
    assert decode(decoder, [0xFFFF], {"data_type": "int8", "scale": 0.1}) is None
    assert decode(decoder, [0xFF9C], {"data_type": "int16", "scale": 0.1}) == -10.0
    assert decode(decoder, [7], {"data_type": "enum8", "scale": 1}) == 7


def test_source_bounded_bms_parameters_become_feature_gated_controls() -> None:
    module = _load_iwr_module()
    config = module.get_iwr_device_config(features={module.FEATURE_BMS: True})

    for key, bounds in {
        "manufacturer_bms_21022_raw": (0, 255, 1),
        "manufacturer_bms_21023_raw": (0, 100, 1),
    }.items():
        register = config["register_map"][key]
        assert register["writable"] is True
        assert (register["min"], register["max"], register["step"]) == bounds
        assert not any(
            sensor.get("register") == key for sensor in config["sensors"].values()
        )
    assert (
        config["numbers"]["manufacturer_bms_21022_fallback_minutes"]["register"]
        == "manufacturer_bms_21022_raw"
    )
    assert (
        config["numbers"]["manufacturer_bms_21023_fallback_power"]["register"]
        == "manufacturer_bms_21023_raw"
    )

    enum_bounds = {
        "manufacturer_bms_21020_raw": (0, 1),
        "manufacturer_bms_21021_raw": (0, 2),
        "manufacturer_bms_21025_raw": (0, 10),
        "manufacturer_bms_21026_ep014": (0, 2),
    }
    for register_key, bounds in enum_bounds.items():
        register = config["register_map"][register_key]
        assert register["writable"] is True
        assert (register["min"], register["max"]) == bounds
        assert not any(
            sensor.get("register") == register_key
            for sensor in config["sensors"].values()
        )
    assert len(config["selects"]) >= len(enum_bounds)

    # User-selected BMS bounds do not claim manufacturer validation; verify
    # the configured engineering units, raw scales, and 16-bit representation.
    temperature = config["register_map"]["manufacturer_bms_21024_raw"]
    assert temperature["data_type"] == "int16"
    assert temperature["count"] == 1
    assert temperature["scale"] == 0.01
    assert (temperature["min"], temperature["max"], temperature["step"]) == (
        0,
        99,
        0.01,
    )
    assert round(99 / temperature["scale"]) == 9900
    assert 0 <= round(99 / temperature["scale"]) <= 32767
    encode = _register_encoder()
    assert encode(round(99 / temperature["scale"]), "int16") == [9900]
    assert (
        config["numbers"]["manufacturer_bms_21024_fallback_temperature"]["register"]
        == "manufacturer_bms_21024_raw"
    )

    second_return = config["register_map"]["manufacturer_bms_21028_ap110"]
    assert second_return["data_type"] == "enum8"
    assert second_return["count"] == 1
    assert second_return["writable"] is True
    assert (second_return["min"], second_return["max"]) == (0, 1)
    second_return_select = config["selects"][
        "manufacturer_bms_21028_second_return_sensor"
    ]
    assert second_return_select["enum_map"] == "iwr_on_off"
    assert config["enum_maps"]["iwr_on_off"] == {0: "off", 1: "on"}
    assert encode(0, "enum8") == [0]
    assert encode(1, "enum8") == [1]
    assert not any(
        sensor.get("register") == "manufacturer_bms_21028_ap110"
        for sensor in config["sensors"].values()
    )

    max_boiler_power = config["register_map"]["manufacturer_bms_21030_gp017"]
    assert max_boiler_power["data_type"] == "uint16"
    assert max_boiler_power["count"] == 1
    assert max_boiler_power["scale"] == 0.1
    assert (
        max_boiler_power["min"],
        max_boiler_power["max"],
        max_boiler_power["step"],
    ) == (0, 99, 0.1)
    assert round(99 / max_boiler_power["scale"]) == 990
    assert 0 <= round(99 / max_boiler_power["scale"]) <= 65535
    assert encode(round(99 / max_boiler_power["scale"]), "uint16") == [990]
    assert (
        config["numbers"]["manufacturer_bms_21030_max_boiler_power"]["register"]
        == "manufacturer_bms_21030_gp017"
    )

    # Entries with no bounded engineering range remain sensors, and the
    # optional BMS group stays hidden until the user selects it.
    assert "manufacturer_bms_21024_raw" not in config["sensors"]
    assert "manufacturer_bms_21028_ap110" not in config["sensors"]
    assert "manufacturer_bms_21030_gp017" not in config["sensors"]
    disabled = module.get_iwr_device_config(features={module.FEATURE_BMS: False})
    assert "manufacturer_bms_21022_raw" not in disabled["register_map"]
    assert not any(key.startswith("manufacturer_bms_") for key in disabled["numbers"])
    assert not any(key.startswith("manufacturer_bms_") for key in disabled["selects"])

    no_hk2 = module.get_iwr_device_config(zones=[3])
    assert not any(key.startswith("zone2_") for key in no_hk2["numbers"])
    assert not any(
        no_hk2["register_map"].get(f"zone2_{suffix}", {}).get("writable")
        for suffix in (
            "fixed_flow_setpoint",
            "heating_curve_gradient",
            "heating_curve_footpoint",
        )
    )

    for locale in ("en", "de"):
        translations = json.loads(
            (
                ROOT / f"custom_components/broetje_heating/translations/{locale}.json"
            ).read_text()
        )["entity"]
        assert {
            "bms_fallback_minutes",
            "bms_fallback_power",
            "bms_fallback_temperature",
            "bms_max_boiler_power",
        } <= translations["number"].keys()
        assert {
            "bms_fallback_mode",
            "bms_fallback_strategy",
            "bms_fallback_demand_type",
            "bms_ten_volt_input_mode",
            "bms_second_return_sensor",
        } <= translations["select"].keys()


def test_hk3_writable_registers_expose_expected_sensor_aliases() -> None:
    module = _load_iwr_module()
    config = module.get_iwr_device_config(zones=[2, 3])
    suffixes = (
        "fixed_flow_setpoint",
        "heating_curve_gradient",
        "heating_curve_footpoint",
    )
    for suffix in suffixes:
        sensor_key = f"zone3_{suffix}"
        register_key = sensor_key
        if suffix == "heating_curve_gradient":
            # Register 1698 must have exactly one entity: the writable number.
            assert sensor_key not in config["sensors"]
        else:
            assert sensor_key in config["sensors"]
            assert config["sensors"][sensor_key]["register"] == register_key
        assert config["register_map"][register_key]["writable"] is True
        assert sensor_key in config["numbers"]
        assert config["numbers"][sensor_key]["register"] == register_key

        # HK2 has matching writable numbers with copied manufacturer-backed
        # bounds, regardless of whether local HA had disabled its sensors.
        hk2_key = f"zone2_{suffix}"
        assert hk2_key in config["numbers"]
        hk2_register = config["register_map"][hk2_key]
        hk3_register = config["register_map"][register_key]
        assert hk2_register["writable"] is True
        assert (hk2_register["min"], hk2_register["max"], hk2_register["step"]) == (
            hk3_register["min"],
            hk3_register["max"],
            hk3_register["step"],
        )
        if suffix == "heating_curve_gradient":
            assert hk2_key not in config["sensors"]
        else:
            assert hk2_key in config["sensors"]

    base = (ROOT / "custom_components/broetje_heating/entity.py").read_text()
    sensor = (ROOT / "custom_components/broetje_heating/sensor.py").read_text()
    assert "writable_as_config: bool = True" in base
    assert "writable_as_config=False" in sensor
