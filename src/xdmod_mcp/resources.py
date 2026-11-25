"""Cluster names to XDMoD resource IDs, and the filters every per-user request carries."""

from __future__ import annotations

from xdmod_mcp.client import Client
from xdmod_mcp.config import Site


class UnknownCluster(Exception):
    def __init__(self, cluster: str):
        super().__init__(f"unknown cluster '{cluster}'")
        self.cluster = cluster


class Resources:
    def __init__(self, site: Site, client: Client):
        self._site = site
        self._client = client
        self._rows: list[dict] | None = None

    def resource_id(self, cluster: str) -> str:
        name = self._site.clusters.get(cluster)
        if name is None:
            raise UnknownCluster(cluster)
        if self._rows is None:
            self._rows = self._client.public.dimension_values("Jobs", "resource")
        for row in self._rows:
            if str(row["name"]).lower() == name.lower():
                return str(row["id"])
        raise UnknownCluster(cluster)


def user_filters(username: str, resource_id: str) -> dict[str, list[str]]:
    """Exactly one username and one resource. XDMoD ANDs across dimensions but ORs within
    one, so a list of resources next to a username could reach another account."""
    return {"username": [username], "resource": [resource_id]}
