from __future__ import annotations

import json
import os
import queue
import struct
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import numpy as np
import sounddevice as sd
import websocket
from serial.tools import list_ports

from client.ic7300 import IC7300, MODE_CODES

SAMPLE_RATE = 48_000
BLOCK_SIZE = 960  # 20 ms of mono PCM16
MODES = ("guest-listens", "admin-listens", "off")


class SoundShareClient:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("SoundShare")
        self.root.geometry("1040x900")
        self.root.minsize(860, 760)

        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.socket: websocket.WebSocketApp | None = None
        self.socket_thread: threading.Thread | None = None
        self.socket_send_lock = threading.Lock()
        self.pending_request: dict[str, str] | None = None
        self.role: str | None = None
        self.room_code = ""
        self.room_mode = "off"
        self.has_guest = False
        self.input_stream: sd.RawInputStream | None = None
        self.output_stream: sd.RawOutputStream | None = None
        self.playback_chunks: queue.Queue[bytes] = queue.Queue(maxsize=32)
        self.audio_enabled = False
        self.closing = False
        self.sequence = 0

        self.radio: IC7300 | None = None
        self.radio_allowed = False
        self.radio_available = False
        self.radio_frequency = 0
        self.radio_mode = "USB"
        self.radio_transmitting = False
        self.allowed_guest_modes = list(MODE_CODES)
        self.ptt_timer: str | None = None

        self.server_url = tk.StringVar(value=os.getenv("SOUNDSHARE_URL", "ws://localhost:3000/socket"))
        self.join_code = tk.StringVar()
        self.input_device = tk.StringVar()
        self.output_device = tk.StringVar()
        self.input_volume = tk.DoubleVar(value=100.0)
        self.output_volume = tk.DoubleVar(value=80.0)
        self.status_text = tk.StringVar(value="Not connected")
        self.peer_text = tk.StringVar(value="Waiting for another participant")
        self.mode_status = tk.StringVar(value="Transmission is off")
        self.code_text = tk.StringVar(value="------")
        self.meter_value = tk.DoubleVar(value=0.0)
        self.level_text = tk.StringVar(value="Silent")
        self.input_volume_text = tk.StringVar(value="100%")
        self.output_volume_text = tk.StringVar(value="80%")
        self.input_volume_value = 1.0
        self.output_volume_value = 0.8
        self.latest_level = 0.0
        self.input_volume.trace_add("write", self._sync_volumes)
        self.output_volume.trace_add("write", self._sync_volumes)

        self.input_devices: dict[str, int] = {}
        self.output_devices: dict[str, int] = {}
        self.serial_ports: dict[str, str] = {}
        self.serial_port = tk.StringVar()
        self.serial_baud = tk.StringVar(value="115200")
        self.frequency_text = tk.StringVar(value="14.074000")
        self.radio_mode_choice = tk.StringVar(value="USB")
        self.radio_allowed_choice = tk.BooleanVar(value=False)
        self.radio_status_text = tk.StringVar(value="IC-7300 not connected")
        self.radio_frequency_text = tk.StringVar(value="---.------ MHz")
        self.guest_min_frequency = tk.StringVar(value="0.100000")
        self.guest_max_frequency = tk.StringVar(value="200.000000")
        self.guest_mode_vars = {mode: tk.BooleanVar(value=True) for mode in MODE_CODES}
        self.guest_policy_text = tk.StringVar(value="Guest limits: 0.100000–200.000000 MHz; all modes")

        self._configure_style()
        self._build_ui()
        self._refresh_devices()
        self._refresh_serial_ports()
        self._show_welcome()
        self.root.after(30, self._drain_events)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _configure_style(self) -> None:
        self.root.configure(bg="#080b12")
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TFrame", background="#080b12")
        style.configure("Card.TFrame", background="#121722", relief="flat")
        style.configure("TLabel", background="#080b12", foreground="#f5f7fa", font=("Arial", 11))
        style.configure("Card.TLabel", background="#121722", foreground="#f5f7fa", font=("Arial", 11))
        style.configure("Muted.TLabel", background="#121722", foreground="#8f99aa", font=("Arial", 10))
        style.configure("Title.TLabel", background="#080b12", foreground="#f5f7fa", font=("Arial", 28, "bold"))
        style.configure("Accent.TLabel", background="#080b12", foreground="#84f4bb", font=("Arial", 10, "bold"))
        style.configure("Code.TLabel", background="#121722", foreground="#84f4bb", font=("Consolas", 20, "bold"))
        style.configure("TButton", background="#263143", foreground="#f5f7fa", borderwidth=0, padding=(14, 10), font=("Arial", 10, "bold"))
        style.map("TButton", background=[("active", "#34415a")])
        style.configure("Primary.TButton", background="#84f4bb", foreground="#07120c")
        style.map("Primary.TButton", background=[("active", "#9ff7cc")])
        style.configure("Transmit.TButton", background="#d95260", foreground="#ffffff")
        style.map("Transmit.TButton", background=[("active", "#f06a78")])
        style.configure("Mode.TRadiobutton", background="#121722", foreground="#f5f7fa", font=("Arial", 10, "bold"), padding=14)
        style.map("Mode.TRadiobutton", background=[("selected", "#1a2b24")])
        style.configure("Dark.TEntry", fieldbackground="#0b1018", foreground="#f5f7fa", insertcolor="#f5f7fa", borderwidth=1, relief="flat")
        style.configure("TCombobox", fieldbackground="#0b1018", foreground="#f5f7fa", background="#263143", arrowsize=16)
        style.configure("Horizontal.TProgressbar", troughcolor="#242b37", background="#84f4bb", thickness=8)

    def _build_ui(self) -> None:
        header = ttk.Frame(self.root, padding=(28, 18))
        header.pack(fill="x")
        ttk.Label(header, text="SOUNDSHARE", style="Accent.TLabel").pack(side="left")
        ttk.Label(header, text="PCM16 / 48 kHz / mono", style="TLabel").pack(side="right")

        self.content = ttk.Frame(self.root, padding=(34, 20))
        self.content.pack(fill="both", expand=True)
        self.welcome_view = ttk.Frame(self.content)
        self.room_view = ttk.Frame(self.content)
        self._build_welcome()
        self._build_room()

    def _card(self, parent: tk.Misc, **kwargs: object) -> ttk.Frame:
        return ttk.Frame(parent, style="Card.TFrame", padding=24, **kwargs)

    def _build_welcome(self) -> None:
        ttk.Label(self.welcome_view, text="Create a private, lossless audio room", style="Accent.TLabel").pack(anchor="w", pady=(12, 8))
        ttk.Label(self.welcome_view, text="Sound without compression.", style="Title.TLabel").pack(anchor="w")
        ttk.Label(self.welcome_view, text="You control the direction.", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            self.welcome_view,
            text="Raw PCM16 audio over WebSocket, with no noise suppression, echo cancellation, or automatic gain.",
            style="TLabel",
            wraplength=900,
        ).pack(anchor="w", pady=(16, 30))

        cards = ttk.Frame(self.welcome_view)
        cards.pack(fill="x")
        cards.columnconfigure((0, 1), weight=1)

        create_card = self._card(cards)
        create_card.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        ttk.Label(create_card, text="New room", style="Card.TLabel", font=("Arial", 16, "bold")).pack(anchor="w")
        ttk.Label(create_card, text="Create a six-character code and invite one guest.", style="Muted.TLabel", wraplength=360).pack(anchor="w", pady=(8, 28))
        ttk.Button(create_card, text="Create room", style="Primary.TButton", command=self.create_room).pack(fill="x")

        join_card = self._card(cards)
        join_card.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        ttk.Label(join_card, text="Join a room", style="Card.TLabel", font=("Arial", 16, "bold")).pack(anchor="w")
        ttk.Label(join_card, text="Enter the code provided by the room administrator.", style="Muted.TLabel", wraplength=360).pack(anchor="w", pady=(8, 10))
        code_entry = ttk.Entry(join_card, textvariable=self.join_code, style="Dark.TEntry", font=("Consolas", 13, "bold"))
        code_entry.pack(fill="x", pady=(0, 10))
        code_entry.bind("<KeyRelease>", lambda _event: self.join_code.set(self.join_code.get().upper()[:6]))
        ttk.Button(join_card, text="Join", command=self.join_room).pack(fill="x")

        server_card = self._card(self.welcome_view)
        server_card.pack(fill="x", pady=(20, 0))
        ttk.Label(server_card, text="Server WebSocket URL", style="Muted.TLabel").pack(anchor="w")
        ttk.Entry(server_card, textvariable=self.server_url, style="Dark.TEntry").pack(fill="x", pady=(7, 0))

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
        connection.pack(fill="x", pady=(20, 14))
        connection_grid = ttk.Frame(connection, style="Card.TFrame")
        connection_grid.pack(fill="x")
        ttk.Label(connection_grid, textvariable=self.status_text, style="Card.TLabel").pack(side="left")
        ttk.Label(connection_grid, textvariable=self.peer_text, style="Muted.TLabel").pack(side="right")

        self.mode_card = self._card(self.room_view)
        self.mode_card.pack(fill="x", pady=(0, 14))
        ttk.Label(self.mode_card, text="Audio direction (administrator only)", style="Card.TLabel", font=("Arial", 14, "bold")).pack(anchor="w")
        self.mode_var = tk.StringVar(value="off")
        modes = ttk.Frame(self.mode_card, style="Card.TFrame")
        modes.pack(fill="x", pady=(14, 0))
        for label, value in (
            ("Guest listens to me", "guest-listens"),
            ("I listen to guest", "admin-listens"),
            ("Transmission off", "off"),
        ):
            ttk.Radiobutton(modes, text=label, value=value, variable=self.mode_var, style="Mode.TRadiobutton", command=self.set_mode).pack(side="left", expand=True, fill="x", padx=5)

        self.guest_card = self._card(self.room_view)
        ttk.Label(self.guest_card, textvariable=self.mode_status, style="Card.TLabel", font=("Arial", 14, "bold")).pack(anchor="w")
        ttk.Label(self.guest_card, text="The administrator controls the audio direction.", style="Muted.TLabel").pack(anchor="w", pady=(7, 0))

        audio = ttk.Frame(self.room_view)
        audio.pack(fill="both", expand=True, pady=(0, 14))
        audio.columnconfigure((0, 1), weight=1)

        input_card = self._card(audio)
        input_card.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        ttk.Label(input_card, text="Audio input", style="Card.TLabel", font=("Arial", 14, "bold")).pack(anchor="w")
        ttk.Label(input_card, text="Microphone or audio interface", style="Muted.TLabel").pack(anchor="w", pady=(16, 6))
        self.input_combo = ttk.Combobox(input_card, textvariable=self.input_device, state="readonly")
        self.input_combo.pack(fill="x")
        ttk.Label(input_card, text="Transmission volume", style="Muted.TLabel").pack(anchor="w", pady=(18, 4))
        ttk.Scale(input_card, from_=0, to=200, variable=self.input_volume).pack(fill="x")
        ttk.Label(input_card, textvariable=self.input_volume_text, style="Card.TLabel").pack(anchor="e")

        output_card = self._card(audio)
        output_card.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        ttk.Label(output_card, text="Audio output", style="Card.TLabel", font=("Arial", 14, "bold")).pack(anchor="w")
        ttk.Label(output_card, text="Speakers, headphones, or audio interface", style="Muted.TLabel").pack(anchor="w", pady=(16, 6))
        self.output_combo = ttk.Combobox(output_card, textvariable=self.output_device, state="readonly")
        self.output_combo.pack(fill="x")
        ttk.Label(output_card, text="Listening volume", style="Muted.TLabel").pack(anchor="w", pady=(18, 4))
        ttk.Scale(output_card, from_=0, to=200, variable=self.output_volume).pack(fill="x")
        ttk.Label(output_card, textvariable=self.output_volume_text, style="Card.TLabel").pack(anchor="e")
        ttk.Progressbar(output_card, variable=self.meter_value, maximum=100).pack(fill="x", pady=(18, 5))
        ttk.Label(output_card, textvariable=self.level_text, style="Muted.TLabel").pack(anchor="w")

        self.radio_card = self._card(self.room_view)
        self.radio_card.pack(fill="x", pady=(0, 14))
        ttk.Label(self.radio_card, text="Icom IC-7300 remote control", style="Card.TLabel", font=("Arial", 14, "bold")).pack(anchor="w")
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
            text="Allow the connected guest to tune and transmit",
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
        ttk.Button(self.policy_panel, text="Apply guest limits", command=self.set_radio_policy).grid(row=1, column=3)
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
        self.apply_radio_button = ttk.Button(tuning, text="Set frequency / mode", command=self.apply_radio_settings)
        self.apply_radio_button.grid(row=1, column=2, padx=(0, 8))
        self.read_radio_button = ttk.Button(tuning, text="Read from radio", command=self.read_radio)
        self.read_radio_button.grid(row=1, column=3, padx=(0, 8))
        ttk.Label(tuning, textvariable=self.radio_frequency_text, style="Code.TLabel").grid(row=1, column=4, padx=(8, 8))
        self.ptt_button = ttk.Button(tuning, text="Hold to transmit", style="Transmit.TButton")
        self.ptt_button.grid(row=1, column=5)
        self.ptt_button.bind("<ButtonPress-1>", lambda _event: self.set_ptt(True))
        self.ptt_button.bind("<ButtonRelease-1>", lambda _event: self.set_ptt(False))
        tuning.columnconfigure(0, weight=1)

        controls = ttk.Frame(self.room_view)
        controls.pack(fill="x")

        self.audio_button = ttk.Button(controls, text="Start audio devices", style="Primary.TButton", command=self.toggle_audio)
        self.audio_button.pack(side="left")
        ttk.Button(controls, text="Refresh devices", command=self._refresh_devices).pack(side="left", padx=10)

    def _sync_volumes(self, *_args: object) -> None:
        input_percent = self.input_volume.get()
        output_percent = self.output_volume.get()
        self.input_volume_value = input_percent / 100.0
        self.output_volume_value = output_percent / 100.0
        self.input_volume_text.set(f"{round(input_percent)}%")
        self.output_volume_text.set(f"{round(output_percent)}%")

    def _show_welcome(self) -> None:
        self.room_view.pack_forget()
        self.welcome_view.pack(fill="both", expand=True)

    def _show_room(self) -> None:
        self.welcome_view.pack_forget()
        self.room_view.pack(fill="both", expand=True)
        self.role_label.configure(text=f"You are the {self.role}")
        self.code_text.set(self.room_code)
        self._update_radio_ui()

    def _refresh_devices(self) -> None:
        try:
            devices = sd.query_devices()
        except Exception as error:
            self.status_text.set(f"Device error: {error}")
            return
        self.input_devices = {
            f"{index}: {device['name']}": index
            for index, device in enumerate(devices)
            if int(device["max_input_channels"]) > 0
        }
        self.output_devices = {
            f"{index}: {device['name']}": index
            for index, device in enumerate(devices)
            if int(device["max_output_channels"]) > 0
        }
        self.input_combo["values"] = list(self.input_devices)
        self.output_combo["values"] = list(self.output_devices)
        if self.input_devices and self.input_device.get() not in self.input_devices:
            self.input_device.set(next(iter(self.input_devices)))
        if self.output_devices and self.output_device.get() not in self.output_devices:
            self.output_device.set(next(iter(self.output_devices)))

    def _refresh_serial_ports(self) -> None:
        self.serial_ports = {
            f"{port.device} — {port.description}": port.device
            for port in sorted(list_ports.comports(), key=lambda item: item.device)
        }
        self.serial_combo["values"] = list(self.serial_ports)
        if self.serial_ports and self.serial_port.get() not in self.serial_ports:
            self.serial_port.set(next(iter(self.serial_ports)))
        self.radio_status_text.set("Select a USB CAT port" if self.serial_ports else "No serial ports detected")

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
        self.status_text.set("Connecting...")
        url = self.server_url.get().strip()

        self.socket = websocket.WebSocketApp(
            url,
            on_open=self._on_open,
            on_message=self._on_message,
            on_error=lambda _ws, error: self._event("connection_error", error),
            on_close=lambda _ws, code, reason: self._event("closed", (code, reason)),
        )
        self.socket_thread = threading.Thread(target=self.socket.run_forever, daemon=True)
        self.socket_thread.start()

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
                elif kind == "connection_error":
                    self.status_text.set(f"Connection error: {value}")
                    messagebox.showerror("Connection error", str(value))
                elif kind == "closed" and self.role:
                    self.status_text.set("Disconnected")
                    if self.radio:
                        radio = self.radio
                        self.radio = None
                        threading.Thread(target=radio.close, daemon=True).start()
                elif kind == "radio_result":
                    self._handle_radio_result(value)  # type: ignore[arg-type]
                elif kind == "radio_error":
                    self.radio_connect_button.state(("!disabled",))
                    messagebox.showerror("IC-7300 CAT error", str(value))
        except queue.Empty:
            pass
        self.meter_value.set(self.latest_level)
        self.level_text.set(f"Input level: {self.latest_level:.0f}%" if self.latest_level else "Silent")
        self.root.after(30, self._drain_events)

    def _handle_message(self, message: dict[str, object]) -> None:
        message_type = message.get("type")
        if message_type == "joined":
            self.role = str(message["role"])
            self.room_code = str(message["code"])
            self.status_text.set("Connected")
            self._show_room()
        elif message_type == "room-state":
            self.room_mode = str(message.get("mode", "off"))
            self.has_guest = bool(message.get("hasGuest"))
            self.mode_var.set(self.room_mode)
            self.peer_text.set("Participants: 2 / 2" if self.has_guest else "Waiting for guest")
            self._update_mode_ui()
            self.radio_allowed = bool(message.get("radioAllowed"))
            self.radio_available = bool(message.get("radioAvailable"))
            self.radio_frequency = int(message.get("radioFrequency") or 0)
            self.radio_mode = str(message.get("radioMode") or "USB")
            self.radio_transmitting = bool(message.get("radioTransmitting"))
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
            messagebox.showerror("SoundShare", str(message.get("message", "Unknown server error.")))

    def _update_mode_ui(self) -> None:
        if self.role == "admin":
            self.mode_card.pack(fill="x", pady=(0, 14), before=self.guest_card)
            self.guest_card.pack_forget()
            labels = {
                "guest-listens": "Your microphone is sent to the guest.",
                "admin-listens": "The guest microphone is sent to you.",
                "off": "Transmission is off.",
            }
        else:
            self.mode_card.pack_forget()
            self.guest_card.pack(fill="x", pady=(0, 14))
            labels = {
                "guest-listens": "You are listening to the administrator.",
                "admin-listens": "The administrator is listening to you.",
                "off": "Transmission is off.",
            }
        self.mode_status.set(labels.get(self.room_mode, "Transmission is off."))

    def _can_control_radio(self) -> bool:
        return self.radio_available and (self.role == "admin" or self.radio_allowed)

    def _update_radio_ui(self) -> None:
        is_admin = self.role == "admin"
        if is_admin:
            self.admin_serial_panel.pack(fill="x", pady=(0, 10))
            self.policy_panel.pack(fill="x", pady=(8, 10))
        else:
            self.admin_serial_panel.pack_forget()
            self.policy_panel.pack_forget()

        self.radio_allowed_choice.set(self.radio_allowed)
        self.guest_policy_text.set(
            f"Guest limits: {self.guest_min_frequency.get()}–{self.guest_max_frequency.get()} MHz; "
            f"modes {', '.join(self.allowed_guest_modes)}"
        )
        if self.radio_frequency:
            self.radio_frequency_text.set(f"{self.radio_frequency / 1_000_000:.6f} MHz")
            self.frequency_text.set(f"{self.radio_frequency / 1_000_000:.6f}")
        else:
            self.radio_frequency_text.set("---.------ MHz")
        self.radio_mode_choice.set(self.radio_mode)

        state = self._can_control_radio()
        self.frequency_entry.state(("!disabled",) if state else ("disabled",))
        guest_modes = tuple(self.allowed_guest_modes)
        self.radio_mode_combo.configure(values=tuple(MODE_CODES) if is_admin else guest_modes, state="readonly" if state else "disabled")
        self.apply_radio_button.state(("!disabled",) if state else ("disabled",))
        self.read_radio_button.state(("!disabled",) if state and is_admin else ("disabled",))
        self.ptt_button.state(("!disabled",) if state else ("disabled",))
        if self.radio_transmitting:
            self.radio_status_text.set("TRANSMITTING — PTT active (15-second safety limit)")
            self.ptt_button.configure(text="Transmitting")
        elif self.radio_available:
            authorization = "Guest control enabled" if self.radio_allowed else "Administrator only"
            self.radio_status_text.set(f"IC-7300 connected — {self.radio_mode} — {authorization}")
            self.ptt_button.configure(text="Hold to transmit")
        elif not is_admin or not self.radio:
            self.radio_status_text.set("Radio unavailable — waiting for administrator")
        elif is_admin:
            self.radio_status_text.set("Select the USB CAT port and connect")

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
        self.radio_status_text.set("Connecting to IC-7300...")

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
            messagebox.showerror("Invalid limits", "The frequency range must be ordered within 0.100000–200.000000 MHz.")
            return
        if not modes:
            messagebox.showerror("Invalid modes", "Select at least one modulation mode for the guest.")
            return
        self._send_json({"type": "set-radio-policy", "policy": {"minHz": min_hz, "maxHz": max_hz, "modes": modes}})

    def apply_radio_settings(self) -> None:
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
                messagebox.showerror("Frequency not allowed", f"Allowed guest range is {self.guest_min_frequency.get()}–{self.guest_max_frequency.get()} MHz.")
                return
            if selected_mode not in self.allowed_guest_modes:
                messagebox.showerror("Mode not allowed", "The administrator has not allowed this modulation mode.")
                return
        self._send_json({"type": "radio-command", "command": {"action": "set-frequency", "hz": hz}})
        self._send_json({"type": "radio-command", "command": {"action": "set-mode", "mode": selected_mode}})

    def set_ptt(self, active: bool) -> None:
        if active and self.ptt_timer is None:
            self.ptt_timer = self.root.after(15_000, self._ptt_timeout)
        elif not active and self.ptt_timer is not None:
            self.root.after_cancel(self.ptt_timer)
            self.ptt_timer = None
        self._send_json({"type": "radio-command", "command": {"action": "ptt", "active": active}})

    def _ptt_timeout(self) -> None:
        self.ptt_timer = None
        messagebox.showwarning("PTT safety timeout", "Transmission was stopped after 15 seconds.")
        self.set_ptt(False)

    def _execute_radio_command(self, command: object) -> None:
        if not isinstance(command, dict):
            return
        if not self.radio or not self.radio.connected:
            self._event("radio_error", "The IC-7300 CAT port is not connected on the administrator computer.")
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
        self._send_json({"type": "radio-state", "radio": state})

    def set_mode(self) -> None:
        self._send_json({"type": "set-mode", "mode": self.mode_var.get()})

    def _send_json(self, value: dict[str, object]) -> None:
        if not self.socket or not self.socket.sock or not self.socket.sock.connected:
            messagebox.showerror("Not connected", "Connect to a SoundShare room first.")
            return
        with self.socket_send_lock:
            self.socket.send(json.dumps(value))

    def _is_sender(self) -> bool:
        return (self.role == "admin" and self.room_mode == "guest-listens") or (
            self.role == "guest" and self.room_mode == "admin-listens"
        )

    def toggle_audio(self) -> None:
        if self.audio_enabled:
            self._stop_audio()
        else:
            self._start_audio()

    def _start_audio(self) -> None:
        try:
            input_index = self.input_devices[self.input_device.get()]
            output_index = self.output_devices[self.output_device.get()]
            self.input_stream = sd.RawInputStream(
                samplerate=SAMPLE_RATE,
                blocksize=BLOCK_SIZE,
                device=input_index,
                channels=1,
                dtype="int16",
                callback=self._input_callback,
            )
            self.output_stream = sd.RawOutputStream(
                samplerate=SAMPLE_RATE,
                blocksize=BLOCK_SIZE,
                device=output_index,
                channels=1,
                dtype="int16",
                callback=self._output_callback,
                latency="low",
            )
            self.output_stream.start()
            self.input_stream.start()
            self.audio_enabled = True
            self.audio_button.configure(text="Stop audio devices")
            self.status_text.set("Connected — audio ready")
        except (KeyError, sd.PortAudioError, ValueError) as error:
            self._stop_audio()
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
        self.meter_value.set(0.0)
        self.level_text.set("Silent")
        self.audio_button.configure(text="Start audio devices")

    def _input_callback(self, indata: object, _frames: int, _time: object, _status: sd.CallbackFlags) -> None:
        samples = np.frombuffer(indata, dtype=np.int16).astype(np.float32)
        gain = self.input_volume_value
        samples = np.clip(samples * gain, -32768, 32767).astype(np.int16)
        rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2)))
        level = min(100.0, rms / 32768.0 * 360.0)
        self.latest_level = level

        if not self._is_sender() or not self.socket or not self.socket.sock or not self.socket.sock.connected:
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
        samples = np.frombuffer(data[:needed], dtype=np.int16).astype(np.float32)
        samples = np.clip(samples * self.output_volume_value, -32768, 32767).astype(np.int16)
        outdata[:] = samples.tobytes()

    def _receive_audio(self, packet: bytes) -> None:
        if not self.audio_enabled or len(packet) < 9 or self._is_sender():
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
        self.sequence = 0
        self.status_text.set("Not connected")
        self.peer_text.set("Waiting for another participant")
        self._show_welcome()

    def close(self) -> None:
        self.closing = True
        self._stop_audio()
        if self.radio:
            self.radio.close()
            self.radio = None
        if self.socket:
            self.socket.close()
            self.socket = None
        self.root.destroy()


def main() -> None:
    websocket.enableTrace(False)
    try:
        root = tk.Tk()
    except tk.TclError as error:
        raise SystemExit(f"Tkinter is unavailable: {error}") from error
    SoundShareClient(root)
    root.mainloop()


if __name__ == "__main__":
    main()