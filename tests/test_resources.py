from dataclasses import replace

import pytest

from xdmod_mcp.resources import Resources, UnknownCluster, user_filters


def test_user_filters_are_one_username_and_one_resource():
    assert user_filters("jsmith", "3") == {"username": ["jsmith"], "resource": ["3"]}


def test_an_unmapped_cluster_names_itself(site, public_resources_client):
    with pytest.raises(UnknownCluster, match="pitzer"):
        Resources(site, public_resources_client).resource_id("pitzer")


def test_a_mapped_resource_missing_from_xdmod_names_the_cluster(site, public_resources_client):
    with pytest.raises(UnknownCluster, match="owens"):
        Resources(replace(site, clusters={"owens": "nowhere"}), public_resources_client).resource_id("owens")


def test_cluster_maps_to_resource_id_case_insensitively(site, public_resources_client):
    assert Resources(site, public_resources_client).resource_id("owens") == "1"
    assert Resources(replace(site, clusters={"owens": "Frearson"}), public_resources_client).resource_id("owens") == "1"


def test_the_resource_dimension_is_fetched_once_per_instance(site):
    from helpers import fixture, recorder
    from xdmod_mcp.client import Client

    seen = []
    r = Resources(site, Client("https://x", None, transport=recorder(seen, fixture("get_dimension_resource.json"))))
    r.resource_id("owens"); r.resource_id("owens")
    assert len(seen) == 1 and seen[0].url.params["public_user"] == "true"
