import pytest

from xdmod_mcp.client import Client
from xdmod_mcp.config import Site
from helpers import body, fixture


@pytest.fixture
def site() -> Site:
    return Site(url="https://x", name="Test", clusters={"owens": "frearson"})


@pytest.fixture
def public_resources_client() -> Client:
    return Client("https://x", None, transport=body(fixture("get_dimension_resource.json")))
