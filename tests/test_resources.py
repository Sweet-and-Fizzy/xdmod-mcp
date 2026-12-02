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


def _client_with(names):
    import json

    from helpers import body
    from xdmod_mcp.client import Client

    rows = [{"id": str(i), "name": n} for i, n in enumerate(names, 1)]
    return Client("https://x", None, transport=body(json.dumps({"totalCount": len(rows), "data": rows})))


def test_an_exact_name_wins_over_a_case_variant(site):
    site = replace(site, clusters={"owens": "owens"})
    assert Resources(site, _client_with(["Owens", "owens"])).resource_id("owens") == "2"
    assert Resources(site, _client_with(["owens", "Owens"])).resource_id("owens") == "1"


def test_several_case_variants_and_no_exact_match_is_ambiguous(site):
    site = replace(site, clusters={"owens": "owens"})
    with pytest.raises(UnknownCluster, match="owens.*more than one"):
        Resources(site, _client_with(["Owens", "OWENS"])).resource_id("owens")


def test_a_per_user_filter_takes_exactly_one_username_and_one_resource():
    import pytest
    from xdmod_mcp.resources import user_filters

    assert user_filters("alice", "3") == {"username": ["alice"], "resource": ["3"]}
    for username, resource in (("alice,bob", "3"), ("alice", "3,4"), ("", "3")):
        with pytest.raises(ValueError):
            user_filters(username, resource)


def test_a_resource_id_that_is_not_a_number_is_refused():
    import pytest
    from xdmod_mcp.resources import user_filters

    for resource in ("", "3a", " 3"):
        with pytest.raises(ValueError):
            user_filters("alice", resource)
