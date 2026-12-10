import os

os.environ.setdefault("DISPLAY", ":0")

import inspect
import unittest

from client.main import IcomShareClient


class RelayLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = IcomShareClient.__new__(IcomShareClient)

    def test_recognizes_only_local_port_3000(self) -> None:
        self.assertTrue(self.client._is_local_relay_url("ws://localhost:3000/socket"))
        self.assertTrue(self.client._is_local_relay_url("ws://127.0.0.1:3000/socket"))
        self.assertTrue(self.client._is_local_relay_url("ws://[::1]:3000/socket"))

    def test_does_not_start_relay_for_guest_or_remote_server(self) -> None:
        self.assertFalse(self.client._is_local_relay_url("ws://192.168.1.20:3000/socket"))
        self.assertFalse(self.client._is_local_relay_url("ws://localhost:3001/socket"))

    def test_radio_snapshot_contains_complete_control_state(self) -> None:
        class ConnectedRadio:
            connected = True

        self.client.radio = ConnectedRadio()
        self.client.radio_frequency = 4_625_000
        self.client.radio_mode = "USB"
        self.client.radio_transmitting = True

        self.assertEqual(
            self.client._radio_state_snapshot(),
            {
                "available": True,
                "frequency": 4_625_000,
                "mode": "USB",
                "transmitting": True,
            },
        )

    def test_local_ptt_state_tracks_transmitter_owner(self) -> None:
        self.client.role = "guest"
        self.client.radio_transmitting = True
        self.client.radio_transmitter = "admin"
        self.assertFalse(self.client._local_ptt_active())

        self.client.radio_transmitter = "guest"
        self.assertTrue(self.client._local_ptt_active())

    def test_room_ui_state_variables_are_initialized(self) -> None:
        source = inspect.getsource(IcomShareClient.__init__)
        for name in (
            "tx_source_text",
            "audio_input_device",
            "audio_output_device",
            "audio_input_label",
            "audio_output_label",
            "input_volume",
            "output_volume",
            "input_meter_text",
            "output_meter_text",
            "ptt_limit_text",
            "ptt_unlimited",
        ):
            self.assertIn(f"self.{name} =", source)


if __name__ == "__main__":
    unittest.main()
