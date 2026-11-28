"""A null character in the query string is refused with 422 before any route runs.

Postgres refuses a NUL in text, so without the guard a filter such as ``?status=%00`` reached
the database and the request failed with a 500.
"""

import httpx
import pytest
from httpx import ASGITransport

from app.main import create_app

PROJECT = "52382d8c-e141-4ace-9395-79c61e7fe45c"


async def _get(url: str) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=ASGITransport(app=create_app()), base_url="http://test"
    ) as client:
        return await client.get(url)


async def test_a_clean_query_passes() -> None:
    response = await _get("/health?q=ok")
    assert response.status_code == 200


@pytest.mark.parametrize("query", ["q=a%00b", "a%00=1", "q=%00"])
async def test_a_null_character_is_refused(query: str) -> None:
    response = await _get(f"/health?{query}")
    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert error["loc"][0] == "query"
    assert "null character" in error["msg"]


async def test_a_pmo_route_answers_in_its_own_shape() -> None:
    response = await _get(f"/projects/{PROJECT}/pmo/change-records?status=%00")
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "invalid_option"
    assert "status" in body["detail"]


async def test_the_refusal_does_not_echo_the_value() -> None:
    response = await _get("/platform/ai/usage?provider=secret%00")
    assert response.status_code == 422
    assert "secret" not in response.text
