from __future__ import annotations

import threading
import time
from collections.abc import Iterable

import serial

PREAMBLE = b"\xFE\xFE"
END = b"\xFD"
CONTROLLER_ADDRESS = 0xE0
RADIO_ADDRESS = 0x94

MODE_CODES = {
    "LSB": 0x00,
    "USB": 0x01,
    "AM": 0x02,
    "CW": 0x03,
    "RTTY": 0x04,
    "FM": 0x05,
}
CODE_MODES = {value: key for key, value in MODE_CODES.items()}


def frequency_to_bcd(hz: int) -> bytes:
    if not 100_000 <= hz <= 200_000_000:
        raise ValueError("Frequency must be between 0.100000 and 200.000000 MHz.")
    digits = f"{hz:010d}"
    pairs = [int(digits[index:index + 2]) for index in range(0, 10, 2)]
    data = bytearray()
    for pair in reversed(pairs):
        tens, ones = divmod(pair, 10)
        data.append((tens << 4) | ones)
    return bytes(data)


def bcd_to_frequency(data: bytes) -> int:
    if len(data) < 5:
        raise ValueError("Incomplete frequency response.")
    digits = ""
    for byte in reversed(data[:5]):
        high = (byte >> 4) & 0x0F
        low = byte & 0x0F
        if high > 9 or low > 9:
            raise ValueError("Invalid BCD frequency response.")
        digits += f"{high}{low}"
    return int(digits)


class IC7300:
    """Minimal IC-7300 CI-V CAT controller for audio-room remote control."""

    def __init__(self, port: str, baudrate: int = 115200) -> None:
        self.port = port
        self.baudrate = baudrate
        self._serial: serial.Serial | None = None
        self._lock = threading.Lock()

    @property
    def connected(self) -> bool:
        return bool(self._serial and self._serial.is_open)

    def open(self) -> None:
        self._serial = serial.Serial(
            self.port,
            baudrate=self.baudrate,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=0.05,
            write_timeout=1,
            xonxoff=False,
            rtscts=False,
            dsrdtr=False,
        )
        self._serial.reset_input_buffer()
        self._serial.reset_output_buffer()

    def close(self) -> None:
        try:
            self.set_ptt(False)
        except (OSError, serial.SerialException, TimeoutError):
            pass
        with self._lock:
            if self._serial:
                self._serial.close()
                self._serial = None

    def _write(self, command: int, data: bytes = b"") -> None:
        if not self._serial or not self._serial.is_open:
            raise serial.SerialException("The IC-7300 CAT port is not open.")
        packet = PREAMBLE + bytes((RADIO_ADDRESS, CONTROLLER_ADDRESS, command)) + data + END
        self._serial.reset_input_buffer()
        self._serial.write(packet)
        self._serial.flush()

    def _read_frames(self, timeout: float) -> Iterable[bytes]:
        if not self._serial or not self._serial.is_open:
            raise serial.SerialException("The IC-7300 CAT port is not open.")
        deadline = time.monotonic() + timeout
        frame = bytearray()
        while time.monotonic() < deadline:
            byte = self._serial.read(1)
            if not byte:
                continue
            frame.extend(byte)
            if byte == END and frame.endswith(END):
                yield bytes(frame)
                frame.clear()
            elif len(frame) > 32:
                frame.clear()

    def _exchange(self, command: int, data: bytes = b"", expect_payload: bool = False) -> bytes | None:
        with self._lock:
            self._write(command, data)
            for frame in self._read_frames(0.8):
                if len(frame) < 6 or not frame.startswith(PREAMBLE):
                    continue
                if frame[2] != CONTROLLER_ADDRESS or frame[3] != RADIO_ADDRESS:
                    continue
                payload = frame[4:-1]
                if payload == b"\xFA":
                    raise OSError("IC-7300 rejected the CAT command.")
                if payload == b"\xFB":
                    return None
                if expect_payload and payload and payload[0] == command:
                    return payload[1:]
        raise TimeoutError("No CI-V response received from the IC-7300.")

    def set_frequency(self, hz: int) -> None:
        self._exchange(0x05, frequency_to_bcd(hz))

    def read_frequency(self) -> int:
        payload = self._exchange(0x03, expect_payload=True)
        if payload is None:
            raise OSError("The IC-7300 returned no frequency data.")
        return bcd_to_frequency(payload)

    def set_mode(self, mode: str) -> None:
        try:
            code = MODE_CODES[mode]
        except KeyError as error:
            raise ValueError(f"Unsupported mode: {mode}") from error
        self._exchange(0x01, bytes((code, 0x01)))

    def read_mode(self) -> str:
        payload = self._exchange(0x04, expect_payload=True)
        if payload is None or not payload:
            raise OSError("The IC-7300 returned no mode data.")
        try:
            return CODE_MODES[payload[0]]
        except KeyError as error:
            raise OSError("The IC-7300 returned an unsupported operating mode.") from error

    def set_ptt(self, active: bool) -> None:
        self._exchange(0x1C, bytes((0x00, int(active))))
