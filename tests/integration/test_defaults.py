"""What ships: the packages are the platform's and follow it, and the environment is given once, when the
organization is new, and is the organization's from then on."""

from harnessgateway import defaults
from harnessgateway.domain.change import PLATFORM
from harnessgateway.domain.line import Line
from harnessgateway.platform import Platform
from harnessgateway.testing import package
from tests.integration.conftest import BY, ORG, run

SHIPS = ["harness-package-builder", "shell"]


async def test_the_defaults_are_an_environment_and_the_two_harnesses_it_carries(platform: Platform):
    await defaults.give(platform, ORG, by=BY)
    environments = await platform.resources.all(ORG, "environments")
    harnesses = {each.name: each.shown() for each in await platform.resources.all(ORG, "harnesses")}
    assert [each.name for each in environments] == ["default"] and sorted(harnesses) == SHIPS == defaults.names()
    assert environments[0].shown()["harnesses"] == SHIPS
    assert environments[0].shown()["network"]["mode"] == "open"                          # the builder reads a CLI's own pages
    assert all(set(harness) == {"name", "digest", "secrets_set", "created_at", "updated_at"} for harness in harnesses.values())
    assert (await platform.resources.resolve(ORG, Line.parse("default/shell/none/none"))).provider is None
    assert await platform.resources.all(ORG, "providers") == []            # a provider is the organization's to add
    turn = await run(platform, model="default/shell/none/none", input="anything")     # and a request can name them at once
    assert turn.status == "completed"


async def test_the_packages_that_ship_follow_the_platform_and_one_that_is_unchanged_is_left_alone(platform: Platform):
    """Every start puts each package that ships at this version's: an update of the platform updates them."""
    resources = platform.resources
    await defaults.packages(platform, ORG, by=BY)
    given = {each.name: each for each in await resources.all(ORG, "harnesses")}
    assert sorted(given) == SHIPS
    await defaults.packages(platform, ORG, by=BY)                                 # the same version again: nothing is touched
    assert {each.name: each.updated_at for each in await resources.all(ORG, "harnesses")} == {name: each.updated_at for name, each in given.items()}
    await resources.add_package(ORG, "shell", package(), by=BY)                   # as an earlier version of the platform left it
    await resources.delete(ORG, "harnesses", "harness-package-builder", by=BY)
    await defaults.packages(platform, ORG, by=BY)
    again = {each.name: each.spec["digest"] for each in await resources.all(ORG, "harnesses")}
    assert again == {name: each.spec["digest"] for name, each in given.items()}        # each is this version's again


async def test_a_new_organization_is_given_what_it_starts_with_once_and_it_is_its_own_from_then_on(fresh: Platform):
    assert await defaults.given(fresh, ORG, by=PLATFORM) is True                 # as the runner does when it starts
    assert [each.name for each in await fresh.resources.all(ORG, "harnesses")] == SHIPS
    await fresh.resources.delete(ORG, "environments", "default", by=BY)        # it is the organization's: it may remove it
    assert await defaults.given(fresh, ORG, by=PLATFORM) is False                # every later start gives nothing
    assert await fresh.resources.all(ORG, "environments") == []                  # an environment is given once
    assert await fresh.orgs.all() == [ORG]
    assert await defaults.given(fresh, "org_nowhere", by=PLATFORM) is False      # and nothing is given to what is not there


async def test_an_organization_is_read_and_renamed_and_one_that_is_not_there_is_none(fresh: Platform):
    found = await fresh.orgs.get(ORG)
    assert found is not None and (found.id, found.name) == (ORG, "Organization") and found.created_at is not None
    assert await fresh.orgs.get("org_nowhere") is None
    await fresh.orgs.ensure("org_other", "Another")
    await fresh.orgs.ensure("org_other", "Not this")                       # there already: left as it is
    assert [each.name for each in await fresh.orgs.every()] == ["Organization", "Another"]
    async with fresh.db.tx("org_other") as conn:
        await fresh.orgs.rename(conn, "org_other", "  Renamed  ")
    assert (await fresh.orgs.get("org_other")).name == "Renamed"
    async with fresh.db.tx("org_third") as conn:                           # made with what else is made with it, or not at all
        await fresh.orgs.create(conn, "org_third", " A third ")
    assert (await fresh.orgs.get("org_third")).name == "A third"
    try:
        async with fresh.db.tx("org_third") as conn:
            await fresh.orgs.create(conn, "org_third", "Again")
    except Exception as refused:
        assert getattr(refused, "status", 0) == 409
    else:
        raise AssertionError("an organization was made twice")
    for wrong in ("", "   ", "x" * 201, 7):
        try:
            async with fresh.db.tx("org_other") as conn:
                await fresh.orgs.rename(conn, "org_other", wrong)
        except Exception as refused:
            assert getattr(refused, "param", None) == "name"
        else:
            raise AssertionError(f"{wrong!r} was taken as a name")
