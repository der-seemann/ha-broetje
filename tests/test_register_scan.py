"""Exercise the bounded FC03/FC04 raw-register scanner without a device."""

from __future__ import annotations

import asyncio
import csv
import importlib.util
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_scanner(monkeypatch):
    package_name = "broetje_register_scan_test"
    package = types.ModuleType(package_name)
    package.__path__ = [str(ROOT / "custom_components/broetje_heating")]
    monkeypatch.setitem(sys.modules, package_name, package)
    path = ROOT / "custom_components/broetje_heating/register_scan.py"
    spec = importlib.util.spec_from_file_location(f"{package_name}.register_scan", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    module.__package__ = package_name
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


class _FakeHass:
    def __init__(self, config_dir: Path) -> None:
        self.config = types.SimpleNamespace(config_dir=str(config_dir))

    def async_create_background_task(self, coro, name):
        return asyncio.create_task(coro, name=name)

    async def async_add_executor_job(self, target, *args):
        return await asyncio.to_thread(target, *args)


def _error(code: int) -> dict[str, object]:
    return {
        "status": "read_error",
        "error_kind": "modbus_exception_response",
        "exception_code": code,
        "exception_name": {1: "illegal_function", 2: "illegal_data_address"}.get(
            code, "illegal_data_value"
        ),
    }


def test_scan_bisects_only_illegal_address_and_preserves_zero_and_ffff(
    monkeypatch, tmp_path
) -> None:
    module = _load_scanner(monkeypatch)
    hass = _FakeHass(tmp_path)
    values_by_address = {0: 0x0000, 1: 0xFFFF, 3: 0x1234}
    reads = []

    async def reader(address, count, register_type):
        reads.append((address, count, register_type))
        if register_type == "input":
            return None, _error(1)
        if address <= 2 < address + count:
            return None, _error(2)
        return [
            values_by_address.get(value, value)
            for value in range(address, address + count)
        ], None

    job = module.RegisterScanJob(hass, "entry/with unsafe chars", reader)

    async def run_scan():
        assert job.start(0, 5, ["holding", "input"])
        await job._task

    asyncio.run(run_scan())

    status = job.status()
    assert status["state"] == "completed"
    assert status["successful_registers"] == 5
    assert status["unsupported_registers"] == 7
    assert status["processed_registers"] == 12
    assert any(
        (address, count, kind) == (0, 6, "holding") for address, count, kind in reads
    )
    assert (2, 1, "holding") in reads
    assert all(count <= 125 for _, count, _ in reads)

    result_path = Path(status["result_file"])
    assert result_path.is_file()
    assert tmp_path in result_path.parents
    assert "www" not in result_path.parts
    with result_path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    values = {(row["register_type"], row["address"]): row for row in rows}
    assert values[("holding", "0")]["raw_value_hex"] == "0x0000"
    assert values[("holding", "1")]["raw_value_hex"] == "0xFFFF"
    assert values[("holding", "2")]["result_status"] == "illegal_data_address"
    assert values[("input", "0")]["result_status"] == "function_unsupported"
    assert sum(1 for row in rows if row["result_status"] == "scan_completed") == 1


def test_transport_retries_end_as_incomplete_not_unsupported(
    monkeypatch, tmp_path
) -> None:
    module = _load_scanner(monkeypatch)
    monkeypatch.setattr(module, "TRANSPORT_RETRY_DELAYS", (0.0, 0.0))
    hass = _FakeHass(tmp_path)
    calls = 0

    async def reader(address, count, register_type):
        nonlocal calls
        calls += 1
        return None, {"error_kind": "modbus_exception", "message": "timeout"}

    job = module.RegisterScanJob(hass, "entry", reader)

    async def run_scan():
        assert job.start(22, 23, ["holding"])
        await job._task

    asyncio.run(run_scan())

    status = job.status()
    assert status["state"] == "incomplete"
    assert status["request_count"] == 3
    assert status["processed_registers"] == 0
    assert status["unsupported_registers"] == 0
    with Path(status["result_file"]).open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert any(row["result_status"] == "transport_error_incomplete" for row in rows)
    assert rows[-1]["result_status"] == "scan_incomplete"


def test_gateway_path_exception_retries_then_keeps_read_value(
    monkeypatch, tmp_path
) -> None:
    module = _load_scanner(monkeypatch)
    monkeypatch.setattr(module, "TRANSPORT_RETRY_DELAYS", (0.0, 0.0))
    hass = _FakeHass(tmp_path)
    calls = 0

    async def reader(address, count, register_type):
        nonlocal calls
        calls += 1
        if calls == 1:
            return None, _error(10)
        return [0x1234], None

    job = module.RegisterScanJob(hass, "entry", reader)

    async def run_scan():
        assert job.start(127, 127, ["holding"])
        await job._task

    asyncio.run(run_scan())

    status = job.status()
    assert status["state"] == "completed"
    assert status["request_count"] == 2
    assert status["successful_registers"] == 1
    with Path(status["result_file"]).open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[1]["result_status"] == "read"
    assert rows[1]["raw_value_hex"] == "0x1234"


def test_scan_repeats_selected_passes_and_labels_csv_rows(
    monkeypatch, tmp_path
) -> None:
    module = _load_scanner(monkeypatch)
    hass = _FakeHass(tmp_path)
    reads = []

    async def reader(address, count, register_type):
        reads.append((address, register_type))
        return [
            value + (register_type == "input")
            for value in range(address, address + count)
        ], None

    job = module.RegisterScanJob(hass, "entry", reader)

    async def run_scan():
        assert job.start(10, 11, ["holding", "input"], 1000, passes=2)
        await job._task

    asyncio.run(run_scan())
    status = job.status()
    assert status["state"] == "completed"
    assert status["passes"] == 2
    assert status["current_pass"] == 2
    assert status["total_registers"] == 8
    assert status["processed_registers"] == 8
    assert reads == [(10, "holding"), (10, "input"), (10, "holding"), (10, "input")]

    with Path(status["result_file"]).open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    data_rows = [row for row in rows if row["result_status"] == "read"]
    assert [row["pass_number"] for row in data_rows] == [
        "1",
        "1",
        "1",
        "1",
        "2",
        "2",
        "2",
        "2",
    ]
    assert sum(1 for row in rows if row["result_status"] == "scan_completed") == 1


def test_scan_pass_count_defaults_to_one_and_is_bounded(monkeypatch) -> None:
    module = _load_scanner(monkeypatch)
    assert module.validate_scan_passes() == 1
    assert module.validate_scan_passes(2) == 2
    for passes in (0, 11, True, 1.5):
        try:
            module.validate_scan_passes(passes)
        except ValueError:
            continue
        raise AssertionError(f"Invalid pass count accepted: {passes}")


def test_gateway_path_exception_11_retries_then_keeps_read_value(
    monkeypatch, tmp_path
) -> None:
    module = _load_scanner(monkeypatch)
    monkeypatch.setattr(module, "TRANSPORT_RETRY_DELAYS", (0.0, 0.0))
    hass = _FakeHass(tmp_path)
    calls = 0

    async def reader(address, count, register_type):
        nonlocal calls
        calls += 1
        if calls == 1:
            return None, {
                "exception_code": 11,
                "exception_name": "gateway_target_failed",
            }
        return [0x4321], None

    job = module.RegisterScanJob(hass, "entry", reader)

    async def run_scan():
        assert job.start(128, 128, ["holding"])
        await job._task

    asyncio.run(run_scan())

    assert job.status()["state"] == "completed"
    assert job.status()["request_count"] == 2
    with Path(job.status()["result_file"]).open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[1]["result_status"] == "read"
    assert rows[1]["raw_value_hex"] == "0x4321"


def test_persistent_single_register_modbus_exception_is_recorded_and_scan_continues(
    monkeypatch, tmp_path
) -> None:
    module = _load_scanner(monkeypatch)
    monkeypatch.setattr(module, "TRANSPORT_RETRY_DELAYS", (0.0, 0.0))
    hass = _FakeHass(tmp_path)
    calls_by_address = {}

    async def reader(address, count, register_type):
        if address <= 2 < address + count:
            if count == 1:
                calls_by_address[address] = calls_by_address.get(address, 0) + 1
                if address == 2:
                    return None, _error(3)
            else:
                return None, _error(3)
        return list(range(address, address + count)), None

    job = module.RegisterScanJob(hass, "entry", reader)

    async def run_scan():
        assert job.start(0, 5, ["holding"])
        await job._task

    asyncio.run(run_scan())

    status = job.status()
    assert status["state"] == "completed"
    assert status["processed_registers"] == 6
    assert status["successful_registers"] == 5
    assert status["modbus_exception_registers"] == 1
    with Path(status["result_file"]).open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    values = {(row["register_type"], row["address"]): row for row in rows}
    assert values[("holding", "2")]["result_status"] == "modbus_exception"
    assert values[("holding", "3")]["result_status"] == "read"


def test_scan_request_accepts_end_of_modbus_address_space_and_rejects_bad_ranges(
    monkeypatch,
) -> None:
    module = _load_scanner(monkeypatch)
    assert module.validate_scan_request(65535, 65535, ["input"]) == (
        65535,
        65535,
        ("input",),
        module.DEFAULT_SCAN_REQUEST_BUDGET,
    )
    for args in ((1, 0, ["holding"]), (0, 65536, ["holding"]), (0, 1, [])):
        try:
            module.validate_scan_request(*args)
        except ValueError:
            continue
        raise AssertionError(f"Invalid scan request accepted: {args}")
    assert module.validate_scan_request(0, 100, ["holding"], 1000)[3] == 1000


def test_cancel_stops_the_background_job_and_keeps_partial_csv(
    monkeypatch, tmp_path
) -> None:
    module = _load_scanner(monkeypatch)
    hass = _FakeHass(tmp_path)
    started = asyncio.Event()

    async def reader(address, count, register_type):
        started.set()
        await asyncio.Event().wait()
        return None, None

    job = module.RegisterScanJob(hass, "entry", reader)

    async def run_scan():
        assert job.start(10, 20, ["holding"])
        await asyncio.wait_for(started.wait(), timeout=1)
        await job.cancel()

    asyncio.run(run_scan())
    status = job.status()
    assert status["state"] == "cancelled"
    result_path = Path(status["result_file"])
    assert result_path.is_file()
    with result_path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[-1]["result_status"] == "scan_cancelled"
