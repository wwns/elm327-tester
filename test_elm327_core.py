import json
import threading

import pytest

from elm327_core import (
    COMMAND_SPECS,
    ELM_VERSIONS,
    VERSION_RANK,
    CommandSpec,
    format_report_json,
    format_report_text,
    run_diagnostic_test,
    strip_echo,
    validate_response,
)


class FakeELM327Serial:
    """Simulated ELM327 serial adapter for unit testing without hardware."""

    def __init__(
        self,
        *,
        ati_string: str = "ELM327 v1.4b",
        max_supported_version: str = "v1.4b",
        expected_baud: int = 38400,
        actual_baud: int = 38400,
        unsupported_commands: set[str] | None = None,
        forced_echo: bool = False,
        at1_desc: str = "OBDII to RS232 Interpreter",
        voltage: str = "12.4V",
    ):
        self.ati_string = ati_string
        self.max_rank = VERSION_RANK[max_supported_version]
        self.expected_baud = expected_baud
        self.actual_baud = actual_baud
        self.unsupported_commands = unsupported_commands or set()
        self.forced_echo = forced_echo
        self.echo_enabled = True
        self.at1_desc = at1_desc
        self.voltage = voltage
        self.timeout = 1.0
        self.closed = False
        self._rx_buffer = bytearray()
        self._spec_by_cmd = {spec.command: spec for spec in COMMAND_SPECS}

    def reset_input_buffer(self) -> None:
        self._rx_buffer.clear()

    def reset_output_buffer(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True

    def write(self, data: bytes) -> int:
        if self.actual_baud != self.expected_baud:
            self._rx_buffer.extend(b"\xff\xfe\x80\x00")
            return len(data)

        cmd = data.decode("ascii", errors="ignore").strip()
        if not cmd:
            self._rx_buffer.extend(b">")
            return len(data)

        reply = self._build_reply(cmd)
        if self.echo_enabled or self.forced_echo:
            wire = f"{cmd}\r\r{reply}\r>"
        else:
            wire = f"{reply}\r>"
        self._rx_buffer.extend(wire.encode("ascii"))
        return len(data)

    def read_until(self, expected: bytes = b">", size: int | None = None) -> bytes:
        idx = self._rx_buffer.find(expected)
        if idx != -1:
            end = idx + len(expected)
            out = bytes(self._rx_buffer[:end])
            del self._rx_buffer[:end]
            return out
        out = bytes(self._rx_buffer)
        self._rx_buffer.clear()
        return out

    def _build_reply(self, cmd: str) -> str:
        if cmd == "ATZ":
            self.echo_enabled = True
            return self.ati_string
        if cmd == "ATI":
            return self.ati_string
        if cmd == "ATE0":
            if self.forced_echo:
                return "?"
            self.echo_enabled = False
            return "OK"
        if cmd == "ATE1":
            self.echo_enabled = True
            return "OK"
        if cmd in self.unsupported_commands:
            return "?"

        spec = self._spec_by_cmd.get(cmd)
        if spec and VERSION_RANK[spec.version] > self.max_rank:
            return "?"

        if cmd == "ATRV":
            return self.voltage
        if cmd == "AT@1":
            return self.at1_desc
        if cmd == "AT@2":
            return "?"
        if cmd == "ATIGN":
            return "OFF"
        if cmd == "ATRD":
            return "FF"
        if cmd == "ATAMC":
            return "03"
        if cmd == "ATBD":
            return "00 00 00 00 00 00"
        if cmd == "ATDP":
            return "AUTO"
        if cmd == "ATDPN":
            return "A0"
        if cmd == "ATPPS":
            return "00:FF F  01:FF F  02:FF F"
        if cmd == "ATCS":
            return "T:00 R:00"
        if cmd == "ATKW":
            return "NO DATA"
        return "OK"


def test_strip_echo_handles_multiline_and_echo_only():
    assert strip_echo("ATE1", "ATE1\r\rOK\r\n>") == "OK"
    assert strip_echo("ATFC SH 7E8", "ATFC SH 7E8\rOK\r>") == "OK"
    assert strip_echo("ATFE", "ATFE\r>") == ""
    assert strip_echo("ATI", "ELM327 v1.4b\r\r>") == "ELM327 v1.4b"


def test_validate_response_validators():
    ok_spec = CommandSpec("ATFE", "Ogólne", "v1.3a", "ok")
    assert validate_response(ok_spec, "OK\r>")[0] is True
    assert validate_response(ok_spec, "ATFE\r>")[0] is False
    assert validate_response(ok_spec, "?\r>")[0] is False
    assert validate_response(ok_spec, "ERROR\r>")[0] is False

    rv_spec = CommandSpec("ATRV", "Adapter ELM327", "v1.0", "voltage")
    assert validate_response(rv_spec, "12.6V\r>")[0] is True
    assert validate_response(rv_spec, "BAD\r>")[0] is False

    kw_spec = CommandSpec("ATKW", "ISO 9141 / KWP", "v1.3", "key_bytes", required_for_version=False)
    assert validate_response(kw_spec, "NO DATA\r>")[0] is True
    assert validate_response(kw_spec, "?\r>")[0] is False

    cs_spec = CommandSpec("ATCS", "CAN", "v1.3", "can_status")
    assert validate_response(cs_spec, "T:00 R:00\r>")[0] is True
    assert validate_response(cs_spec, "T:00 R:00 F:00\r>")[0] is True
    assert validate_response(cs_spec, "OFF\r>")[0] is True
    assert validate_response(cs_spec, "00\r>")[0] is True
    assert validate_response(cs_spec, "FAILED\r>")[0] is False
    assert validate_response(cs_spec, "DISABLED\r>")[0] is False
    assert validate_response(cs_spec, "NOT SUPPORTED\r>")[0] is False


def test_genuine_v14b_classification():
    def factory(**kwargs):
        return FakeELM327Serial(
            ati_string="ELM327 v1.4b",
            max_supported_version="v1.4b",
            actual_baud=kwargs["baudrate"],
            expected_baud=38400,
        )

    summary = run_diagnostic_test("COM3", "38400", factory, reset_delay=0)
    assert summary.analysis.authenticity_status == "genuine"
    assert summary.analysis.declared_version == "v1.4b"
    assert summary.analysis.detected_version == "v1.4b"
    assert summary.analysis.badge_tone == "green"


def test_genuine_v23_classification():
    def factory(**kwargs):
        return FakeELM327Serial(
            ati_string="ELM327 v2.3",
            max_supported_version="v2.3",
            actual_baud=kwargs["baudrate"],
            expected_baud=115200,
        )

    summary = run_diagnostic_test("COM4", "115200", factory, reset_delay=0)
    assert summary.analysis.authenticity_status == "genuine"
    assert summary.analysis.detected_version == "v2.3"
    assert summary.analysis.supported_count >= len(COMMAND_SPECS) - 1


def test_good_clone_v15_classification():
    def factory(**kwargs):
        return FakeELM327Serial(
            ati_string="ELM327 v1.5",
            max_supported_version="v1.4",
            actual_baud=kwargs["baudrate"],
            expected_baud=38400,
        )

    summary = run_diagnostic_test("COM5", "38400", factory, reset_delay=0)
    assert summary.analysis.authenticity_status == "good_clone"
    assert summary.analysis.declared_version == "v1.5"
    assert summary.analysis.detected_version == "v1.4"
    assert summary.analysis.badge_tone == "yellow"


def test_weak_clone_v21_classification():
    weak_missing = {
        "ATFE",
        "ATRD",
        "ATPPS",
        "ATIGN",
        "ATIB 48",
        "ATCSM0",
        "ATCSM1",
        "ATFC SM 1",
        "ATFC SH 7E8",
        "ATFC SH 18DAF110",
        "ATFC SD 30 00 00",
        "ATCFC0",
        "ATCFC1",
        "ATCRA",
        "ATCRA 7E8",
        "ATCRA 18DAF110",
        "ATIFR0",
        "ATIFR1",
        "ATIFR2",
        "ATIFR H",
        "ATIFR S",
        "ATSS",
        "ATTA F1",
        "ATCEA",
        "ATCEA 00",
    }

    def factory(**kwargs):
        return FakeELM327Serial(
            ati_string="ELM327 v2.1",
            max_supported_version="v1.2",
            unsupported_commands=weak_missing,
            actual_baud=kwargs["baudrate"],
            expected_baud=38400,
        )

    summary = run_diagnostic_test("COM6", "38400", factory, reset_delay=0)
    assert summary.analysis.authenticity_status == "weak_clone"
    assert summary.analysis.badge_tone == "red"


def test_forced_echo_adapter_still_validates_supported_commands():
    def factory(**kwargs):
        return FakeELM327Serial(
            ati_string="ELM327 v1.5",
            max_supported_version="v1.4",
            forced_echo=True,
            actual_baud=kwargs["baudrate"],
            expected_baud=38400,
        )

    summary = run_diagnostic_test("COM7", "38400", factory, reset_delay=0)
    by_cmd = {r.command: r for r in summary.results}
    assert by_cmd["ATE0"].supported is False
    assert by_cmd["ATFE"].supported is True
    assert by_cmd["ATFE"].clean_response == "OK"
    assert summary.analysis.authenticity_status == "good_clone"


def test_auto_baud_detection():
    def factory(**kwargs):
        return FakeELM327Serial(
            ati_string="ELM327 v1.4b",
            max_supported_version="v1.4b",
            actual_baud=kwargs["baudrate"],
            expected_baud=115200,
        )

    detected: list[tuple[int, bool]] = []
    summary = run_diagnostic_test(
        "COM8",
        "Auto",
        factory,
        on_baud_detected=lambda b, auto: detected.append((b, auto)),
        reset_delay=0,
    )
    assert summary.baud_rate == 115200
    assert summary.auto_baud is True
    assert detected == [(115200, True)]
    assert summary.analysis.authenticity_status == "genuine"


def test_cancellation_stops_mid_run():
    cancel = threading.Event()
    seen = 0

    def on_result(_):
        nonlocal seen
        seen += 1
        if seen >= 5:
            cancel.set()

    def factory(**kwargs):
        return FakeELM327Serial(
            ati_string="ELM327 v1.4b",
            max_supported_version="v1.4b",
            actual_baud=kwargs["baudrate"],
            expected_baud=38400,
        )

    summary = run_diagnostic_test(
        "COM9",
        "38400",
        factory,
        cancel_event=cancel,
        on_result=on_result,
        reset_delay=0,
    )
    assert summary.cancelled is True
    assert len(summary.results) == 5
    assert summary.analysis.authenticity_status == "cancelled"
    assert summary.analysis.detected_version is None


def test_cancellation_during_auto_baud_returns_clean_cancelled_summary():
    cancel = threading.Event()
    cancel.set()

    def factory(**kwargs):
        raise AssertionError("Should not open port when already cancelled")

    summary = run_diagnostic_test(
        "COM11",
        "Auto",
        factory,
        cancel_event=cancel,
        reset_delay=0,
    )
    assert summary.cancelled is True
    assert summary.baud_rate == 0
    assert summary.analysis.authenticity_status == "cancelled"


def test_report_formatters_produce_valid_text_and_json():
    def factory(**kwargs):
        return FakeELM327Serial(
            ati_string="ELM327 v1.5",
            max_supported_version="v1.4",
            actual_baud=kwargs["baudrate"],
            expected_baud=38400,
        )

    summary = run_diagnostic_test("COM10", "38400", factory, reset_delay=0)
    txt = format_report_text(summary)
    assert "ELM327 Tester / Identifier" in txt
    assert "Dobry klon" in txt
    assert "[v1.3a]" in txt

    parsed = json.loads(format_report_json(summary))
    assert parsed["port"] == "COM10"
    assert parsed["analysis"]["authenticity_status"] == "good_clone"
    assert len(parsed["results"]) == len(COMMAND_SPECS)
    assert all(ver in ELM_VERSIONS for ver in parsed["analysis"]["version_breakdown"])
