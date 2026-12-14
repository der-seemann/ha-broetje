"""Bounded, read-only register scanner for the Brötje IWR / GTW-08."""

from __future__ import annotations

import asyncio
import csv
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .const import REG_HOLDING, REG_INPUT

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

MAX_REGISTER_ADDRESS = 0xFFFF
MAX_READ_COUNT = 125
MAX_SCAN_REQUESTS = 300_000
DEFAULT_SCAN_REQUEST_BUDGET = MAX_SCAN_REQUESTS
MAX_SCAN_DURATION_SECONDS = 24 * 60 * 60
TRANSPORT_RETRIES = 2
TRANSPORT_RETRY_DELAYS = (1.0, 3.0)
MAX_SCAN_PASSES = 10
# Gateway-path and illegal-value replies can be transient on a busy GTW-08.
# Retry them with the same bounded backoff as transport errors, while keeping
# illegal-function/address replies on their dedicated classification path.
RETRYABLE_EXCEPTION_CODES = {3, 10, 11}
CSV_FIELDS = (
    "timestamp_utc",
    "pass_number",
    "register_type",
    "address",
    "count",
    "range_end",
    "raw_value_hex",
    "raw_value_decimal",
    "result_status",
    "exception_code",
    "detail",
)

ReadRegistersForScan = Callable[
    [int, int, str], Awaitable[tuple[list[int] | None, dict[str, Any] | None]]
]


def validate_scan_request(
    start_address: int,
    end_address: int,
    register_types: list[str] | tuple[str, ...],
    request_budget: int = DEFAULT_SCAN_REQUEST_BUDGET,
) -> tuple[int, int, tuple[str, ...], int]:
    """Validate and normalize a scan request."""
    if (
        not isinstance(start_address, int)
        or not 0 <= start_address <= MAX_REGISTER_ADDRESS
    ):
        raise ValueError("start address must be in 0..65535")
    if not isinstance(end_address, int) or not 0 <= end_address <= MAX_REGISTER_ADDRESS:
        raise ValueError("end address must be in 0..65535")
    if end_address < start_address:
        raise ValueError("end address must be at least the start address")

    normalized = tuple(dict.fromkeys(register_types))
    if not normalized or any(
        item not in {REG_HOLDING, REG_INPUT} for item in normalized
    ):
        raise ValueError("select holding registers, input registers, or both")
    if (
        not isinstance(request_budget, int)
        or not 1_000 <= request_budget <= MAX_SCAN_REQUESTS
    ):
        raise ValueError(f"request budget must be in 1000..{MAX_SCAN_REQUESTS}")
    return start_address, end_address, normalized, request_budget


def validate_scan_passes(passes: int = 1) -> int:
    """Validate the requested number of complete repetitions."""
    if (
        not isinstance(passes, int)
        or isinstance(passes, bool)
        or not 1 <= passes <= MAX_SCAN_PASSES
    ):
        raise ValueError(f"passes must be in 1..{MAX_SCAN_PASSES}")
    return passes


def _exception_code(detail: dict[str, Any] | None) -> int | None:
    if detail is None:
        return None
    code = detail.get("exception_code")
    return code if isinstance(code, int) else None


def _is_transport_error(detail: dict[str, Any] | None) -> bool:
    """Only server exception replies are address/function outcomes."""
    return detail is None or _exception_code(detail) is None


def _safe_result_directory(config_dir: str) -> Path:
    """Return the non-web-exposed result directory under HA's config root."""
    root = Path(config_dir).resolve()
    directory = (root / "broetje_heating" / "register_scans").resolve()
    if root not in directory.parents:
        raise ValueError(
            "scan result directory must stay inside the HA config directory"
        )
    return directory


def _create_csv(path: Path) -> Any:
    """Create a private-mode CSV file and return its text handle."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        path.parent.chmod(0o700)
    except OSError:
        _LOGGER.debug("Could not set scan directory mode", exc_info=True)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    file_handle = os.fdopen(fd, "w", encoding="utf-8", newline="")
    csv.DictWriter(file_handle, fieldnames=CSV_FIELDS).writeheader()
    file_handle.flush()
    return file_handle


def _append_rows(file_handle: Any, rows: list[dict[str, Any]]) -> None:
    writer = csv.DictWriter(file_handle, fieldnames=CSV_FIELDS)
    writer.writerows(rows)
    file_handle.flush()


class RegisterScanJob:
    """Run one bounded GTW-08 scan using the coordinator's serialized reader."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        reader: ReadRegistersForScan,
    ) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._reader = reader
        self._task: asyncio.Task[None] | None = None
        self._status: dict[str, Any] = {"state": "idle"}

    def status(self) -> dict[str, Any]:
        """Return a detached status snapshot suitable for the Options Flow."""
        return dict(self._status)

    def start(
        self,
        start_address: int,
        end_address: int,
        register_types: list[str] | tuple[str, ...],
        request_budget: int = DEFAULT_SCAN_REQUEST_BUDGET,
        passes: int = 1,
    ) -> bool:
        """Start a scan if no previous scan is still running."""
        start_address, end_address, register_types, request_budget = (
            validate_scan_request(
                start_address, end_address, register_types, request_budget
            )
        )
        passes = validate_scan_passes(passes)
        if self._task is not None and not self._task.done():
            return False

        started = datetime.now(UTC)
        stamp = started.strftime("%Y%m%dT%H%M%SZ")
        safe_entry = re.sub(r"[^A-Za-z0-9_-]", "_", self._entry_id)[:64]
        result_dir = _safe_result_directory(self._hass.config.config_dir)
        result_path = result_dir / f"{safe_entry}-{stamp}.csv"
        self._status = {
            "state": "starting",
            "start_address": start_address,
            "end_address": end_address,
            "register_types": list(register_types),
            "request_budget": request_budget,
            "passes": passes,
            "current_pass": 0,
            "total_registers": (end_address - start_address + 1)
            * len(register_types)
            * passes,
            "processed_registers": 0,
            "successful_registers": 0,
            "unsupported_registers": 0,
            "modbus_exception_registers": 0,
            "request_count": 0,
            "current_register_type": None,
            "current_address": start_address,
            "started_at": started.isoformat(),
            "result_file": str(result_path),
            "last_error": None,
        }
        self._task = self._hass.async_create_background_task(
            self._async_run(result_path),
            f"Brötje GTW-08 register scan {safe_entry}",
        )
        return True

    async def cancel(self) -> None:
        """Cancel the active scan and wait until it releases the coordinator."""
        task = self._task
        if task is None or task.done():
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if self._status.get("state") in {"starting", "running"}:
            self._status["state"] = "cancelled"
            self._status["finished_at"] = datetime.now(UTC).isoformat()

    async def _async_run(self, result_path: Path) -> None:
        file_handle = None
        started_monotonic = time.monotonic()
        try:
            file_handle = await self._hass.async_add_executor_job(
                _create_csv, result_path
            )
            await self._hass.async_add_executor_job(
                _append_rows,
                file_handle,
                [
                    {
                        "timestamp_utc": datetime.now(UTC).isoformat(),
                        "register_type": "metadata",
                        "address": self._status["start_address"],
                        "count": self._status["total_registers"],
                        "range_end": self._status["end_address"],
                        "result_status": "scan_started",
                        "detail": "Raw Modbus register words; 0x0000 and 0xFFFF are retained as read.",
                    }
                ],
            )
            self._status["state"] = "running"

            for pass_number in range(1, self._status["passes"] + 1):
                self._status["current_pass"] = pass_number
                for register_type in self._status["register_types"]:
                    self._status["current_register_type"] = register_type
                    self._status["current_address"] = self._status["start_address"]
                    outcome = await self._async_scan_pass(
                        file_handle,
                        register_type,
                        self._status["start_address"],
                        self._status["end_address"],
                        started_monotonic,
                    )
                    if outcome == "incomplete":
                        self._status["state"] = "incomplete"
                        break
                if self._status["state"] == "incomplete":
                    break
            else:
                self._status["state"] = "completed"
        except asyncio.CancelledError:
            self._status["state"] = "cancelled"
            raise
        except (_IncompleteScan, _ScanLimitReached) as err:
            self._status["state"] = "incomplete"
            self._status["last_error"] = str(err)
        except Exception as err:
            _LOGGER.exception("GTW-08 register scan failed")
            self._status["state"] = "failed"
            self._status["last_error"] = f"{type(err).__name__}: {err}"
        finally:
            self._status["finished_at"] = datetime.now(UTC).isoformat()
            if file_handle is not None:
                final_row = {
                    "timestamp_utc": datetime.now(UTC).isoformat(),
                    "register_type": "metadata",
                    "address": self._status.get("current_address"),
                    "count": self._status.get("processed_registers", 0),
                    "range_end": self._status.get("end_address"),
                    "result_status": f"scan_{self._status['state']}",
                    "detail": self._status.get("last_error") or "",
                }
                try:
                    await self._hass.async_add_executor_job(
                        _append_rows, file_handle, [final_row]
                    )
                except Exception:
                    _LOGGER.exception("Could not finalize GTW-08 scan result")
                try:
                    await self._hass.async_add_executor_job(file_handle.close)
                except Exception:
                    _LOGGER.debug("Could not close GTW-08 scan result", exc_info=True)
            self._task = None

    async def _async_scan_pass(
        self,
        file_handle: Any,
        register_type: str,
        start_address: int,
        end_address: int,
        started_monotonic: float,
    ) -> str:
        address = start_address
        while address <= end_address:
            self._check_bounds(started_monotonic)
            count = min(MAX_READ_COUNT, end_address - address + 1)
            self._status["current_address"] = address
            result = await self._async_read_block_with_retry(
                address, count, register_type
            )
            values, detail = result
            if values is not None:
                rows = [
                    self._row(
                        register_type,
                        address + offset,
                        result_status="read",
                        raw_value=value,
                    )
                    for offset, value in enumerate(values)
                ]
                await self._async_write_rows(file_handle, rows)
                self._status["successful_registers"] += len(values)
                self._status["processed_registers"] += len(values)
                address += len(values)
                continue

            exception_code = _exception_code(detail)
            if exception_code == 1:  # Illegal Function: this FC is not supported.
                await self._async_write_rows(
                    file_handle,
                    [
                        self._row(
                            register_type,
                            address,
                            count=count,
                            result_status="function_unsupported",
                            detail=detail,
                        )
                    ],
                )
                remaining = end_address - address + 1
                self._status["processed_registers"] += remaining
                self._status["unsupported_registers"] += remaining
                self._status["function_status"] = {
                    **self._status.get("function_status", {}),
                    register_type: "unsupported",
                }
                return "complete"

            if exception_code == 2:  # Illegal Data Address: bisect the failed block.
                await self._async_split_address_error(
                    file_handle,
                    register_type,
                    address,
                    count,
                    started_monotonic,
                    detail,
                )
                if self._status.get("last_error"):
                    return "incomplete"
                address += count
                continue

            if exception_code == 3 and count > 1:
                # Illegal Data Value may be limited to a word inside a larger
                # block. Localize it without treating the exception as absence.
                await self._async_split_address_error(
                    file_handle,
                    register_type,
                    address,
                    count,
                    started_monotonic,
                    detail,
                )
                if self._status.get("last_error"):
                    return "incomplete"
                address += count
                continue

            if _is_transport_error(detail):
                await self._async_write_rows(
                    file_handle,
                    [
                        self._row(
                            register_type,
                            address,
                            count=count,
                            result_status="transport_error_incomplete",
                            detail=detail,
                        )
                    ],
                )
                self._status["last_error"] = (
                    f"Transport/read failure at {register_type} {address}..{address + count - 1}; "
                    "scan stopped with an incomplete result."
                )
                return "incomplete"

            # A single-word Modbus exception is a completed observation of that
            # address, not proof that the register is absent. Preserve the
            # exception and continue. A gateway-path failure for a whole block
            # remains incomplete because no individual word was isolated.
            if count == 1:
                await self._async_write_rows(
                    file_handle,
                    [
                        self._row(
                            register_type,
                            address,
                            result_status="modbus_exception",
                            detail=detail,
                        )
                    ],
                )
                self._status["modbus_exception_registers"] += 1
                self._status["processed_registers"] += 1
                address += 1
                continue

            await self._async_write_rows(
                file_handle,
                [
                    self._row(
                        register_type,
                        address,
                        count=count,
                        result_status="modbus_exception",
                        detail=detail,
                    )
                ],
            )
            self._status["last_error"] = (
                f"Modbus exception at {register_type} {address}..{address + count - 1}; "
                "scan stopped with an incomplete result."
            )
            return "incomplete"

        return "complete"

    async def _async_split_address_error(
        self,
        file_handle: Any,
        register_type: str,
        address: int,
        count: int,
        started_monotonic: float,
        prior_detail: dict[str, Any] | None = None,
    ) -> None:
        self._check_bounds(started_monotonic)
        self._status["current_address"] = address
        if prior_detail is None:
            values, detail = await self._async_read_block_with_retry(
                address, count, register_type
            )
        else:
            values, detail = None, prior_detail
        if values is not None:
            await self._async_write_rows(
                file_handle,
                [
                    self._row(
                        register_type,
                        address + offset,
                        result_status="read",
                        raw_value=value,
                    )
                    for offset, value in enumerate(values)
                ],
            )
            self._status["successful_registers"] += len(values)
            self._status["processed_registers"] += len(values)
            return

        exception_code = _exception_code(detail)
        if exception_code in {2, 3} and count > 1:
            left_count = count // 2
            await self._async_split_address_error(
                file_handle,
                register_type,
                address,
                left_count,
                started_monotonic,
            )
            await self._async_split_address_error(
                file_handle,
                register_type,
                address + left_count,
                count - left_count,
                started_monotonic,
            )
            return

        if exception_code == 1:
            result_status = "function_unsupported"
            self._status["unsupported_registers"] += count
            self._status["function_status"] = {
                **self._status.get("function_status", {}),
                register_type: "unsupported",
            }
        elif exception_code == 2 and count == 1:
            result_status = "illegal_data_address"
            self._status["unsupported_registers"] += 1
        elif _is_transport_error(detail):
            result_status = "transport_error_incomplete"
            self._status["last_error"] = (
                f"Transport/read failure at {register_type} {address}; "
                "scan stopped with an incomplete result."
            )
            await self._async_write_rows(
                file_handle,
                [
                    self._row(
                        register_type,
                        address,
                        result_status=result_status,
                        detail=detail,
                    )
                ],
            )
            raise _IncompleteScan
        else:
            result_status = "modbus_exception"
            self._status["modbus_exception_registers"] += count

        await self._async_write_rows(
            file_handle,
            [
                self._row(
                    register_type,
                    address,
                    count=count,
                    result_status=result_status,
                    detail=detail,
                )
            ],
        )
        self._status["processed_registers"] += count

    async def _async_read_block_with_retry(
        self, address: int, count: int, register_type: str
    ) -> tuple[list[int] | None, dict[str, Any] | None]:
        for attempt in range(TRANSPORT_RETRIES + 1):
            if self._status["request_count"] >= self._status["request_budget"]:
                raise _ScanLimitReached("configured Modbus request budget reached")
            if self._status["request_count"] >= MAX_SCAN_REQUESTS:
                raise _ScanLimitReached("absolute scan request limit reached")
            self._status["request_count"] += 1
            try:
                values, detail = await self._reader(address, count, register_type)
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 - classify transport failures
                values = None
                detail = {
                    "error_kind": "transport_error",
                    "message": f"{type(err).__name__}: {err}",
                }
            if values is not None:
                if len(values) != count:
                    return None, {
                        "error_kind": "transport_error",
                        "message": f"Expected {count} words, received {len(values)}",
                    }
                return values, None
            exception_code = _exception_code(detail)
            retryable = _is_transport_error(detail) or exception_code in (
                RETRYABLE_EXCEPTION_CODES
            )
            if not retryable or attempt >= TRANSPORT_RETRIES:
                return None, detail
            await asyncio.sleep(TRANSPORT_RETRY_DELAYS[attempt])
        return None, {"error_kind": "transport_error", "message": "retry limit"}

    async def _async_write_rows(
        self, file_handle: Any, rows: list[dict[str, Any]]
    ) -> None:
        await self._hass.async_add_executor_job(_append_rows, file_handle, rows)

    def _row(
        self,
        register_type: str,
        address: int,
        *,
        count: int = 1,
        result_status: str,
        raw_value: int | None = None,
        detail: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "timestamp_utc": datetime.now(UTC).isoformat(),
            "pass_number": self._status.get("current_pass", 0),
            "register_type": register_type,
            "address": address,
            "count": count,
            "range_end": address + count - 1,
            "raw_value_hex": f"0x{raw_value:04X}" if raw_value is not None else "",
            "raw_value_decimal": raw_value if raw_value is not None else "",
            "result_status": result_status,
            "exception_code": _exception_code(detail),
            "detail": (
                detail.get("message")
                or detail.get("exception_name")
                or detail.get("response")
                or ""
                if detail
                else ""
            ),
        }

    def _check_bounds(self, started_monotonic: float) -> None:
        if self._status["request_count"] >= self._status["request_budget"]:
            raise _ScanLimitReached("configured Modbus request budget reached")
        if self._status["request_count"] >= MAX_SCAN_REQUESTS:
            raise _ScanLimitReached("absolute scan request limit reached")
        if time.monotonic() - started_monotonic >= MAX_SCAN_DURATION_SECONDS:
            raise _ScanLimitReached("scan duration limit reached")


class _IncompleteScan(Exception):
    """Stop scanning while preserving an incomplete result file."""


class _ScanLimitReached(Exception):
    """Stop a scan at its hard request or wall-clock bound."""
