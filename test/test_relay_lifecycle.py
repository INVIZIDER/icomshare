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


if __name__ == "__main__":
    unittest.main()
