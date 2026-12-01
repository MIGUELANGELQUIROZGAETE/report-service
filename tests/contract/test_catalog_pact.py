"""Pact del consumidor report-worker hacia el proveedor catalog-api.

Genera `pacts/report-worker-catalog-api.json`. Solo se especifica lo que el worker usa.
"""

from pathlib import Path

import httpx
import pytest

pytest.importorskip("pact", reason="pact-python no está instalado para esta plataforma")
from pact import Pact, match  # noqa: E402

from report_service.clients import CatalogClient  # noqa: E402

PACTS_DIR = Path(__file__).resolve().parents[2] / "pacts"
JSON = "application/json"


@pytest.fixture(scope="module")
def catalog_mock():
    pact = Pact("report-worker", "catalog-api").with_specification("V4")
    (
        pact.upon_receiving("una consulta de un producto existente")
        .given("el producto 1 existe")
        .with_request("GET", "/api/products/1")
        .will_respond_with(200)
        .with_body(
            {
                "success": True,
                "data": {"id": match.int(1), "name": match.str("Teclado mecánico")},
            },
            content_type=JSON,
        )
    )
    (
        pact.upon_receiving("una consulta de un producto inexistente")
        .given("el producto 999 no existe")
        .with_request("GET", "/api/products/999")
        .will_respond_with(404)
        .with_body(
            {"success": False, "message": match.str("Product not found"), "data": None},
            content_type=JSON,
        )
    )
    with pact.serve() as server:  # al salir verifica que se usaron todas las interacciones
        yield server
    pact.write_file(PACTS_DIR, overwrite=True)


def test_obtiene_el_nombre_de_un_producto_existente(catalog_mock):
    client = CatalogClient(str(catalog_mock.url), timeout=3)

    assert client.product_name(1) == "Teclado mecánico"


def test_producto_inexistente_falla_con_404(catalog_mock):
    client = CatalogClient(str(catalog_mock.url), timeout=3)

    with pytest.raises(httpx.HTTPStatusError) as error:
        client.product_name(999)

    assert error.value.response.status_code == 404
