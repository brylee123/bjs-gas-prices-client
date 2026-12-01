"""Fetch fuel prices from BJ's official gas service."""

from asyncio import Semaphore, TimeoutError, gather
from dataclasses import dataclass
from decimal import Decimal
import json
import re
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout

from .hours import FuelHours, decode_fuel_hours

_HOSTS = {"www.bjs.com", "bjs.com"}
_CLUB_PATH = re.compile(r"/cl/([a-z0-9]+(?:(?:-|%20)[a-z0-9]+)*)/([0-9]{1,8})/?")
_API = "https://eisapi.bjs.com/api/v1/fuelprice/clubnum"
_GRADES = {"1": "regular", "3": "premium", "4": "diesel"}
_DIRECTORY_API = (
    "https://api.bjs.com/digital/live/apis/v1.0/clublocatorpage/statetowns/10201"
)
_TIMEOUT = ClientTimeout(total=20)
_FUEL_CHECK_TIMEOUT = ClientTimeout(total=5)
_FUEL_CHECK_CONCURRENCY = 6


class GasPriceError(Exception):
    """Base exception for price lookups."""


class InvalidStationURL(GasPriceError):
    """The URL is outside the supported club URL format."""


class StationDataError(GasPriceError):
    """The response is missing usable fuel prices."""


class NoFuelPrices(StationDataError):
    """BJ's has no currently published price for this club."""


class StationConnectionError(GasPriceError):
    """The fuel price request failed."""


@dataclass(frozen=True)
class StationPrices:
    """The club's published prices in USD per gallon."""

    club_id: str
    name: str
    regular: Decimal | None
    premium: Decimal | None
    diesel: Decimal | None


def normalize_station_url(url: str) -> str:
    """Validate a BJ's club URL and normalize variants for storage."""
    try:
        parts = urlsplit(url.strip())
    except ValueError as err:
        raise InvalidStationURL("Invalid club URL") from err

    match = _CLUB_PATH.fullmatch(parts.path)
    if parts.scheme != "https" or parts.netloc.lower() not in _HOSTS or not match:
        raise InvalidStationURL("Expected an HTTPS club page URL on bjs.com")
    slug, number = match.groups()
    club_id = int(number)
    if not club_id:
        raise InvalidStationURL("Expected a positive club number")
    return f"https://www.bjs.com/cl/{slug}/{club_id:04d}/"


def _decode_prices(body: str) -> dict[str, Decimal]:
    """Read supported grades without converting prices through a float."""
    try:
        payload = json.loads(body, parse_float=Decimal)["response"]
        if payload["statusCode"] != 0:
            raise StationConnectionError("BJ's returned an unsuccessful response")
        rows = payload["fuelPriceResponse"]["data"]
    except (ValueError, KeyError, TypeError) as err:
        raise StationDataError("Unexpected BJ's fuel price response") from err
    if not isinstance(rows, list):
        raise StationDataError("Unexpected BJ's fuel price list")

    prices: dict[str, Decimal] = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(sku := row.get("sku"), str):
            continue
        price = row.get("price")
        if sku not in _GRADES or type(price) not in (Decimal, int):
            continue
        amount = Decimal(price)
        if amount.is_finite() and 0 < amount < 1000:
            prices[_GRADES[sku]] = amount.quantize(Decimal("0.001"))
    if not prices:
        raise NoFuelPrices("No published fuel prices were found for this club")
    return prices


@dataclass(frozen=True)
class Club:
    """A club listed in BJ's directory."""

    number: str
    name: str


@dataclass(frozen=True)
class ClubState:
    """Clubs in one state."""

    code: str
    name: str
    clubs: tuple[Club, ...]


def _decode_directory(body: str) -> tuple[ClubState, ...]:
    """Read the locator's state and club records."""
    try:
        rows = json.loads(body)["clubLocatorStateTownList"]
        states = []
        for row in rows:
            clubs = []
            for town in row["Towns"]:
                number, _, name = town.partition("|")
                if re.fullmatch(r"[0-9]{1,8}", number) and int(number) and name.strip():
                    clubs.append(Club(str(int(number)), name.strip()))
            if clubs:
                states.append(ClubState(row["StateCode"], row["StateName"], tuple(clubs)))
    except (ValueError, KeyError, TypeError, AttributeError) as err:
        raise StationDataError("Unexpected BJ's club directory response") from err
    if not states:
        raise StationDataError("No clubs were found in BJ's directory")
    return tuple(states)


class GasPriceClient:
    """Use a caller-owned asynchronous HTTP session."""

    def __init__(self, session: ClientSession) -> None:
        self._session = session

    async def async_get_club_directory(self) -> tuple[ClubState, ...]:
        """Fetch BJ's state and club list."""
        return _decode_directory(await self._async_get(_DIRECTORY_API))

    async def async_filter_fuel_clubs(
        self, clubs: tuple[Club, ...]
    ) -> tuple[tuple[Club, ...], bool]:
        """Return clubs with published prices and whether every check completed."""
        slots = Semaphore(_FUEL_CHECK_CONCURRENCY)

        async def has_fuel(club: Club) -> bool | None:
            async with slots:
                try:
                    _decode_prices(
                        await self._async_get(
                            f"{_API}/{club.number}", timeout=_FUEL_CHECK_TIMEOUT
                        )
                    )
                except NoFuelPrices:
                    return False
                except GasPriceError:
                    return None
            return True

        results = await gather(*(has_fuel(club) for club in clubs))
        return (
            tuple(club for club, found in zip(clubs, results) if found is True),
            None not in results,
        )

    async def async_get_fuel_hours(
        self, number: str, *, url: str | None = None, name: str | None = None
    ) -> FuelHours:
        """Read the official club page's fuel schedule and time zone."""
        if not re.fullmatch(r"[0-9]{1,8}", number) or not int(number):
            raise StationDataError("Expected a positive club number")
        club_id = int(number)
        fallback = f"https://www.bjs.com/cl/club/{club_id:04d}/"
        if url is not None:
            url = normalize_station_url(url)
            if int(url.split("/")[-2]) != club_id:
                raise StationDataError("The URL does not match the requested club")
        elif name:
            slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
            if slug:
                url = f"https://www.bjs.com/cl/{slug}/{club_id:04d}/"

        if url and url != fallback:
            try:
                return await self._async_get_hours_from_page(url, str(club_id))
            except StationDataError:
                pass
        return await self._async_get_hours_from_page(fallback, str(club_id))

    async def _async_get_hours_from_page(self, url: str, club_id: str) -> FuelHours:
        html = await self._async_get(url)
        try:
            return decode_fuel_hours(html, club_id)
        except (ValueError, KeyError, TypeError, AttributeError) as err:
            raise StationDataError("BJ's fuel hours could not be verified") from err

    async def async_get_station(self, url: str) -> StationPrices:
        """Fetch prices from the club number in an official BJ's URL."""
        slug, number = normalize_station_url(url).split("/")[-3:-1]
        name = slug.replace("%20", " ").replace("-", " ").title()
        return await self.async_get_club_prices(number, name)

    async def async_get_club_prices(self, number: str, name: str) -> StationPrices:
        """Fetch prices by club number and preserve the supplied club name."""
        if not re.fullmatch(r"[0-9]{1,8}", number) or not int(number):
            raise StationDataError("Expected a positive club number")
        club_id = str(int(number))
        prices = _decode_prices(await self._async_get(f"{_API}/{club_id}"))
        return StationPrices(
            club_id=club_id,
            name=f"BJ's {name}",
            regular=prices.get("regular"),
            premium=prices.get("premium"),
            diesel=prices.get("diesel"),
        )

    async def _async_get(self, url: str, *, timeout: ClientTimeout = _TIMEOUT) -> str:
        """Fetch a response from a known BJ's endpoint."""
        try:
            async with self._session.get(
                url, timeout=timeout, allow_redirects=False
            ) as response:
                if response.status in (404, 410):
                    raise StationDataError("BJ's could not find the requested data")
                if response.status != 200:
                    raise StationConnectionError(
                        f"BJ's service returned HTTP {response.status}"
                    )
                return await response.text()
        except (ClientError, TimeoutError, UnicodeError) as err:
            raise StationConnectionError("Could not read BJ's response") from err
