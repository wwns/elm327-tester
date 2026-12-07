from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
import threading
import time
from typing import Callable, Iterable, Protocol

ELM_VERSIONS: tuple[str, ...] = (
    "v1.0",
    "v1.1",
    "v1.2",
    "v1.3",
    "v1.3a",
    "v1.4",
    "v1.4b",
    "v2.0",
    "v2.1",
    "v2.2",
    "v2.3",
)

VERSION_RANK: dict[str, int] = {ver: idx for idx, ver in enumerate(ELM_VERSIONS)}

AUTO_BAUD_RATES: tuple[int, ...] = (38400, 115200, 9600, 57600, 230400, 500000)

ERROR_TOKENS: frozenset[str] = frozenset(
    {
        "?",
        "ERROR",
        "UNABLE TO CONNECT",
        "BUS INIT: ERROR",
        "BUS INIT: ...ERROR",
        "NO DATA",
        "BUFFER FULL",
        "BUS ERROR",
        "CAN ERROR",
        "DATA ERROR",
        "RX ERROR",
        "STOPPED",
        "ACT ALERT",
        "LP ALERT",
        "LV RESET",
    }
)


@dataclass(frozen=True)
class CommandSpec:
    """Definition of a single safe ELM327 AT diagnostic command."""

    command: str
    category: str
    version: str
    validator: str = "ok"
    restore_after: tuple[str, ...] = ()
    required_for_version: bool = True


@dataclass(frozen=True)
class CommandResult:
    """Outcome of executing and validating a single AT command."""

    category: str
    command: str
    version: str
    raw_response: str
    clean_response: str
    supported: bool
    reason: str
    required_for_version: bool = True


@dataclass(frozen=True)
class AdapterAnalysis:
    """Classification summary derived from ATI output and command results."""

    declared_raw: str
    declared_version: str | None
    detected_version: str | None
    authenticity_status: str
    authenticity_label: str
    authenticity_reason: str
    badge_tone: str
    total_commands: int
    supported_count: int
    unsupported_count: int
    coverage_percent: float
    version_breakdown: dict[str, tuple[int, int]] = field(default_factory=dict)


@dataclass(frozen=True)
class TestRunSummary:
    """Complete result of a diagnostic run against an adapter."""

    port: str
    baud_rate: int
    auto_baud: bool
    elapsed_seconds: float
    cancelled: bool
    analysis: AdapterAnalysis
    results: tuple[CommandResult, ...]


class SerialLike(Protocol):
    """Minimal serial port interface used by the diagnostic runner."""

    timeout: float | None

    def write(self, data: bytes) -> int | None: ...
    def read_until(self, expected: bytes = b">", size: int | None = None) -> bytes: ...
    def reset_input_buffer(self) -> None: ...
    def reset_output_buffer(self) -> None: ...
    def close(self) -> None: ...


COMMAND_SPECS: tuple[CommandSpec, ...] = (
    # Adapter ELM327
    CommandSpec("ATI", "Adapter ELM327", "v1.0", validator="version"),
    CommandSpec("ATRV", "Adapter ELM327", "v1.0", validator="voltage"),
    CommandSpec("AT@1", "Adapter ELM327", "v1.0", validator="non_empty"),
    CommandSpec(
        "AT@2",
        "Adapter ELM327",
        "v1.3",
        validator="device_id",
        required_for_version=False,
    ),
    # Ogólne
    CommandSpec("ATE0", "Ogólne", "v1.0", validator="ok"),
    CommandSpec("ATE1", "Ogólne", "v1.0", validator="ok", restore_after=("ATE0",)),
    CommandSpec("ATL0", "Ogólne", "v1.0", validator="ok"),
    CommandSpec("ATL1", "Ogólne", "v1.0", validator="ok", restore_after=("ATL0",)),
    CommandSpec("ATM0", "Ogólne", "v1.0", validator="ok"),
    CommandSpec("ATM1", "Ogólne", "v1.0", validator="ok"),
    CommandSpec("ATPPS", "Ogólne", "v1.1", validator="pps"),
    CommandSpec("ATFE", "Ogólne", "v1.3a", validator="ok"),
    CommandSpec("ATRD", "Ogólne", "v1.4", validator="hex_byte"),
    CommandSpec("ATAMC", "Ogólne", "v2.0", validator="hex_byte"),
    CommandSpec("ATAMT 01", "Ogólne", "v2.0", validator="ok"),
    # Wejścia adaptera
    CommandSpec("ATIGN", "Wejścia adaptera", "v1.4", validator="ign"),
    # OBD — ogólne
    CommandSpec("ATAL", "OBD — ogólne", "v1.0", validator="ok"),
    CommandSpec("ATBD", "OBD — ogólne", "v1.0", validator="hex_dump"),
    CommandSpec("ATDP", "OBD — ogólne", "v1.0", validator="protocol"),
    CommandSpec("ATDPN", "OBD — ogólne", "v1.0", validator="protocol_num"),
    CommandSpec("ATH0", "OBD — ogólne", "v1.0", validator="ok"),
    CommandSpec("ATH1", "OBD — ogólne", "v1.0", validator="ok", restore_after=("ATH0",)),
    CommandSpec("ATNL", "OBD — ogólne", "v1.0", validator="ok"),
    CommandSpec("ATPC", "OBD — ogólne", "v1.0", validator="ok"),
    CommandSpec("ATR0", "OBD — ogólne", "v1.0", validator="ok", restore_after=("ATR1",)),
    CommandSpec("ATR1", "OBD — ogólne", "v1.0", validator="ok"),
    CommandSpec("ATSH 7DF", "OBD — ogólne", "v1.0", validator="ok"),
    CommandSpec("ATSP 0", "OBD — ogólne", "v1.0", validator="ok"),
    CommandSpec("ATST 32", "OBD — ogólne", "v1.0", validator="ok"),
    CommandSpec("ATAR", "OBD — ogólne", "v1.2", validator="ok"),
    CommandSpec("ATAT0", "OBD — ogólne", "v1.2", validator="ok"),
    CommandSpec("ATAT1", "OBD — ogólne", "v1.2", validator="ok"),
    CommandSpec("ATAT2", "OBD — ogólne", "v1.2", validator="ok"),
    CommandSpec("ATSR 00", "OBD — ogólne", "v1.2", validator="ok"),
    CommandSpec("ATS0", "OBD — ogólne", "v1.4", validator="ok"),
    CommandSpec("ATS1", "OBD — ogólne", "v1.4", validator="ok"),
    CommandSpec("ATSS", "OBD — ogólne", "v1.4", validator="ok"),
    CommandSpec("ATTA F1", "OBD — ogólne", "v1.4", validator="ok"),
    CommandSpec("ATRA 00", "OBD — ogólne", "v2.0", validator="ok"),
    # J1850
    CommandSpec("ATIFR0", "J1850", "v1.2", validator="ok"),
    CommandSpec("ATIFR1", "J1850", "v1.2", validator="ok"),
    CommandSpec("ATIFR2", "J1850", "v1.2", validator="ok"),
    CommandSpec("ATIFR H", "J1850", "v1.2", validator="ok"),
    CommandSpec("ATIFR S", "J1850", "v1.2", validator="ok"),
    # ISO 9141 / KWP
    CommandSpec("ATIB 10", "ISO 9141 / KWP", "v1.0", validator="ok"),
    CommandSpec("ATIB 96", "ISO 9141 / KWP", "v1.0", validator="ok"),
    CommandSpec("ATIIA 33", "ISO 9141 / KWP", "v1.0", validator="ok"),
    CommandSpec("ATKW0", "ISO 9141 / KWP", "v1.2", validator="ok"),
    CommandSpec("ATKW1", "ISO 9141 / KWP", "v1.2", validator="ok"),
    CommandSpec(
        "ATKW",
        "ISO 9141 / KWP",
        "v1.3",
        validator="key_bytes",
        required_for_version=False,
    ),
    CommandSpec("ATIB 48", "ISO 9141 / KWP", "v1.4", validator="ok"),
    CommandSpec("ATIB 12", "ISO 9141 / KWP", "v2.2", validator="ok"),
    CommandSpec("ATIB 15", "ISO 9141 / KWP", "v2.2", validator="ok"),
    # CAN
    CommandSpec("ATCAF0", "CAN", "v1.0", validator="ok"),
    CommandSpec("ATCAF1", "CAN", "v1.0", validator="ok"),
    CommandSpec("ATCF 7DF", "CAN", "v1.0", validator="ok"),
    CommandSpec("ATCF 18DAF110", "CAN", "v1.0", validator="ok"),
    CommandSpec("ATCM 7FF", "CAN", "v1.0", validator="ok"),
    CommandSpec("ATCM FFFFFF00", "CAN", "v1.0", validator="ok"),
    CommandSpec("ATCP 18", "CAN", "v1.0", validator="ok"),
    CommandSpec("ATCFC0", "CAN", "v1.1", validator="ok"),
    CommandSpec("ATCFC1", "CAN", "v1.1", validator="ok"),
    CommandSpec("ATFC SM 1", "CAN", "v1.1", validator="ok"),
    CommandSpec("ATFC SH 7E8", "CAN", "v1.1", validator="ok"),
    CommandSpec("ATFC SH 18DAF110", "CAN", "v1.1", validator="ok"),
    CommandSpec("ATFC SD 30 00 00", "CAN", "v1.1", validator="ok"),
    CommandSpec("ATCRA", "CAN", "v1.3", validator="ok"),
    CommandSpec("ATCRA 7E8", "CAN", "v1.3", validator="ok"),
    CommandSpec("ATCRA 18DAF110", "CAN", "v1.3", validator="ok"),
    CommandSpec("ATCS", "CAN", "v1.3", validator="can_status"),
    CommandSpec("ATD0", "CAN", "v1.3", validator="ok"),
    CommandSpec("ATD1", "CAN", "v1.3", validator="ok"),
    CommandSpec("ATV0", "CAN", "v1.3", validator="ok"),
    CommandSpec("ATV1", "CAN", "v1.3", validator="ok"),
    CommandSpec("ATCEA", "CAN", "v1.4", validator="ok"),
    CommandSpec("ATCEA 00", "CAN", "v1.4", validator="ok"),
    CommandSpec("ATCSM0", "CAN", "v1.4b", validator="ok"),
    CommandSpec("ATCSM1", "CAN", "v1.4b", validator="ok"),
    CommandSpec("ATCTM1", "CAN", "v2.1", validator="ok"),
    CommandSpec(
        "ATCTM5",
        "CAN",
        "v2.1",
        validator="ok",
        restore_after=("ATCTM1",),
    ),
    CommandSpec("ATCER F1", "CAN", "v2.2", validator="ok"),
    CommandSpec("ATFT", "CAN", "v2.3", validator="ok"),
    # J1939
    CommandSpec("ATJE", "J1939", "v1.3", validator="ok"),
    CommandSpec("ATJHF0", "J1939", "v1.3", validator="ok"),
    CommandSpec("ATJHF1", "J1939", "v1.3", validator="ok"),
    CommandSpec("ATJS", "J1939", "v1.3", validator="ok"),
    CommandSpec("ATJTM1", "J1939", "v1.4b", validator="ok"),
    CommandSpec("ATJTM5", "J1939", "v1.4b", validator="ok", restore_after=("ATJTM1",)),
)


def get_categories() -> list[str]:
    """Return ordered unique command categories."""
    categories: list[str] = []
    for spec in COMMAND_SPECS:
        if spec.category not in categories:
            categories.append(spec.category)
    return categories


def _compact_cmd(text: str) -> str:
    return re.sub(r"\s+", "", text).upper()


def strip_echo(command: str, raw_response: str) -> str:
    """Remove prompt characters and any leading command echo from an ELM response."""
    cleaned_raw = raw_response.replace(">", "").replace("\x00", "")
    lines = [
        " ".join(line.strip().split())
        for line in re.split(r"[\r\n]+", cleaned_raw)
        if line.strip()
    ]
    if not lines:
        return ""

    cmd_compact = _compact_cmd(command)
    if _compact_cmd(lines[0]) == cmd_compact:
        lines = lines[1:]
    elif _compact_cmd(lines[0]).startswith(cmd_compact) and len(lines[0]) > len(command):
        # Handle adapters that emit echo and response on the same line without CR.
        pattern = re.compile(
            r"^\s*" + r"\s*".join(re.escape(ch) for ch in cmd_compact) + r"\s*",
            re.IGNORECASE,
        )
        stripped_first = pattern.sub("", lines[0], count=1).strip()
        if stripped_first:
            lines[0] = stripped_first
        else:
            lines = lines[1:]

    return " ".join(lines).strip()


def validate_response(spec: CommandSpec, raw_response: str) -> tuple[bool, str, str]:
    """Validate an adapter response for a given CommandSpec.

    Returns (supported, clean_response, reason).
    """
    clean = strip_echo(spec.command, raw_response)
    if not clean:
        if raw_response.replace(">", "").strip():
            return False, "", "Tylko echo komendy (brak odpowiedzi)"
        return False, "", "Brak odpowiedzi"

    upper = clean.upper()
    if upper == "?":
        return False, clean, "Nieobsługiwana (?)"
    if upper in ERROR_TOKENS:
        if spec.validator == "key_bytes" and upper == "NO DATA":
            return True, clean, "Rozpoznana (brak aktywnej sesji ISO: NO DATA)"
        return False, clean, f"Błąd adaptera ({clean})"
    if "?" in clean and spec.validator not in ("version", "non_empty", "device_id"):
        return False, clean, f"Nieobsługiwana ({clean})"

    validator = spec.validator
    if validator == "ok":
        if upper == "OK":
            return True, clean, "OK"
        return False, clean, f"Oczekiwano OK, otrzymano: {clean}"

    if validator == "voltage":
        if re.fullmatch(r"\d+(?:[.,]\d+)?\s*V", upper):
            return True, clean, f"Napięcie: {clean}"
        return False, clean, f"Nieprawidłowy format napięcia: {clean}"

    if validator == "ign":
        if upper in ("ON", "OFF"):
            return True, clean, f"Stan zapłonu: {clean}"
        return False, clean, f"Oczekiwano ON/OFF, otrzymano: {clean}"

    if validator == "hex_byte":
        if re.fullmatch(r"[0-9A-F]{2}(?:\s+[0-9A-F]{2})*", upper):
            return True, clean, f"Bajt hex: {clean}"
        return False, clean, f"Oczekiwano wartości hex, otrzymano: {clean}"

    if validator == "hex_dump":
        if re.fullmatch(r"(?:[0-9A-F]{2}\s*)+", upper):
            return True, clean, f"Bufor hex ({len(clean.split())} B)"
        return False, clean, f"Nieprawidłowy zrzut bufora: {clean}"

    if validator == "protocol_num":
        if re.fullmatch(r"A?[0-9A-C]", upper):
            return True, clean, f"Numer protokołu: {clean}"
        return False, clean, f"Nieprawidłowy numer protokołu: {clean}"

    if validator == "pps":
        if ":" in clean and "?" not in clean and "ERROR" not in upper:
            return True, clean, "Tabela parametrów PP"
        return False, clean, f"Nieprawidłowa odpowiedź ATPPS: {clean}"

    if validator == "can_status":
        if re.fullmatch(r"(?:[A-Z]:\s*[0-9A-F]{2}\s*)+|(?:[0-9A-F]{2}\s*)+|OFF", upper):
            return True, clean, f"Status CAN: {clean}"
        return False, clean, f"Nieprawidłowy status CAN: {clean}"

    if validator == "version":
        if len(clean) >= 3 and "ERROR" not in upper and "?" not in clean:
            return True, clean, f"Wersja: {clean}"
        return False, clean, f"Nieprawidłowa identyfikacja: {clean}"

    if validator in ("protocol", "non_empty", "device_id", "key_bytes"):
        if "ERROR" not in upper and "?" not in clean:
            return True, clean, clean
        return False, clean, f"Nieobsługiwana ({clean})"

    return False, clean, f"Nieznany walidator: {validator}"


def send_at_command(
    ser: SerialLike,
    command: str,
    max_reads: int = 8,
) -> str:
    """Send an AT command and read until the ELM327 '>' prompt or timeout."""
    ser.reset_input_buffer()
    ser.write((command + "\r").encode("ascii"))
    chunks: list[bytes] = []
    for _ in range(max_reads):
        chunk = ser.read_until(b">")
        if not chunk:
            break
        chunks.append(chunk)
        if b">" in chunk:
            break
    return b"".join(chunks).decode("ascii", errors="ignore")


def parse_declared_version(ati_response: str) -> str | None:
    """Extract declared ELM327 version string such as 'v1.5' or 'v1.4b' from ATI."""
    if not ati_response:
        return None
    match = re.search(r"v\s*(\d+\.\d+[a-z]?)", ati_response, re.IGNORECASE)
    if not match:
        return None
    return "v" + match.group(1).lower()


def _looks_like_valid_elm_reply(raw_response: str) -> bool:
    if not raw_response or ">" not in raw_response:
        return False
    clean = raw_response.replace(">", "").strip()
    if not clean:
        return False
    printable = sum(1 for ch in clean if 32 <= ord(ch) <= 126 or ch in "\r\n\t")
    if printable / len(clean) < 0.85:
        return False
    upper = clean.upper()
    return any(
        token in upper for token in ("ELM", "OBD", "STN", "V1.", "V2.", "OK", "?")
    )


def detect_baud_rate(
    port: str,
    serial_factory: Callable[..., SerialLike],
    candidates: Iterable[int] = AUTO_BAUD_RATES,
    cancel_event: threading.Event | None = None,
) -> int:
    """Probe candidate baud rates and return the first responding baud rate."""
    last_error: Exception | None = None
    for baud in candidates:
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Test przerwany przez użytkownika.")
        try:
            ser = serial_factory(port=port, baudrate=baud, timeout=0.45)
        except Exception as exc:
            last_error = exc
            continue
        try:
            ser.reset_input_buffer()
            ser.reset_output_buffer()
            ser.write(b"\r")
            time.sleep(0.05)
            ser.reset_input_buffer()
            reply = send_at_command(ser, "ATI", max_reads=2)
            if _looks_like_valid_elm_reply(reply):
                return baud
            reply_ok = send_at_command(ser, "ATE0", max_reads=2)
            if _looks_like_valid_elm_reply(reply_ok):
                return baud
        finally:
            ser.close()

    if last_error is not None:
        raise last_error
    raise ConnectionError(
        f"Nie udało się wykryć prędkości transmisji na porcie {port}."
    )


def classify_adapter(
    declared_raw: str,
    results: Iterable[CommandResult],
    total_planned: int | None = None,
    cancelled: bool = False,
) -> AdapterAnalysis:
    """Analyze command results to detect real ELM327 version and clone quality."""
    result_list = list(results)
    total = total_planned if total_planned is not None else len(COMMAND_SPECS)
    supported_count = sum(1 for r in result_list if r.supported)
    unsupported_count = sum(1 for r in result_list if not r.supported)
    coverage = (supported_count / total * 100.0) if total else 0.0

    declared_version = parse_declared_version(declared_raw)
    by_cmd = {r.command: r for r in result_list}

    planned_by_ver: dict[str, int] = {ver: 0 for ver in ELM_VERSIONS}
    for spec in COMMAND_SPECS:
        if spec.required_for_version:
            planned_by_ver[spec.version] = planned_by_ver.get(spec.version, 0) + 1

    version_breakdown: dict[str, tuple[int, int]] = {}
    for ver in ELM_VERSIONS:
        ver_reqs = [
            r for r in result_list if r.version == ver and r.required_for_version
        ]
        ok_reqs = sum(1 for r in ver_reqs if r.supported)
        version_breakdown[ver] = (ok_reqs, planned_by_ver[ver])

    # Highest cumulative ELM327 revision whose required commands are all supported.
    detected_version: str | None = None
    for ver in ELM_VERSIONS:
        ok_reqs, total_reqs = version_breakdown[ver]
        if total_reqs == 0:
            if detected_version is not None:
                detected_version = ver
            continue
        if ok_reqs == total_reqs:
            detected_version = ver
        else:
            break

    if cancelled:
        return AdapterAnalysis(
            declared_raw=declared_raw or "Przerwano przed ATI",
            declared_version=declared_version,
            detected_version=detected_version,
            authenticity_status="cancelled",
            authenticity_label="Test przerwany (niepełny)",
            authenticity_reason=(
                f"Przerwano po przetestowaniu {len(result_list)}/{total} komend — "
                f"pełna klasyfikacja wymaga ukończenia testu."
            ),
            badge_tone="neutral",
            total_commands=total,
            supported_count=supported_count,
            unsupported_count=unsupported_count,
            coverage_percent=coverage,
            version_breakdown=version_breakdown,
        )

    # Core v1.0-v1.4 required compliance ratio (distinguishes good clones vs weak clones).
    core_versions = {"v1.0", "v1.1", "v1.2", "v1.3", "v1.3a", "v1.4"}
    core_reqs = [
        r for r in result_list if r.version in core_versions and r.required_for_version
    ]
    core_ok = sum(1 for r in core_reqs if r.supported)
    core_ratio = (core_ok / len(core_reqs)) if core_reqs else 0.0

    ati_ok = bool(by_cmd.get("ATI") and by_cmd["ATI"].supported)
    at1_clean = by_cmd["AT@1"].clean_response.upper() if "AT@1" in by_cmd else ""
    has_elm_desc = "OBDII" in at1_clean or "ELM" in at1_clean

    if not ati_ok and supported_count < 3:
        return AdapterAnalysis(
            declared_raw=declared_raw or "Brak odpowiedzi",
            declared_version=declared_version,
            detected_version=None,
            authenticity_status="no_comm",
            authenticity_label="Brak komunikacji",
            authenticity_reason="Adapter nie odpowiada poprawnie na podstawowe komendy AT.",
            badge_tone="red",
            total_commands=total,
            supported_count=supported_count,
            unsupported_count=unsupported_count,
            coverage_percent=coverage,
            version_breakdown=version_breakdown,
        )

    # Check if declared version is the infamous non-existent "v1.5".
    is_fake_v15 = declared_version == "v1.5"
    declared_rank = (
        VERSION_RANK.get(declared_version) if declared_version else None
    )
    detected_rank = (
        VERSION_RANK.get(detected_version) if detected_version else None
    )

    # Genuine / full compliance check:
    # - Official version (not v1.5)
    # - Detected version >= declared version (or all required up to declared passed)
    # - Valid AT@1 description and ATE0 works
    ate0_ok = bool(by_cmd.get("ATE0") and by_cmd["ATE0"].supported)
    if (
        not is_fake_v15
        and declared_rank is not None
        and detected_rank is not None
        and detected_rank >= declared_rank
        and has_elm_desc
        and ate0_ok
    ):
        return AdapterAnalysis(
            declared_raw=declared_raw,
            declared_version=declared_version,
            detected_version=detected_version,
            authenticity_status="genuine",
            authenticity_label="Oryginał / pełna zgodność",
            authenticity_reason=(
                f"Wszystkie wymagane komendy do wersji {declared_version} działają poprawnie "
                f"(rzeczywista zgodność: {detected_version})."
            ),
            badge_tone="green",
            total_commands=total,
            supported_count=supported_count,
            unsupported_count=unsupported_count,
            coverage_percent=coverage,
            version_breakdown=version_breakdown,
        )

    # Good clone (e.g. PIC18F25K80 v1.5 or solid emulator with >=80% core support).
    can_core_cmds = ("ATCAF0", "ATCFC0", "ATFC SM 1", "ATCRA")
    can_core_ok = sum(
        1 for cmd in can_core_cmds if cmd in by_cmd and by_cmd[cmd].supported
    )
    if core_ratio >= 0.80 and can_core_ok >= 3:
        if is_fake_v15:
            reason = (
                f"Deklaruje nieistniejącą oficjalnie wersję v1.5, ale obsługuje "
                f"{core_ok}/{len(core_reqs)} komend bazowych v1.0–v1.4 oraz CAN "
                f"(wykryta zgodność: {detected_version or 'częściowa'})."
            )
        elif declared_version and detected_version:
            reason = (
                f"Deklaruje {declared_version}, rzeczywista pełna zgodność kończy się na "
                f"{detected_version} ({core_ok}/{len(core_reqs)} komend bazowych działa)."
            )
        else:
            reason = (
                f"Wysoka zgodność bazowa ({core_ok}/{len(core_reqs)} komend v1.0–v1.4) "
                f"przy częściowych brakach w nowszych lub specyficznych komendach."
            )
        return AdapterAnalysis(
            declared_raw=declared_raw or "Nieznana",
            declared_version=declared_version,
            detected_version=detected_version,
            authenticity_status="good_clone",
            authenticity_label="Dobry klon (zgodny z OBD/CAN)",
            authenticity_reason=reason,
            badge_tone="yellow",
            total_commands=total,
            supported_count=supported_count,
            unsupported_count=unsupported_count,
            coverage_percent=coverage,
            version_breakdown=version_breakdown,
        )

    # Weak / fake clone.
    if declared_version:
        reason = (
            f"Deklaruje {declared_version}, ale obsługuje tylko {core_ok}/{len(core_reqs)} "
            f"komend bazowych v1.0–v1.4 (brak kluczowych funkcji ELM327)."
        )
    else:
        reason = (
            f"Niska zgodność ze specyfikacją ELM327 "
            f"({core_ok}/{len(core_reqs)} komend bazowych v1.0–v1.4)."
        )
    return AdapterAnalysis(
        declared_raw=declared_raw or "Nieznana",
        declared_version=declared_version,
        detected_version=detected_version,
        authenticity_status="weak_clone",
        authenticity_label="Słaby / fałszywy klon",
        authenticity_reason=reason,
        badge_tone="red",
        total_commands=total,
        supported_count=supported_count,
        unsupported_count=unsupported_count,
        coverage_percent=coverage,
        version_breakdown=version_breakdown,
    )


def run_diagnostic_test(
    port: str,
    baud_setting: str | int,
    serial_factory: Callable[..., SerialLike],
    cancel_event: threading.Event | None = None,
    on_baud_detected: Callable[[int, bool], None] | None = None,
    on_version: Callable[[str], None] | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
    on_result: Callable[[CommandResult], None] | None = None,
    reset_delay: float = 0.8,
) -> TestRunSummary:
    """Execute the full ELM327 AT diagnostic sequence against a serial port."""
    started_at = time.monotonic()
    auto_baud = str(baud_setting).strip().lower() == "auto"
    if auto_baud:
        try:
            baud_rate = detect_baud_rate(port, serial_factory, cancel_event=cancel_event)
        except InterruptedError:
            elapsed = time.monotonic() - started_at
            return TestRunSummary(
                port=port,
                baud_rate=0,
                auto_baud=True,
                elapsed_seconds=elapsed,
                cancelled=True,
                analysis=classify_adapter(
                    "", [], total_planned=len(COMMAND_SPECS), cancelled=True
                ),
                results=(),
            )
    else:
        baud_rate = int(baud_setting)
    if on_baud_detected:
        on_baud_detected(baud_rate, auto_baud)

    results: list[CommandResult] = []
    declared_raw = ""
    cancelled = False

    ser = serial_factory(port=port, baudrate=baud_rate, timeout=1.0)
    try:
        ser.reset_input_buffer()
        ser.reset_output_buffer()
        send_at_command(ser, "ATZ", max_reads=3)
        if reset_delay > 0:
            time.sleep(reset_delay)
        ser.reset_input_buffer()
        # Turn off echo cleanly at test start; ATE1 will later be tested and restored.
        send_at_command(ser, "ATE0", max_reads=2)

        raw_ati = send_at_command(ser, "ATI", max_reads=3)
        declared_raw = strip_echo("ATI", raw_ati)
        if on_version:
            on_version(declared_raw or "Brak odpowiedzi")

        total = len(COMMAND_SPECS)
        for index, spec in enumerate(COMMAND_SPECS, start=1):
            if cancel_event and cancel_event.is_set():
                cancelled = True
                break
            if on_progress:
                on_progress(index, total, spec.command)

            if spec.command == "ATI":
                raw_response = raw_ati
            else:
                raw_response = send_at_command(ser, spec.command)

            supported, clean_response, reason = validate_response(spec, raw_response)
            for restore_cmd in spec.restore_after:
                send_at_command(ser, restore_cmd, max_reads=2)

            result = CommandResult(
                category=spec.category,
                command=spec.command,
                version=spec.version,
                raw_response=raw_response,
                clean_response=clean_response,
                supported=supported,
                reason=reason,
                required_for_version=spec.required_for_version,
            )
            results.append(result)
            if on_result:
                on_result(result)
    finally:
        ser.close()

    elapsed = time.monotonic() - started_at
    analysis = classify_adapter(
        declared_raw,
        results,
        total_planned=len(COMMAND_SPECS),
        cancelled=cancelled,
    )
    return TestRunSummary(
        port=port,
        baud_rate=baud_rate,
        auto_baud=auto_baud,
        elapsed_seconds=elapsed,
        cancelled=cancelled,
        analysis=analysis,
        results=tuple(results),
    )


def format_report_text(summary: TestRunSummary) -> str:
    """Format a complete human-readable diagnostic report for export."""
    a = summary.analysis
    lines = [
        "=== ELM327 Tester / Identifier — Raport diagnostyczny ===",
        f"Port: {summary.port}",
        f"Baud rate: {summary.baud_rate}" + (" (Auto)" if summary.auto_baud else ""),
        f"Status testu: {'Przerwany przez użytkownika' if summary.cancelled else 'Zakończony'}",
        f"Czas trwania: {summary.elapsed_seconds:.1f} s",
        "",
        "--- Identyfikacja adaptera ---",
        f"Adapter zgłasza (ATI): {a.declared_raw}",
        f"Deklarowana wersja: {a.declared_version or 'Nieznana'}",
        f"Wykryta zgodność ELM327: {a.detected_version or 'Brak'}",
        f"Ocena autentyczności: {a.authenticity_label}",
        f"Uzasadnienie: {a.authenticity_reason}",
        f"Obsługiwane komendy: {a.supported_count}/{a.total_commands} ({a.coverage_percent:.1f}%)",
        "",
        "--- Zgodność wg wersji specyfikacji ELM327 ---",
    ]
    for ver in ELM_VERSIONS:
        ok_cnt, tot_cnt = a.version_breakdown.get(ver, (0, 0))
        if tot_cnt > 0:
            lines.append(f"  {ver}: {ok_cnt}/{tot_cnt}")

    lines.extend(["", "--- Obsługiwane komendy ---"])
    supported = [r for r in summary.results if r.supported]
    if supported:
        for r in supported:
            lines.append(
                f"  [{r.version}] {r.category}: {r.command} -> {r.clean_response} ({r.reason})"
            )
    else:
        lines.append("  (brak)")

    lines.extend(["", "--- Nieobsługiwane komendy ---"])
    unsupported = [r for r in summary.results if not r.supported]
    if unsupported:
        for r in unsupported:
            opt_tag = "" if r.required_for_version else " [opcjonalna]"
            lines.append(
                f"  [{r.version}]{opt_tag} {r.category}: {r.command} -> {r.reason}"
            )
    else:
        lines.append("  (brak)")

    return "\n".join(lines) + "\n"


def format_report_json(summary: TestRunSummary) -> str:
    """Serialize a diagnostic report as formatted JSON."""
    a = summary.analysis
    payload = {
        "port": summary.port,
        "baud_rate": summary.baud_rate,
        "auto_baud": summary.auto_baud,
        "cancelled": summary.cancelled,
        "elapsed_seconds": round(summary.elapsed_seconds, 2),
        "analysis": {
            "declared_raw": a.declared_raw,
            "declared_version": a.declared_version,
            "detected_version": a.detected_version,
            "authenticity_status": a.authenticity_status,
            "authenticity_label": a.authenticity_label,
            "authenticity_reason": a.authenticity_reason,
            "total_commands": a.total_commands,
            "supported_count": a.supported_count,
            "unsupported_count": a.unsupported_count,
            "coverage_percent": round(a.coverage_percent, 1),
            "version_breakdown": {
                ver: {"supported": ok, "total": tot}
                for ver, (ok, tot) in a.version_breakdown.items()
                if tot > 0
            },
        },
        "results": [
            {
                "category": r.category,
                "command": r.command,
                "version": r.version,
                "required_for_version": r.required_for_version,
                "supported": r.supported,
                "clean_response": r.clean_response,
                "reason": r.reason,
            }
            for r in summary.results
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
