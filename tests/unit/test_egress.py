"""What a sandbox may reach."""

import json

import pytest

from harnessgateway.domain.egress import (
    BoundSecret,
    Connection,
    EgressPolicy,
    HostEntry,
    Policy,
    entries,
    is_forbidden_address,
    normalized,
)
from harnessgateway.errors import Invalid


def test_a_host_entry_is_a_host_a_suffix_or_either_with_a_port():
    assert HostEntry.parse("API.Example.com").matches("api.example.com", 443)
    assert HostEntry.parse("api.example.com").matches("api.example.com", 80) and not HostEntry.parse("api.example.com").matches("api.example.com", 8443)
    assert HostEntry.parse("api.example.com:8443").matches("api.example.com", 8443)
    suffix = HostEntry.parse("*.example.com")
    assert suffix.matches("a.b.example.com", 443) and not suffix.matches("example.com", 443) and not suffix.matches("badexample.com", 443)
    assert HostEntry.parse("::1").host == "::1" and str(HostEntry.parse("10.0.0.5:11434")) == "10.0.0.5:11434"
    for wrong in ("https://api.example.com", "api.example.com/path", "api.example.com:0", " a.example.com", "", 4):
        with pytest.raises(Invalid):
            HostEntry.parse(wrong)
    assert entries(["A.example.com", "b.example.com:8080"]) == ("a.example.com", "b.example.com:8080")
    with pytest.raises(ValueError, match="no scheme"):
        entries(["http://a.example.com"])


def test_only_an_address_the_whole_internet_routes_to_is_reachable():
    for address in ("127.0.0.1", "10.1.2.3", "192.168.1.1", "169.254.169.254", "::1", "fd00::1", "::ffff:10.0.0.1", "0.0.0.0",
                    "100.64.0.1", "100.100.100.200", "198.18.0.1", "192.0.0.8", "240.0.0.1", "64:ff9b::a9fe:a9fe", "2002:a9fe:a9fe::1",
                    "::ffff:100.64.0.1", "224.0.1.1"):
        assert is_forbidden_address(address), address
    assert not is_forbidden_address("93.184.216.34") and not is_forbidden_address("2606:2800:220:1:248:1893:25c8:1946")


def test_a_host_is_decided_as_what_it_is_however_it_is_written():
    # Every way a resolver takes the same host is one host here, so that a rule about it cannot be written around.
    for written, is_ in (("Example.COM.", "example.com"), ("example.com", "example.com"), ("16909060", "1.2.3.4"), ("0x1020304", "1.2.3.4"),
                         ("1.2.772", "1.2.3.4"), ("0x1.0x2.0x3.0x4", "1.2.3.4"), ("017700000001", "127.0.0.1"), ("0x7f.1", "127.0.0.1"),
                         ("::FFFF:1.2.3.4", "1.2.3.4"), ("[2001:DB8::1]", "2001:db8::1"), ("a.b.example.com", "a.b.example.com")):
        assert normalized(written) == is_, written
    denied = EgressPolicy("open", (), ("example.com", "*.internal.example", "1.2.3.4"))
    for written in ("example.com", "example.com.", "EXAMPLE.com.", "a.internal.example.", "1.2.3.4", "16909060", "0x1020304", "1.2.772"):
        assert "deny list" in denied.decide(normalized(written), 443), written
    assert denied.decide(normalized("example.org."), 443) == ""
    # A name is decided again as the addresses it resolves to: a host denied by its address is denied by any name.
    assert "deny list" in denied.refuses_address("1.2.3.4", 443) and denied.refuses_address("1.2.3.5", 443) == ""
    assert denied.refuses_address("1.2.3.4", 8443) == ""                # an entry without a port is the two web ports


def test_a_policy_decides_by_mode_and_says_why_not():
    limited = EgressPolicy("limited", ("api.example.com",), ("bad.example.com",))
    assert limited.decide("api.example.com", 443) == ""
    assert "network.allow" in limited.decide("other.example.com", 443)
    assert EgressPolicy("open", (), ("bad.example.com",)).decide("anything.example.org", 443) == ""
    assert "deny list" in EgressPolicy("open", (), ("bad.example.com",)).decide("bad.example.com", 443)
    assert "deny list" in EgressPolicy("limited", ("bad.example.com",), ("bad.example.com",)).decide("bad.example.com", 443)
    closed = EgressPolicy("closed", ("provider.example.com",))
    assert closed.decide("provider.example.com", 443) == "" and "closed environment" in closed.decide("pypi.org", 443)
    policy = Policy("org", "resp_1", "default", limited, (BoundSecret(("api.example.com",), "v", "hgs_x", "X-Key", "K "),))
    assert Policy.from_json(json.loads(json.dumps(policy.to_json()))) == policy


def test_a_secret_goes_to_the_origin_it_is_bound_to_and_only_as_that_origin_is_spoken_to():
    over_tls = BoundSecret(("api.example.com", "alt.example.com:8443"), "v", "hgs_a")
    plain = BoundSecret(("model.internal:11434", "old.example.com"), "w", "hgs_b", tls=False)       # a provider at an http:// address
    policy = Policy("org", "resp_1", "default", EgressPolicy("open"), (over_tls, plain))
    assert policy.secrets_for("api.example.com", 443, encrypted=True) == [over_tls]
    assert policy.secrets_for("alt.example.com", 8443, encrypted=True) == [over_tls]
    for host, port, encrypted in (("api.example.com", 443, False), ("api.example.com", 80, False), ("api.example.com", 80, True),
                                  ("api.example.com", 8443, True), ("alt.example.com", 443, True), ("other.example.com", 443, True),
                                  ("model.internal", 11434, True), ("old.example.com", 443, False)):
        assert policy.secrets_for(host, port, encrypted=encrypted) == [], (host, port, encrypted)
    assert policy.secrets_for("model.internal", 11434, encrypted=False) == [plain]
    assert policy.secrets_for("old.example.com", 80, encrypted=False) == [plain]
    assert policy.read_at("api.example.com", 443) and policy.read_at("model.internal", 11434) and not policy.read_at("api.example.com", 80)
    # A placeholder that is not about to become its secret is on its way somewhere it must not go.
    assert policy.misplaced("GET /?k=hgs_a HTTP/1.1", []) == "hgs_a" and policy.misplaced("Authorization: Bearer hgs_a", [over_tls]) == ""
    assert policy.misplaced("nothing held", []) == ""


def test_a_policy_is_narrowed_when_it_reaches_nothing_more_and_denies_everything_it_did():
    limited = EgressPolicy("limited", ("api.example.com", "pypi.org"), ("bad.example.com",))
    for narrower in (limited, EgressPolicy("limited", ("api.example.com",), ("bad.example.com", "worse.example.com")),
                     EgressPolicy("closed", ("api.example.com",), ("bad.example.com",)), EgressPolicy("limited", (), ("bad.example.com",))):
        assert limited.narrowed_to(narrower), narrower
    for wider in (EgressPolicy("open", (), ("bad.example.com",)), EgressPolicy("limited", ("api.example.com", "new.example.com"), ("bad.example.com",)),
                  EgressPolicy("limited", ("api.example.com",)), EgressPolicy("closed", ("new.example.com",), ("bad.example.com",))):
        assert not limited.narrowed_to(wider), wider
    anything = EgressPolicy("open", (), ("bad.example.com",))
    assert anything.narrowed_to(EgressPolicy("limited", ("only.example.com",), ("bad.example.com", "x.example.com")))
    assert not anything.narrowed_to(EgressPolicy("open")) and not anything.narrowed_to(EgressPolicy("limited", ("only.example.com",)))


def test_a_connection_is_reported_whole_or_not_at_all():
    made = Connection("org", "resp_1", "default", "api.example.com", 443, sent=10, received=20)
    assert Connection(**json.loads(json.dumps(made.to_json()))) == made and made.refused == ""
    for wrong in ({"port": "443"}, {"sent": -1}, {"host": None}, {"received": 1.5}, {"refused": 4}):
        with pytest.raises(ValueError, match="a connection is"):
            Connection(**{**made.to_json(), **wrong})
