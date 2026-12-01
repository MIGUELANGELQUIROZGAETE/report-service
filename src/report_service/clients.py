"""Clientes HTTP de catalog-api y order-api (con timeout)."""

import datetime as dt
from decimal import Decimal

import httpx
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class Order(BaseModel):
    """Campos de una orden de order-api que usa el reporte (el resto se ignora)."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: int
    product_id: int
    quantity: int
    total: Decimal
    created_at: dt.datetime


class CatalogClient:
    def __init__(self, base_url: str, timeout: float):
        self._http = httpx.Client(base_url=base_url, timeout=timeout)

    def product_name(self, product_id: int) -> str:
        response = self._http.get(f"/api/products/{product_id}")
        response.raise_for_status()
        return response.json()["data"]["name"]

    def close(self) -> None:
        self._http.close()


class OrderClient:
    def __init__(self, base_url: str, timeout: float):
        self._http = httpx.Client(base_url=base_url, timeout=timeout)

    def orders_since(self, since: dt.datetime) -> list[Order]:
        response = self._http.get("/api/orders", params={"since": since.isoformat()})
        response.raise_for_status()
        return [Order.model_validate(item) for item in response.json()]

    def close(self) -> None:
        self._http.close()
