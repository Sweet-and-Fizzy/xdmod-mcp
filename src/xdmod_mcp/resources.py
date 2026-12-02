"""Cluster names to XDMoD resource IDs, and the filters every per-user request carries."""

from __future__ import annotations

from xdmod_mcp.client import Client
from xdmod_mcp.config import Site


class UnknownCluster(Exception):
    def __init__(self, cluster: str, ambiguous: bool = False):
        if ambiguous:
            super().__init__(f"cluster '{cluster}' matches more than one XDMoD resource")
        else:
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
        names = [(str(row["name"]), str(row["id"])) for row in self._rows]
        exact = [i for n, i in names if n == name]
        if len(exact) == 1:
            return exact[0]
        loose = exact or [i for n, i in names if n.lower() == name.lower()]
        if len(loose) == 1:
            return loose[0]
        if loose:
            raise UnknownCluster(cluster, ambiguous=True)
        raise UnknownCluster(cluster)


def user_filters(username: str, resource_id: str) -> dict[str, list[str]]:
    """Exactly one username and one resource, by design: a per-user request names nothing else."""
    if not username or "," in username or not resource_id.isdigit():
        raise ValueError("a per-user request takes exactly one username and one resource")
    return {"username": [username], "resource": [resource_id]}
