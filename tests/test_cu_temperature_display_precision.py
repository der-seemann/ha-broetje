"""CU return temperature keeps 0.01 C decoding but displays like flow temp."""

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SENSOR_SOURCE = ROOT / "custom_components/broetje_heating/sensor.py"
IWR_SOURCE = ROOT / "custom_components/broetje_heating/devices/iwr.py"


def _temperature_rounding_precision() -> int:
    tree = ast.parse(SENSOR_SOURCE.read_text(encoding="utf-8"))
    sensor_class = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "BroetjeSensor"
    )
    method = next(
        node
        for node in sensor_class.body
        if isinstance(node, ast.FunctionDef) and node.name == "native_value"
    )
    branch = next(
        node
        for node in ast.walk(method)
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Compare)
        and isinstance(node.test.left, ast.Attribute)
        and node.test.left.attr == "_attr_device_class"
        and node.test.comparators
        and isinstance(node.test.comparators[0], ast.Attribute)
        and node.test.comparators[0].attr == "TEMPERATURE"
    )
    returned = next(node for node in branch.body if isinstance(node, ast.Return))
    assert isinstance(returned.value, ast.Call)
    assert isinstance(returned.value.func, ast.Name)
    assert returned.value.func.id == "round"
    return ast.literal_eval(returned.value.args[1])


def _cu_return_scale() -> float:
    tree = ast.parse(IWR_SOURCE.read_text(encoding="utf-8"))
    scale_constant = next(
        node.value
        for node in tree.body
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.target.id == "IWR_SCALE_TEMP"
    )
    register_map = next(
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.AnnAssign)
        and any(
            isinstance(target, ast.Name) and target.id == "_IWR_STATIC_REGISTER_MAP"
            for target in (node.target,)
        )
    )
    assert isinstance(register_map, ast.Dict)
    for key, value in zip(register_map.keys, register_map.values, strict=True):
        if ast.literal_eval(key) == "cu_return_temperature":
            assert isinstance(value, ast.Dict)
            for field, field_value in zip(value.keys, value.values, strict=True):
                if ast.literal_eval(field) == "scale":
                    if (
                        isinstance(field_value, ast.Name)
                        and field_value.id == "IWR_SCALE_TEMP"
                    ):
                        return ast.literal_eval(scale_constant)
                    return ast.literal_eval(field_value)
    raise AssertionError("CU return temperature is missing from the IWR map")


class CuTemperatureDisplayPrecisionTest(unittest.TestCase):
    def test_return_and_flow_display_one_decimal_with_centidegree_scale(self) -> None:
        display_precision = _temperature_rounding_precision()
        self.assertEqual(_cu_return_scale(), 0.01)
        self.assertEqual(round(31.26, display_precision), 31.3)


if __name__ == "__main__":
    unittest.main()
