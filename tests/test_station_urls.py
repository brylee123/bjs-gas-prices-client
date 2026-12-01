"""Test official BJ's club URLs and their use by the client."""

from decimal import Decimal
import unittest
from unittest.mock import create_autospec, patch

from aiohttp import ClientSession

from bjs_gas_price_client import (
    GasPriceClient,
    InvalidStationURL,
    normalize_station_url,
)

FORT_WORTH_URL = "https://www.bjs.com/cl/fort%20worth/0265/"


class TestStationUrls(unittest.TestCase):
    def test_normalizes_encoded_space_without_changing_club_path(self):
        self.assertEqual(
            normalize_station_url(" https://bjs.com/cl/fort%20worth/265?test=1#gas "),
            FORT_WORTH_URL,
        )
        self.assertEqual(normalize_station_url(FORT_WORTH_URL), FORT_WORTH_URL)
        hyphenated_url = "https://www.bjs.com/cl/east-rutherford/0008/"
        self.assertEqual(normalize_station_url(hyphenated_url), hyphenated_url)

    def test_rejects_invalid_hosts_and_encoded_path_delimiters(self):
        invalid_urls = (
            "https://example.com/cl/fort%20worth/0265/",
            "https://www.bjs.com@other.example/cl/fort%20worth/0265/",
            "http://www.bjs.com/cl/fort%20worth/0265/",
            "https://www.bjs.com/cl/fort%2Fworth/0265/",
            "https://www.bjs.com/cl/fort%2520worth/0265/",
            "https://www.bjs.com/cl/fort%20worth/0000/",
        )
        for url in invalid_urls:
            with self.subTest(url=url), self.assertRaises(InvalidStationURL):
                normalize_station_url(url)


class TestStationLookup(unittest.IsolatedAsyncioTestCase):
    async def test_prices_use_club_number_and_readable_name(self):
        client = GasPriceClient(create_autospec(ClientSession, instance=True))
        payload = (
            '{"response":{"statusCode":0,"fuelPriceResponse":'
            '{"data":[{"sku":"1","price":2.879}]}}}'
        )
        with patch.object(client, "_async_get", return_value=payload) as get:
            station = await client.async_get_station(FORT_WORTH_URL)

        get.assert_awaited_once_with("https://eisapi.bjs.com/api/v1/fuelprice/clubnum/265")
        self.assertEqual(station.club_id, "265")
        self.assertEqual(station.name, "BJ's Fort Worth")
        self.assertEqual(station.regular, Decimal("2.879"))

    async def test_hours_preserve_the_official_club_path(self):
        client = GasPriceClient(create_autospec(ClientSession, instance=True))
        with patch.object(client, "_async_get_hours_from_page") as get_hours:
            self.assertIs(
                await client.async_get_fuel_hours("265", url=FORT_WORTH_URL),
                get_hours.return_value,
            )

        get_hours.assert_awaited_once_with(FORT_WORTH_URL, "265")
