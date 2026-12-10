from __future__ import annotations

import json
import os
import queue
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from urllib.parse import urlparse

import numpy as np
import sounddevice as sd
import websocket
from serial.tools import list_ports

from client.ic7300 import IC7300, MODE_CODES

SAMPLE_RATE = 48_000
BLOCK_SIZE = 960  # 20 ms of mono PCM16


def settings_path() -> Path:
    base = Path(os.getenv("APPDATA") or os.getenv("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "icomshare" / "settings.json"


def load_settings() -> dict[str, object]:
    try:
        value = json.loads(settings_path().read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


class IcomShareClient:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("IcomShare — IC-7300")
        self.root.geometry("980x760")
        self.root.minsize(800, 620)

        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.socket: websocket.WebSocketApp | None = None
        self.socket_thread: threading.Thread | None = None
        self.socket_send_lock = threading.Lock()
        self.relay_process: subprocess.Popen[bytes] | None = None
        self.relay_started_by_client = False
        self.pending_request: dict[str, str] | None = None
        self.role: str | None = None
        self.room_code = ""
        self.has_guest = False
        self.input_stream: sd.RawInputStream | None = None
        self.output_stream: sd.RawOutputStream | None = None
        self.playback_chunks: queue.Queue[bytes] = queue.Queue(maxsize=32)
        self.audio_enabled = False
        self.closing = False
        self.sequence = 0
        self.input_level = 0.0
        self.output_level = 0.0
        self.input_gain = 1.0
        self.output_gain = 1.0
        self.settings = load_settings()
        self.device_signature = ""
        self.radio_polling = False
        self.last_radio_poll_error = ""

        self.audio_input_devices: dict[str, int | None] = {"System default": None}
        self.audio_output_devices: dict[str, int | None] = {"System default": None}

        self.radio: IC7300 | None = None
        self.radio_allowed = False
        self.radio_available = False
        self.radio_frequency = 0
        self.radio_mode = "USB"
        self.radio_transmitting = False
        self.radio_transmitter = ""
        self.allowed_guest_modes = list(MODE_CODES)
        self.ptt_timer: str | None = None
        self.ptt_limit_seconds = 15

        saved_server_url = self.settings.get("serverUrl")
        default_server_url = os.getenv("ICOMSHARE_URL", "ws://localhost:3000/socket")
        self.server_url = tk.StringVar(value=str(saved_server_url or default_server_url))
        self.join_code = tk.StringVar()
        self.status_text = tk.StringVar(value="Not connected")
        self.peer_text = tk.StringVar(value="Waiting for the other participant")
        self.code_text = tk.StringVar(value="------")
        self.serial_ports: dict[str, str] = {}
        self.serial_port = tk.StringVar()
        self.serial_baud = tk.StringVar(value="115200")
        self.frequency_text = tk.StringVar(value="14.074000")
        self.radio_mode_choice = tk.StringVar(value="USB")
        self.radio_allowed_choice = tk.BooleanVar(value=False)
        self.radio_status_text = tk.StringVar(value="IC-7300 is not connected")
        self.radio_frequency_text = tk.StringVar(value="---.------ MHz")
        self.guest_min_frequency = tk.StringVar(value="0.100000")
        self.guest_max_frequency = tk.StringVar(value="200.000000")
        self.guest_mode_vars = {mode: tk.BooleanVar(value=True) for mode in MODE_CODES}
        self.guest_policy_text = tk.StringVar(value="Guest limits: 0.100000–200.000000 MHz; all modes")
        self.audio_input_device = tk.StringVar(value="System default")
        self.audio_output_device = tk.StringVar(value="System default")
        self.audio_input_label = tk.StringVar(value="Audio input (IN)")
        self.audio_output_label = tk.StringVar(value="Audio output (OUT)")
        self.input_volume = tk.DoubleVar(value=1.0)
        self.output_volume = tk.DoubleVar(value=1.0)
        self.input_meter_text = tk.StringVar(value="Input: no signal")
        self.output_meter_text = tk.StringVar(value="Output: no signal")
        self.ptt_limit_text = tk.StringVar(value="15")
        self.ptt_unlimited = tk.BooleanVar(value=False)
        self.tx_source_text = tk.StringVar(value="TX: OFF")

        self._configure_style()
        self._build_ui()
        self._refresh_serial_ports()
        self._refresh_audio_devices()
        self._show_welcome()
        self.root.after(30, self._drain_events)
        self.root.after(100, self._update_audio_meters)
        self.root.after(2000, self._refresh_device_list_periodically)
        self.root.after(750, self._poll_radio_periodically)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _configure_style(self) -> None:
        background = "#d9d9d9"
        self.root.configure(bg=background)
        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("TFrame", background=background)
        style.configure("Card.TFrame", background=background, relief="flat", borderwidth=0)
        style.configure("TLabel", background=background)
        style.configure("Card.TLabel", background=background)
        style.configure("Muted.TLabel", background=background)
        style.configure("Title.TLabel", background=background, font=("TkDefaultFont", 12, "bold"))
        style.configure("Accent.TLabel", background=background, font=("TkDefaultFont", 10, "bold"))
        style.configure("Code.TLabel", background=background, font=("TkFixedFont", 11, "bold"))
        style.configure("Primary.TButton")
        style.configure("Transmit.TButton")
        style.configure("TransmitOn.TButton", background="#c62828", foreground="#ffffff")
        style.map("TransmitOn.TButton", background=[("active", "#a51f1f"), ("pressed", "#8f1b1b")])
        style.configure("Dark.TEntry")

    def _build_ui(self) -> None:
        header = ttk.Frame(self.root, padding=(10, 8))
        header.pack(fill="x")
        ttk.Label(header, text="IcomShare", style="Accent.TLabel").pack(side="left")
        ttk.Label(header, text="Remote IC-7300 control", style="Muted.TLabel").pack(side="right")

        self.content = ttk.Frame(self.root, padding=(10, 4, 10, 10))
        self.content.pack(fill="both", expand=True)
        self.welcome_view = ttk.Frame(self.content)
        self.room_view = ttk.Frame(self.content)
        self._build_welcome()
        self._build_room()

    def _card(self, parent: tk.Misc, **kwargs: object) -> ttk.Frame:
        return ttk.Frame(parent, style="Card.TFrame", padding=6, **kwargs)

    def _build_welcome(self) -> None:
        connection = self._card(self.welcome_view)
        connection.pack(fill="x")

        ttk.Label(connection, text="Server address", style="Card.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(connection, textvariable=self.server_url, style="Dark.TEntry").grid(row=0, column=1, sticky="ew", pady=3)

        ttk.Label(connection, text="Room code", style="Card.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=3)
        code_entry = ttk.Entry(connection, textvariable=self.join_code, style="Dark.TEntry", font=("TkFixedFont", 11, "bold"), width=18)
        code_entry.grid(row=1, column=1, sticky="ew", pady=3)
        code_entry.bind("<KeyRelease>", lambda _event: self.join_code.set(self.join_code.get().upper()[:6]))

        actions = ttk.Frame(connection, style="Card.TFrame")
        actions.grid(row=2, column=0, columnspan=2, pady=(8, 0))
        ttk.Button(actions, text="Create room", style="Primary.TButton", command=self.create_room).pack(side="left", padx=(0, 6))
        ttk.Button(actions, text="Join", command=self.join_room).pack(side="left")
        connection.columnconfigure(1, weight=1)

        help_panel = self._card(self.welcome_view)
        help_panel.pack(fill="x", pady=(8, 0))
        ttk.Label(help_panel, text="Create a room and share its six-character code, or enter a received code to join.", style="Muted.TLabel").pack(anchor="w")

    def _build_room(self) -> None:
        top = ttk.Frame(self.room_view)
        top.pack(fill="x")
        heading = ttk.Frame(top)
        heading.pack(side="left")
        ttk.Label(heading, textvariable=self.code_text, style="Code.TLabel").pack(anchor="w")
        self.role_label = ttk.Label(heading, text="Room", style="TLabel")
        self.role_label.pack(anchor="w", pady=(5, 0))
        ttk.Button(top, text="Leave room", command=self.leave_room).pack(side="right")

        connection = self._card(self.room_view)
        connection.pack(fill="x", pady=(8, 6))
        connection_grid = ttk.Frame(connection, style="Card.TFrame")
        connection_grid.pack(fill="x")
        ttk.Label(connection_grid, textvariable=self.status_text, style="Card.TLabel").pack(side="left")
        ttk.Label(connection_grid, textvariable=self.peer_text, style="Muted.TLabel").pack(side="right")

        self.radio_card = self._card(self.room_view)
        self.radio_card.pack(fill="x", pady=(0, 6))
        ttk.Label(self.radio_card, text="IC-7300", style="Card.TLabel", font=("TkDefaultFont", 11, "bold")).pack(anchor="w")
        ttk.Label(self.radio_card, textvariable=self.radio_status_text, style="Muted.TLabel").pack(anchor="w", pady=(5, 10))

        self.admin_serial_panel = ttk.Frame(self.radio_card, style="Card.TFrame")
        self.admin_serial_panel.pack(fill="x", pady=(0, 10))
        ttk.Label(self.admin_serial_panel, text="USB CAT port", style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        self.serial_combo = ttk.Combobox(self.admin_serial_panel, textvariable=self.serial_port, state="readonly", width=38)
        self.serial_combo.grid(row=1, column=0, sticky="ew", padx=(0, 8))
        ttk.Label(self.admin_serial_panel, text="Baud rate", style="Muted.TLabel").grid(row=0, column=1, sticky="w")
        self.baud_combo = ttk.Combobox(self.admin_serial_panel, textvariable=self.serial_baud, values=("4800", "9600", "19200", "38400", "57600", "115200"), state="readonly", width=10)
        self.baud_combo.grid(row=1, column=1, padx=(0, 8))
        self.radio_connect_button = ttk.Button(self.admin_serial_panel, text="Connect IC-7300", command=self.toggle_radio)
        self.radio_connect_button.grid(row=1, column=2, padx=(0, 8))
        ttk.Button(self.admin_serial_panel, text="Refresh ports", command=self._refresh_serial_ports).grid(row=1, column=3)
        self.admin_serial_panel.columnconfigure(0, weight=1)

        self.permission_control = ttk.Checkbutton(
            self.admin_serial_panel,
            text="Allow the guest to tune and transmit",
            variable=self.radio_allowed_choice,
            command=self.set_radio_permission,
        )
        self.permission_control.grid(row=2, column=0, columnspan=4, sticky="w", pady=(8, 0))

        self.policy_panel = ttk.Frame(self.radio_card, style="Card.TFrame")
        self.policy_panel.pack(fill="x", pady=(8, 10))
        ttk.Label(self.policy_panel, text="Guest frequency range (MHz)", style="Muted.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Entry(self.policy_panel, textvariable=self.guest_min_frequency, style="Dark.TEntry", width=13).grid(row=1, column=0, padx=(0, 6))
        ttk.Entry(self.policy_panel, textvariable=self.guest_max_frequency, style="Dark.TEntry", width=13).grid(row=1, column=1, padx=(0, 10))
        ttk.Label(self.policy_panel, text="Allowed guest modes", style="Muted.TLabel").grid(row=0, column=2, sticky="w")
        mode_frame = ttk.Frame(self.policy_panel, style="Card.TFrame")
        mode_frame.grid(row=1, column=2, padx=(0, 10))
        for mode, variable in self.guest_mode_vars.items():
            ttk.Checkbutton(mode_frame, text=mode, variable=variable).pack(side="left", padx=(0, 5))
        ttk.Button(self.policy_panel, text="Apply limits", command=self.set_radio_policy).grid(row=1, column=3)
        self.policy_panel.columnconfigure(2, weight=1)
        ttk.Label(self.radio_card, textvariable=self.guest_policy_text, style="Muted.TLabel").pack(anchor="w", pady=(0, 10))

        tuning = ttk.Frame(self.radio_card, style="Card.TFrame")
        tuning.pack(fill="x")
        ttk.Label(tuning, text="Frequency (MHz)", style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        self.frequency_entry = ttk.Entry(tuning, textvariable=self.frequency_text, style="Dark.TEntry", width=15)
        self.frequency_entry.grid(row=1, column=0, padx=(0, 8))
        ttk.Label(tuning, text="Mode", style="Muted.TLabel").grid(row=0, column=1, sticky="w")
        self.radio_mode_combo = ttk.Combobox(tuning, textvariable=self.radio_mode_choice, values=tuple(MODE_CODES), state="readonly", width=9)
        self.radio_mode_combo.grid(row=1, column=1, padx=(0, 8))
        ttk.Label(tuning, textvariable=self.radio_frequency_text, style="Code.TLabel").grid(row=1, column=2, padx=(8, 8))
        self.frequency_apply_button = ttk.Button(tuning, text="Apply frequency", command=self.apply_frequency)
        self.frequency_apply_button.grid(row=1, column=3, padx=(0, 8))
        self.ptt_button = ttk.Button(tuning, text="TX", style="Transmit.TButton", command=self.toggle_ptt)
        self.ptt_button.grid(row=1, column=4)
        ttk.Label(tuning, textvariable=self.tx_source_text, style="Muted.TLabel").grid(row=1, column=5, padx=(8, 0))
        self.frequency_entry.bind("<Return>", lambda _event: self.apply_frequency())
        self.frequency_entry.bind("<MouseWheel>", self._frequency_wheel)
        self.frequency_entry.bind("<Button-4>", self._frequency_wheel)
        self.frequency_entry.bind("<Button-5>", self._frequency_wheel)
        self.radio_mode_combo.bind("<<ComboboxSelected>>", lambda _event: self.apply_mode())
        tuning.columnconfigure(0, weight=1)

        bands = ttk.Frame(self.radio_card, style="Card.TFrame")
        bands.pack(fill="x", pady=(6, 0))
        ttk.Label(bands, text="Band:", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        self.band_buttons: list[tuple[ttk.Button, int]] = []
        for label, mhz in (("160 m", 1.8), ("80 m", 3.5), ("40 m", 7.0), ("20 m", 14.0), ("15 m", 21.0), ("10 m", 28.0), ("6 m", 50.0)):
            button = ttk.Button(bands, text=label, width=6, command=lambda value=mhz: self.set_band(value))
            button.pack(side="left", padx=(0, 3))
            self.band_buttons.append((button, round(mhz * 1_000_000)))

        self.admin_tx_panel = ttk.Frame(self.radio_card, style="Card.TFrame")
        self.admin_tx_panel.pack(fill="x", pady=(6, 0))
        ttk.Label(self.admin_tx_panel, text="TX limit (sec):", style="Muted.TLabel").pack(side="left")
        ttk.Spinbox(self.admin_tx_panel, from_=1, to=600, width=6, textvariable=self.ptt_limit_text).pack(side="left", padx=(5, 8))
        ttk.Checkbutton(self.admin_tx_panel, text="Unlimited", variable=self.ptt_unlimited, command=self.set_tx_policy).pack(side="left")
        ttk.Button(self.admin_tx_panel, text="Apply", command=self.set_tx_policy).pack(side="left", padx=(8, 8))
        self.emergency_button = ttk.Button(self.admin_tx_panel, text="EMERGENCY TX OFF", style="TransmitOn.TButton", command=self.emergency_ptt_off)
        self.emergency_button.pack(side="right")

        audio = self._card(self.room_view)
        audio.pack(fill="x", pady=(0, 6))
        ttk.Label(audio, text="Audio link", style="Card.TLabel", font=("TkDefaultFont", 11, "bold")).pack(anchor="w")
        audio_grid = ttk.Frame(audio, style="Card.TFrame")
        audio_grid.pack(fill="x", pady=(8, 0))

        ttk.Label(audio_grid, textvariable=self.audio_input_label, style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        self.audio_input_combo = ttk.Combobox(audio_grid, textvariable=self.audio_input_device, state="readonly")
        self.audio_input_combo.grid(row=1, column=0, sticky="ew", padx=(0, 8))
        self.audio_input_combo.bind("<<ComboboxSelected>>", lambda _event: self._audio_device_changed())
        ttk.Label(audio_grid, text="Input gain", style="Muted.TLabel").grid(row=0, column=1, sticky="w")
        ttk.Scale(audio_grid, from_=0.0, to=1.5, variable=self.input_volume, command=self._set_input_gain, orient="horizontal", length=130).grid(row=1, column=1, padx=(0, 8))

        ttk.Label(audio_grid, textvariable=self.audio_output_label, style="Muted.TLabel").grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.audio_output_combo = ttk.Combobox(audio_grid, textvariable=self.audio_output_device, state="readonly")
        self.audio_output_combo.grid(row=3, column=0, sticky="ew", padx=(0, 8))
        self.audio_output_combo.bind("<<ComboboxSelected>>", lambda _event: self._audio_device_changed())
        ttk.Label(audio_grid, text="Output gain", style="Muted.TLabel").grid(row=2, column=1, sticky="w", pady=(8, 0))
        ttk.Scale(audio_grid, from_=0.0, to=1.5, variable=self.output_volume, command=self._set_output_gain, orient="horizontal", length=130).grid(row=3, column=1, padx=(0, 8))
        audio_grid.columnconfigure(0, weight=1)

        meters = ttk.Frame(audio, style="Card.TFrame")
        meters.pack(fill="x", pady=(10, 0))
        self.input_meter_canvas = tk.Canvas(meters, height=14, width=280, highlightthickness=0, bg="#d9d9d9")
        self.input_meter_canvas.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        ttk.Label(meters, textvariable=self.input_meter_text, style="Muted.TLabel", width=24).grid(row=0, column=1, sticky="w")
        self.output_meter_canvas = tk.Canvas(meters, height=14, width=280, highlightthickness=0, bg="#d9d9d9")
        self.output_meter_canvas.grid(row=1, column=0, sticky="ew", padx=(0, 10), pady=(5, 0))
        ttk.Label(meters, textvariable=self.output_meter_text, style="Muted.TLabel", width=24).grid(row=1, column=1, sticky="w", pady=(5, 0))
        meters.columnconfigure(0, weight=1)

        controls = ttk.Frame(self.room_view)
        controls.pack(fill="x")

        self.audio_button = ttk.Button(controls, text="Start two-way audio", style="Primary.TButton", command=self.toggle_audio)
        self.audio_button.pack(side="left")

    def _show_welcome(self) -> None:
        self.room_view.pack_forget()
        self.welcome_view.pack(fill="both", expand=True)

    def _show_room(self) -> None:
        self.welcome_view.pack_forget()
        self.room_view.pack(fill="both", expand=True)
        self.role_label.configure(text="Administrator" if self.role == "admin" else "Guest")
        self.code_text.set(self.room_code)
        if self.role == "admin":
            self.audio_input_label.set("Transceiver input (RX → guest)")
            self.audio_output_label.set("Transceiver output (guest → TX)")
        else:
            self.audio_input_label.set("Client input (IN → transceiver)")
            self.audio_output_label.set("Client output (RX → OUT)")
        self.audio_button.configure(text="Start two-way audio")
        self._update_radio_ui()
        self._load_audio_preferences()
        self.root.after(100, self._auto_start_audio)

    def _refresh_serial_ports(self) -> None:
        self.serial_ports = {
            f"{port.device} — {port.description}": port.device
            for port in sorted(list_ports.comports(), key=lambda item: item.device)
        }
        self.serial_combo["values"] = list(self.serial_ports)
        if self.serial_ports and self.serial_port.get() not in self.serial_ports:
            self.serial_port.set(next(iter(self.serial_ports)))
        self.radio_status_text.set("Select a USB CAT port" if self.serial_ports else "No serial ports found")

    def create_room(self) -> None:
        self._connect({"type": "create"})

    def join_room(self) -> None:
        code = self.join_code.get().strip().upper()
        if len(code) != 6:
            messagebox.showerror("Invalid code", "The room code must contain exactly six characters.")
            return
        self._connect({"type": "join", "code": code})

    def _connect(self, request: dict[str, str]) -> None:
        if self.socket_thread and self.socket_thread.is_alive():
            self.socket.close()
        self.pending_request = request
        self.status_text.set("Connecting…")
        url = self.server_url.get().strip()
        if not url.startswith(("ws://", "wss://")):
            self.status_text.set("Invalid server address")
            messagebox.showerror("Invalid server address", "The server address must start with ws:// or wss://.")
            return

        self.settings["serverUrl"] = url
        self._save_settings()

        if request.get("type") == "create" and self._is_local_relay_url(url):
            self.status_text.set("Checking local relay…")
            threading.Thread(target=self._ensure_local_relay, args=(url,), daemon=True).start()
            return

        self._open_socket(url)

    def _open_socket(self, url: str) -> None:
        self.status_text.set("Connecting…")
        self.socket = websocket.WebSocketApp(
            url,
            on_open=self._on_open,
            on_message=self._on_message,
            on_error=lambda _ws, error: self._event("connection_error", error),
            on_close=lambda _ws, code, reason: self._event("closed", (code, reason)),
        )
        self.socket_thread = threading.Thread(target=self.socket.run_forever, daemon=True)
        self.socket_thread.start()

    def _is_local_relay_url(self, url: str) -> bool:
        try:
            parsed = urlparse(url)
            host = (parsed.hostname or "").lower().rstrip(".")
            port = parsed.port or (443 if parsed.scheme.lower() == "wss" else 80)
            return host in {"localhost", "127.0.0.1", "::1"} and port == 3000
        except ValueError:
            return False

    def _relay_root(self) -> Path:
        if getattr(sys, "frozen", False):
            return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        return Path(__file__).resolve().parent.parent

    def _port_is_open(self, host: str = "127.0.0.1", port: int = 3000) -> bool:
        try:
            with socket.create_connection((host, port), timeout=0.25):
                return True
        except OSError:
            return False

    def _ensure_local_relay(self, url: str) -> None:
        if self._port_is_open():
            self._event("relay_ready", url)
            return

        relay_root = self._relay_root()
        bundled_node = relay_root / "node-runtime" / ("node.exe" if os.name == "nt" else "bin/node")
        node_executable = str(bundled_node) if bundled_node.is_file() else ""
        if not node_executable:
            node_executable = shutil.which("node.exe" if os.name == "nt" else "node") or ""
        if not node_executable:
            self._event("relay_error", "The bundled Node.js runtime is missing. Reinstall IcomShare or update to a complete release package.")
            return

        if not (relay_root / "package.json").is_file() or not (relay_root / "server" / "index.mjs").is_file():
            self._event("relay_error", "The IcomShare relay files are missing from this installation.")
            return

        try:
            process = subprocess.Popen(
                [node_executable, "server/index.mjs"], cwd=relay_root,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=(os.name != "nt"),
            )
        except (OSError, subprocess.SubprocessError) as error:
            self._event("relay_error", f"Could not start the relay: {error}")
            return

        self.relay_process = process
        self.relay_started_by_client = True
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            if self._port_is_open():
                self._event("relay_ready", url)
                return
            if process.poll() is not None:
                self._event("relay_error", "The bundled relay exited before port 3000 opened. Reinstall IcomShare or update to a complete release package.")
                self.relay_process = None
                self.relay_started_by_client = False
                return
            time.sleep(0.1)

        self._event("relay_error", "The relay did not open port 3000 within 10 seconds. Check the Node.js installation and relay logs.")

    def _stop_relay(self) -> None:
        process = self.relay_process
        if not process:
            return
        self.relay_process = None
        self.relay_started_by_client = False
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif process.poll() is None:
                os.killpg(process.pid, 15)
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, 9)
        except (OSError, subprocess.SubprocessError):
            if process.poll() is None:
                process.kill()

    def _on_open(self, ws: websocket.WebSocketApp) -> None:
        if self.pending_request:
            ws.send(json.dumps(self.pending_request))

    def _on_message(self, _ws: websocket.WebSocketApp, message: str | bytes) -> None:
        if isinstance(message, bytes):
            self._receive_audio(message)
            return
        try:
            self._event("message", json.loads(message))
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            self._event("connection_error", error)

    def _event(self, kind: str, value: object) -> None:
        if not self.closing:
            self.events.put((kind, value))

    def _drain_events(self) -> None:
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "message":
                    self._handle_message(value)  # type: ignore[arg-type]
                elif kind == "relay_ready":
                    self._open_socket(str(value))
                elif kind == "relay_error":
                    self.status_text.set("Local relay failed")
                    messagebox.showerror("Cannot start local relay", str(value))
                elif kind == "connection_error":
                    message = self._format_connection_error(value)
                    self.status_text.set("Connection error")
                    messagebox.showerror("Cannot connect to server", message)
                elif kind == "closed" and self.role:
                    self.status_text.set("Disconnected")
                    if self.radio:
                        radio = self.radio
                        self.radio = None
                        threading.Thread(target=radio.close, daemon=True).start()
                elif kind == "radio_result":
                    self._handle_radio_result(value)  # type: ignore[arg-type]
                elif kind == "radio_poll":
                    self._handle_radio_poll(value)  # type: ignore[arg-type]
                elif kind == "radio_poll_error":
                    self.radio_status_text.set(f"CAT temporarily unavailable: {value}")
                elif kind == "radio_error":
                    self.radio_connect_button.state(("!disabled",))
                    messagebox.showerror("IC-7300 CAT error", str(value))
        except queue.Empty:
            pass
        self.root.after(30, self._drain_events)

    def _handle_message(self, message: dict[str, object]) -> None:
        message_type = message.get("type")
        if message_type == "joined":
            self.role = str(message["role"])
            self.room_code = str(message["code"])
            self.status_text.set("Connected")
            self._show_room()
        elif message_type == "room-state":
            self.has_guest = bool(message.get("hasGuest"))
            self.peer_text.set("Participants: 2 / 2" if self.has_guest else "Waiting for guest")
            self.radio_allowed = bool(message.get("radioAllowed"))
            self.radio_available = bool(message.get("radioAvailable"))
            self.radio_frequency = int(message.get("radioFrequency") or 0)
            self.radio_mode = str(message.get("radioMode") or "USB")
            self.radio_transmitting = bool(message.get("radioTransmitting"))
            self.radio_transmitter = str(message.get("radioTransmitter") or "")
            if not self.radio_transmitting and self.ptt_timer is not None:
                self.root.after_cancel(self.ptt_timer)
                self.ptt_timer = None
            self.ptt_limit_seconds = int(message.get("pttLimitSeconds") or 0)
            self.ptt_unlimited.set(self.ptt_limit_seconds == 0)
            self.ptt_limit_text.set(str(self.ptt_limit_seconds or 15))
            self.radio_allowed_choice.set(self.radio_allowed)
            self.guest_min_frequency.set(f"{int(message.get('guestMinFrequency') or 100000) / 1_000_000:.6f}")
            self.guest_max_frequency.set(f"{int(message.get('guestMaxFrequency') or 200000000) / 1_000_000:.6f}")
            self.allowed_guest_modes = [str(mode) for mode in message.get("guestRadioModes") or MODE_CODES]
            for mode, variable in self.guest_mode_vars.items():
                variable.set(mode in self.allowed_guest_modes)
            self._update_radio_ui()
        elif message_type == "radio-command":
            if self.role == "admin":
                self._execute_radio_command(message.get("command") or {})
        elif message_type == "room-closed":
            messagebox.showinfo("Room closed", str(message.get("message", "The administrator closed the room.")))
            self.leave_room()
        elif message_type == "error":
            messagebox.showerror("IcomShare", str(message.get("message", "Unknown server error.")))

    def _can_control_radio(self) -> bool:
        return self.radio_available and (self.role == "admin" or self.radio_allowed)

    def _update_radio_ui(self) -> None:
        is_admin = self.role == "admin"
        if is_admin:
            self.admin_serial_panel.pack(fill="x", pady=(0, 10))
            self.policy_panel.pack(fill="x", pady=(8, 10))
            self.admin_tx_panel.pack(fill="x", pady=(6, 0))
        else:
            self.admin_serial_panel.pack_forget()
            self.policy_panel.pack_forget()
            self.admin_tx_panel.pack_forget()

        self.radio_allowed_choice.set(self.radio_allowed)
        self.guest_policy_text.set(
            f"Guest limits: {self.guest_min_frequency.get()}–{self.guest_max_frequency.get()} MHz; "
            f"modes {', '.join(self.allowed_guest_modes)}"
        )
        if self.radio_frequency:
            self.radio_frequency_text.set(f"{self.radio_frequency / 1_000_000:.6f} MHz")
            if self.root.focus_get() != self.frequency_entry:
                self.frequency_text.set(f"{self.radio_frequency / 1_000_000:.6f}")
        else:
            self.radio_frequency_text.set("---.------ MHz")
        self.radio_mode_choice.set(self.radio_mode)

        state = self._can_control_radio()
        self.frequency_entry.state(("!disabled",) if state else ("disabled",))
        self.frequency_apply_button.state(("!disabled",) if state else ("disabled",))
        for button, hz in self.band_buttons:
            allowed = state and (is_admin or self._guest_frequency_allowed(hz))
            button.state(("!disabled",) if allowed else ("disabled",))
        guest_modes = tuple(self.allowed_guest_modes)
        self.radio_mode_combo.configure(values=tuple(MODE_CODES) if is_admin else guest_modes, state="readonly" if state else "disabled")
        self.ptt_button.state(("!disabled",) if state else ("disabled",))
        if self.radio_transmitting:
            limit = "unlimited" if self.ptt_limit_seconds == 0 else f"limit {self.ptt_limit_seconds} sec"
            source = "guest" if self.radio_transmitter == "guest" else "administrator"
            self.radio_status_text.set(f"TRANSMITTING — {source} — {limit}")
            if self._local_ptt_active():
                self.ptt_button.configure(style="TransmitOn.TButton", text="TX ON")
            else:
                self.ptt_button.configure(style="Transmit.TButton", text="Take TX")
            self.tx_source_text.set(f"TX: {source.upper()}")
        elif self.radio_available:
            authorization = "Guest allowed" if self.radio_allowed else "Administrator only"
            self.radio_status_text.set(f"Connected — {self.radio_mode} — {authorization}")
            self.ptt_button.configure(text="TX")
            self.ptt_button.configure(style="Transmit.TButton")
            self.tx_source_text.set("TX: OFF")
        elif not is_admin or not self.radio:
            self.radio_status_text.set("Radio unavailable — waiting for administrator")
            self.tx_source_text.set("TX: OFF")
        elif is_admin:
            self.radio_status_text.set("Select and connect the USB CAT port")

    def toggle_radio(self) -> None:
        if self.radio and self.radio.connected:
            self.radio.close()
            self.radio = None
            self._handle_radio_result({"available": False, "transmitting": False})
            return
        try:
            device = self.serial_ports[self.serial_port.get()]
            baud = int(self.serial_baud.get())
        except (KeyError, ValueError):
            messagebox.showerror("IC-7300", "Select a valid USB CAT port and baud rate.")
            return
        self.radio_connect_button.state(("disabled",))
        self.radio_status_text.set("Connecting to IC-7300…")

        def connect() -> None:
            radio = IC7300(device, baud)
            try:
                radio.open()
                radio.set_ptt(False)
                frequency = radio.read_frequency()
                mode = radio.read_mode()
                self.radio = radio
                self._event("radio_result", {
                    "available": True,
                    "frequency": frequency,
                    "mode": mode,
                })
            except Exception as error:
                radio.close()
                self._event("radio_error", error)

        threading.Thread(target=connect, daemon=True).start()

    def read_radio(self) -> None:
        if self.role != "admin" or not self.radio or not self.radio.connected:
            return

        def read() -> None:
            try:
                assert self.radio
                self._event("radio_result", {
                    "available": True,
                    "frequency": self.radio.read_frequency(),
                    "mode": self.radio.read_mode(),
                })
            except Exception as error:
                self._event("radio_error", error)

        threading.Thread(target=read, daemon=True).start()

    def set_radio_permission(self) -> None:
        self._send_json({"type": "set-radio-allowed", "allowed": self.radio_allowed_choice.get()})

    def set_radio_policy(self) -> None:
        try:
            min_hz = round(float(self.guest_min_frequency.get()) * 1_000_000)
            max_hz = round(float(self.guest_max_frequency.get()) * 1_000_000)
        except ValueError:
            messagebox.showerror("Invalid limits", "Enter valid minimum and maximum frequencies in MHz.")
            return
        modes = [mode for mode, variable in self.guest_mode_vars.items() if variable.get()]
        if min_hz < 100_000 or max_hz > 200_000_000 or min_hz > max_hz:
            messagebox.showerror("Invalid limits", "The range must be ordered within 0.100000–200.000000 MHz.")
            return
        if not modes:
            messagebox.showerror("Invalid modes", "Select at least one modulation mode for the guest.")
            return
        self._send_json({"type": "set-radio-policy", "policy": {"minHz": min_hz, "maxHz": max_hz, "modes": modes}})

    def apply_radio_settings(self) -> None:
        self.apply_frequency()
        self.apply_mode()

    def apply_frequency(self) -> None:
        if not self._can_control_radio():
            return
        try:
            hz = round(float(self.frequency_text.get()) * 1_000_000)
            if not 100_000 <= hz <= 200_000_000:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid frequency", "Enter a frequency from 0.100000 to 200.000000 MHz.")
            return
        selected_mode = self.radio_mode_choice.get()
        if self.role == "guest":
            min_hz = round(float(self.guest_min_frequency.get()) * 1_000_000)
            max_hz = round(float(self.guest_max_frequency.get()) * 1_000_000)
            if hz < min_hz or hz > max_hz:
                messagebox.showerror("Frequency not allowed", f"Allowed guest range: {self.guest_min_frequency.get()}–{self.guest_max_frequency.get()} MHz.")
                return
        self._send_json({"type": "radio-command", "command": {"action": "set-frequency", "hz": hz}})

    def apply_mode(self) -> None:
        selected_mode = self.radio_mode_choice.get()
        if self.role == "guest":
            if selected_mode not in self.allowed_guest_modes:
                messagebox.showerror("Mode not allowed", "The administrator has not allowed this modulation mode.")
                return
        self._send_json({"type": "radio-command", "command": {"action": "set-mode", "mode": selected_mode}})

    def set_band(self, mhz: float) -> None:
        self.frequency_text.set(f"{mhz:.6f}")
        self.apply_frequency()

    def _frequency_wheel(self, event: tk.Event[tk.Misc]) -> str:
        if str(self.frequency_entry.cget("state")) == "disabled":
            return "break"
        try:
            hz = round(float(self.frequency_text.get()) * 1_000_000)
        except ValueError:
            return "break"
        if getattr(event, "num", 0) == 4 or getattr(event, "delta", 0) > 0:
            hz += 100
        else:
            hz -= 100
        hz = max(100_000, min(200_000_000, hz))
        self.frequency_text.set(f"{hz / 1_000_000:.6f}")
        self.apply_frequency()
        return "break"

    def set_tx_policy(self) -> None:
        if self.role != "admin":
            return
        try:
            seconds = 0 if self.ptt_unlimited.get() else int(self.ptt_limit_text.get())
            if seconds < 0 or seconds > 600:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid TX limit", "Enter a limit from 1 to 600 seconds or enable unlimited mode.")
            return
        self._send_json({"type": "set-tx-policy", "seconds": seconds})

    def emergency_ptt_off(self) -> None:
        self._cancel_ptt_timer()
        self._send_json({"type": "radio-command", "command": {"action": "ptt", "active": False}})

    def toggle_ptt(self) -> None:
        self.set_ptt(not self._local_ptt_active())

    def _local_ptt_active(self) -> bool:
        return self.radio_transmitting and self.radio_transmitter == self.role

    def set_ptt(self, active: bool) -> None:
        if not self._can_control_radio():
            return
        self.radio_transmitting = active
        self.radio_transmitter = self.role if active else ""
        self._update_radio_ui()
        if active and self.ptt_timer is None and self.ptt_limit_seconds > 0:
            self.ptt_timer = self.root.after(self.ptt_limit_seconds * 1000, self._ptt_timeout)
        elif not active and self.ptt_timer is not None:
            self._cancel_ptt_timer()
        self._send_json({"type": "radio-command", "command": {"action": "ptt", "active": active}})

    def _cancel_ptt_timer(self) -> None:
        if self.ptt_timer is not None:
            self.root.after_cancel(self.ptt_timer)
            self.ptt_timer = None

    def _ptt_timeout(self) -> None:
        self.ptt_timer = None
        self.set_ptt(False)

    def _execute_radio_command(self, command: object) -> None:
        if not isinstance(command, dict):
            return
        if not self.radio or not self.radio.connected:
            self._event("radio_error", "The IC-7300 USB CAT port is not connected on the administrator's computer.")
            return

        def execute() -> None:
            try:
                assert self.radio
                action = command.get("action")
                if action == "set-frequency":
                    self.radio.set_frequency(int(command["hz"]))
                    self._event("radio_result", {"frequency": self.radio.read_frequency()})
                elif action == "set-mode":
                    self.radio.set_mode(str(command["mode"]))
                    self._event("radio_result", {"mode": self.radio.read_mode()})
                elif action == "ptt":
                    active = bool(command["active"])
                    self.radio.set_ptt(active)
                    self._event("radio_result", {"transmitting": active})
            except Exception as error:
                self._event("radio_error", error)
                if command.get("action") == "ptt":
                    try:
                        assert self.radio
                        self.radio.set_ptt(False)
                        self._event("radio_result", {"transmitting": False})
                    except Exception:
                        pass

        threading.Thread(target=execute, daemon=True).start()

    def _handle_radio_result(self, state: dict[str, object]) -> None:
        if "available" in state:
            self.radio_available = bool(state["available"])
        if "frequency" in state:
            self.radio_frequency = int(state["frequency"] or 0)
        if "mode" in state:
            self.radio_mode = str(state["mode"] or "USB")
        if "transmitting" in state:
            self.radio_transmitting = bool(state["transmitting"])
        self.radio_connect_button.state(("!disabled",))
        self.radio_connect_button.configure(text="Disconnect IC-7300" if self.radio_available else "Connect IC-7300")
        self._update_radio_ui()
        self._publish_radio_state()

    def _handle_radio_poll(self, state: dict[str, object]) -> None:
        self.radio_frequency = int(state.get("frequency") or self.radio_frequency)
        self.radio_mode = str(state.get("mode") or self.radio_mode)
        self._update_radio_ui()
        self._publish_radio_state()

    def _radio_state_snapshot(self) -> dict[str, object]:
        return {
            "available": bool(self.radio and self.radio.connected),
            "frequency": self.radio_frequency,
            "mode": self.radio_mode,
            "transmitting": self.radio_transmitting,
        }

    def _publish_radio_state(self) -> None:
        if self.role != "admin":
            return
        self._send_json({"type": "radio-state", "radio": self._radio_state_snapshot()})

    def _send_json(self, value: dict[str, object]) -> None:
        if not self.socket or not self.socket.sock or not self.socket.sock.connected:
            messagebox.showerror("Not connected", "Connect to an IcomShare room first.")
            return
        with self.socket_send_lock:
            self.socket.send(json.dumps(value))

    def _refresh_audio_devices(self) -> None:
        try:
            devices = sd.query_devices()
        except (sd.PortAudioError, OSError) as error:
            if not self.audio_enabled:
                self.input_meter_text.set(f"Audio devices unavailable: {error}")
            return
        self.audio_input_devices = {"System default": None}
        self.audio_output_devices = {"System default": None}
        signature: list[str] = []
        for index, device in enumerate(devices):
            name = str(device["name"])
            signature.append(f"{name}:{int(device['max_input_channels'])}:{int(device['max_output_channels'])}")
            if int(device["max_input_channels"]) > 0:
                self.audio_input_devices.setdefault(name, index)
            if int(device["max_output_channels"]) > 0:
                self.audio_output_devices.setdefault(name, index)
        self.device_signature = "|".join(signature)
        self.audio_input_combo["values"] = list(self.audio_input_devices)
        self.audio_output_combo["values"] = list(self.audio_output_devices)
        if self.audio_input_device.get() not in self.audio_input_devices:
            self.audio_input_device.set("System default")
        if self.audio_output_device.get() not in self.audio_output_devices:
            self.audio_output_device.set("System default")

    def _refresh_device_list_periodically(self) -> None:
        if self.closing:
            return
        previous = self.device_signature
        self._refresh_audio_devices()
        if previous and self.device_signature != previous:
            self._load_audio_preferences()
            if self.audio_enabled:
                self._stop_audio()
                self.root.after(100, lambda: self._start_audio(show_error=False))
            elif self.role and self.socket:
                self.root.after(100, lambda: self._start_audio(show_error=False))
        self.root.after(2000, self._refresh_device_list_periodically)

    def _load_audio_preferences(self) -> None:
        if self.role not in ("admin", "guest"):
            return
        roles = self.settings.get("audio", {})
        prefs = roles.get(self.role, {}) if isinstance(roles, dict) else {}
        if isinstance(prefs, dict):
            input_name = str(prefs.get("input", self.audio_input_device.get()))
            output_name = str(prefs.get("output", self.audio_output_device.get()))
            if input_name in self.audio_input_devices:
                self.audio_input_device.set(input_name)
            if output_name in self.audio_output_devices:
                self.audio_output_device.set(output_name)
            try:
                self.input_gain = max(0.0, min(1.5, float(prefs.get("inputGain", 1.0))))
                self.output_gain = max(0.0, min(1.5, float(prefs.get("outputGain", 1.0))))
            except (TypeError, ValueError):
                self.input_gain = self.output_gain = 1.0
            self.input_volume.set(self.input_gain)
            self.output_volume.set(self.output_gain)

    def _save_settings(self) -> None:
        try:
            path = settings_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self.settings, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _save_audio_preferences(self) -> None:
        if self.role not in ("admin", "guest"):
            return
        audio = self.settings.setdefault("audio", {})
        if not isinstance(audio, dict):
            audio = {}
            self.settings["audio"] = audio
        audio[self.role] = {
            "input": self.audio_input_device.get(),
            "output": self.audio_output_device.get(),
            "inputGain": self.input_gain,
            "outputGain": self.output_gain,
        }
        self._save_settings()

    def _audio_device_changed(self) -> None:
        self._save_audio_preferences()
        if self.audio_enabled:
            self._stop_audio()
            self.root.after(100, lambda: self._start_audio(show_error=True))
        else:
            self._start_audio(show_error=True)

    def _auto_start_audio(self) -> None:
        if self.role and self.socket and not self.audio_enabled:
            self._start_audio(show_error=False)

    def _set_input_gain(self, value: str) -> None:
        self.input_gain = float(value)
        self._save_audio_preferences()

    def _set_output_gain(self, value: str) -> None:
        self.output_gain = float(value)
        self._save_audio_preferences()

    def toggle_audio(self) -> None:
        if self.audio_enabled:
            self._stop_audio()
        else:
            self._start_audio(show_error=True)

    def _draw_audio_meter(self, canvas: tk.Canvas, level: float, text: tk.StringVar, name: str) -> None:
        canvas.update_idletasks()
        width = max(40, canvas.winfo_width())
        height = max(12, canvas.winfo_height())
        active = level > 0.0005
        decibels = 20.0 * np.log10(max(level, 1e-6))
        ratio = max(0.0, min(1.0, (decibels + 60.0) / 60.0))
        canvas.delete("meter")
        canvas.create_rectangle(0, 0, width, height, fill="#6e2929", outline="#5b2020", tags="meter")
        if active:
            canvas.create_rectangle(0, 0, max(2, width * ratio), height, fill="#35a853", outline="", tags="meter")
            text.set(f"{name}: {decibels:>5.1f} dB")
        else:
            text.set(f"{name}: no signal")

    def _update_audio_meters(self) -> None:
        if self.closing:
            return
        self._draw_audio_meter(self.input_meter_canvas, self.input_level, self.input_meter_text, "Input")
        self._draw_audio_meter(self.output_meter_canvas, self.output_level, self.output_meter_text, "Output")
        self.root.after(100, self._update_audio_meters)

    def _poll_radio_periodically(self) -> None:
        if self.closing:
            return
        if self.role == "admin" and self.radio:
            self._publish_radio_state()
        if self.role == "admin" and self.radio and self.radio.connected and not self.radio_polling:
            self.radio_polling = True

            def poll() -> None:
                try:
                    assert self.radio
                    state = {"available": True, "frequency": self.radio.read_frequency(), "mode": self.radio.read_mode()}
                    self.last_radio_poll_error = ""
                    self._event("radio_poll", state)
                except Exception as error:
                    text = str(error)
                    if text != self.last_radio_poll_error:
                        self.last_radio_poll_error = text
                        self._event("radio_poll_error", text)
                finally:
                    self.radio_polling = False

            threading.Thread(target=poll, daemon=True).start()
        self.root.after(750, self._poll_radio_periodically)

    def _start_audio(self, show_error: bool = True) -> None:
        if self.audio_enabled:
            return
        try:
            input_device = self.audio_input_devices[self.audio_input_device.get()]
            output_device = self.audio_output_devices[self.audio_output_device.get()]
            self.input_stream = sd.RawInputStream(
                samplerate=SAMPLE_RATE,
                blocksize=BLOCK_SIZE,
                channels=1,
                dtype="int16",
                device=input_device,
                callback=self._input_callback,
            )
            self.output_stream = sd.RawOutputStream(
                samplerate=SAMPLE_RATE,
                blocksize=BLOCK_SIZE,
                channels=1,
                dtype="int16",
                device=output_device,
                callback=self._output_callback,
                latency="low",
            )
            self.output_stream.start()
            self.input_stream.start()
            self.audio_enabled = True
            self.audio_button.configure(text="Stop audio")
            self.status_text.set("Connected — two-way audio active")
            self.audio_input_combo.state(("disabled",))
            self.audio_output_combo.state(("disabled",))
            self._save_audio_preferences()
        except (sd.PortAudioError, ValueError, KeyError, OSError) as error:
            self._stop_audio()
            self.status_text.set("Connected — audio waiting for an available device")
            if show_error:
                messagebox.showerror("Audio device error", str(error))

    def _stop_audio(self) -> None:
        for stream in (self.input_stream, self.output_stream):
            if stream:
                try:
                    stream.stop()
                    stream.close()
                except sd.PortAudioError:
                    pass
        self.input_stream = None
        self.output_stream = None
        self.audio_enabled = False
        self.audio_button.configure(text="Start two-way audio")
        self.audio_input_combo.state(("!disabled",))
        self.audio_output_combo.state(("!disabled",))
        self.input_level = 0.0
        self.output_level = 0.0
        while True:
            try:
                self.playback_chunks.get_nowait()
            except queue.Empty:
                break

    def _input_callback(self, indata: object, _frames: int, _time: object, _status: sd.CallbackFlags) -> None:
        samples = np.frombuffer(indata, dtype=np.int16).astype(np.float64)
        samples *= self.input_gain
        np.clip(samples, -32768, 32767, out=samples)
        samples = samples.astype(np.int16)
        self.input_level = float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)) / 32768.0)
        if not self.socket or not self.socket.sock or not self.socket.sock.connected:
            return
        packet = struct.pack("<II", self.sequence, SAMPLE_RATE) + samples.tobytes()
        self.sequence = (self.sequence + 1) & 0xFFFFFFFF
        try:
            with self.socket_send_lock:
                self.socket.send(packet, websocket.ABNF.OPCODE_BINARY)
        except (BrokenPipeError, websocket.WebSocketConnectionClosedException):
            pass

    def _output_callback(self, outdata: object, frames: int, _time: object, _status: sd.CallbackFlags) -> None:
        needed = frames * 2
        data = b""
        try:
            data = self.playback_chunks.get_nowait()
        except queue.Empty:
            pass
        if len(data) < needed:
            data += b"\0" * (needed - len(data))
        samples = np.frombuffer(data[:needed], dtype=np.int16).astype(np.float64)
        samples *= self.output_gain
        np.clip(samples, -32768, 32767, out=samples)
        samples = samples.astype(np.int16)
        self.output_level = float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)) / 32768.0)
        outdata[:] = samples.tobytes()

    def _receive_audio(self, packet: bytes) -> None:
        if not self.audio_enabled or len(packet) < 10:
            return
        pcm = packet[8:]
        if len(pcm) % 2:
            pcm = pcm[:-1]
        if self.playback_chunks.full():
            try:
                self.playback_chunks.get_nowait()
            except queue.Empty:
                pass
        self.playback_chunks.put_nowait(pcm)

    def leave_room(self) -> None:
        self._stop_audio()
        if self.ptt_timer is not None:
            self.root.after_cancel(self.ptt_timer)
            self.ptt_timer = None
        if self.radio:
            self.radio.close()
            self.radio = None
        if self.socket:
            self.socket.close()
            self.socket = None
        self.role = None
        self.sequence = 0
        self.status_text.set("Not connected")
        self.peer_text.set("Waiting for the other participant")
        self._show_welcome()

    def close(self) -> None:
        self.closing = True
        self._stop_relay()
        self._stop_audio()
        if self.radio:
            self.radio.close()
            self.radio = None
        if self.socket:
            self.socket.close()
            self.socket = None
        self.root.destroy()

    def _format_connection_error(self, error: object) -> str:
        text = str(error)
        lower = text.lower()
        if "111" in text or "connection refused" in lower:
            host = self.server_url.get().strip()
            return (
                f"Cannot connect to the IcomShare relay at {host}.\n\n"
                "Make sure the relay server is running on the server computer. "
                "For a LAN connection, run `npm start` and use the server computer's IP address."
            )
        if "timed out" in lower or "timeout" in lower:
            return "The relay server did not respond in time. Check the address, port, firewall, and network connection."
        if "name or service" in lower or "nodename nor servname" in lower:
            return "The relay server hostname could not be resolved. Check the server address."
        return text

    def _has_connection_error(self) -> bool:
        return bool(self.status_text.get().startswith("Connection error:"))


def main() -> None:
    websocket.enableTrace(False)
    try:
        root = tk.Tk()
    except tk.TclError as error:
        raise SystemExit(f"Tkinter is unavailable: {error}") from error
    IcomShareClient(root)
    root.mainloop()


if __name__ == "__main__":
    main()