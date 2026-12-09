import unittest

from client.ic7300 import bcd_to_frequency, frequency_to_bcd


class IC7300EncodingTests(unittest.TestCase):
    def test_frequency_bcd_round_trip(self) -> None:
        values = (100_000, 1_840_000, 14_074_000, 145_500_000)
        for value in values:
            self.assertEqual(bcd_to_frequency(frequency_to_bcd(value)), value)

    def test_rejects_frequency_outside_cat_range(self) -> None:
        with self.assertRaises(ValueError):
            frequency_to_bcd(99_999)
        with self.assertRaises(ValueError):
            frequency_to_bcd(200_000_001)


if __name__ == "__main__":
    unittest.main()
