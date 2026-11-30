# BJ's Gas Price Client

An async client for the fuel-price JSON endpoint used by BJ's official gas page. Pass an existing aiohttp session to `GasPriceClient` and await `async_get_station(url)` with an official BJ's club URL. The returned record includes regular, premium, and diesel as `Decimal` values in USD per gallon. An unpublished grade is `None`.

The client also exposes `async_get_club_directory()` for state and club discovery. It uses BJ's website endpoints, which have no published API contract.

Used by [BJ's Gas Prices for Home Assistant](https://github.com/brylee123/bjs-gas-prices).
