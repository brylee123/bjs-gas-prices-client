# BJ's Gas Price Client

An async client for the fuel-price JSON endpoint used by BJ's official gas page. Pass an existing aiohttp session to `GasPriceClient` and await `async_get_station(url)` with an official BJ's club URL. The returned record includes regular, premium, and diesel as `Decimal` values in USD per gallon. An unpublished grade is `None`.

The client also exposes `async_get_club_directory()` for state and club discovery. Use `async_filter_fuel_clubs(clubs)` to check which clubs have published fuel prices, and `async_get_fuel_hours(number, url=club_url)` for the posted weekly fuel schedule. The client uses BJ's website endpoints, which have no published API contract.

Used by [BJ's Gas Prices for Home Assistant](https://github.com/brylee123/bjs-gas-prices).

## Disclaimer

This is an unofficial community project. It is not affiliated with, endorsed by, or sponsored by BJ’s Wholesale Club, Inc. BJ’s and its marks belong to their respective owners. Prices and hours are provided for reference and may differ from what the station posts.
