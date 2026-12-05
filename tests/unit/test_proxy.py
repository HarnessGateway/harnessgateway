"""The little HTTP the proxy reads, and the certificates it shows."""

import asyncio
import contextlib
import datetime
import socket
import ssl

import pytest

from harnessgateway.domain.egress import BoundSecret
from harnessgateway.domain.sealing import KeySealer, TurnSealer, key_from
from harnessgateway.proxy import authority
from harnessgateway.proxy.authority import Authority, new_authority, trust_bundle
from harnessgateway.proxy.http import Head, put_secrets, read_head, refusal
from harnessgateway.settings import ProxySettings, Settings, SettingsError


async def test_a_request_head_is_read_and_a_secret_goes_into_its_headers_and_query_only():
    reader = asyncio.StreamReader()
    reader.feed_data(b"POST /v1/x?key=hgs_a&q=1 HTTP/1.1\r\nHost: api.example.com\r\nAuthorization: Bearer hgs_a\r\n"
                     b"X-Key: old\r\nConnection: keep-alive\r\n\r\nbody hgs_a")
    head = await read_head(reader)
    assert isinstance(head, Head) and (head.method, head.target, head.header("host")) == ("POST", "/v1/x?key=hgs_a&q=1", "api.example.com")
    put_secrets(head, [BoundSecret(("api.example.com",), "real", "hgs_a"), BoundSecret(("api.example.com",), "other", "hgs_b", "X-Key", "Key ")])
    sent = head.encode().decode()
    assert sent.startswith("POST /v1/x?key=real&q=1 HTTP/1.1\r\n") and "Authorization: Bearer real\r\n" in sent
    assert "X-Key: Key other\r\n" in sent and "X-Key: old" not in sent and sent.endswith("Connection: close\r\n\r\n")
    assert await reader.read(100) == b"body hgs_a"                      # the body is never read, so never changed
    for wrong in (b"GET / HTTP/1.1\r\nno colon here\r\n\r\n", b"nonsense\r\n\r\n", b"GET /"):
        broken = asyncio.StreamReader()
        broken.feed_data(wrong)
        broken.feed_eof()
        assert await read_head(broken) is None
    assert refusal("403 Forbidden", "no").startswith(b"HTTP/1.1 403 Forbidden\r\n") and refusal("403 Forbidden", "no").endswith(b"\r\n\r\nno\n")


def test_a_hosts_certificate_is_made_again_before_it_ends_however_long_the_machine_slept(monkeypatch):
    """The certificate the proxy shows for a host lasts a day by the wall clock. While a machine sleeps the wall clock
    goes on and the monotonic clock does not: a certificate kept by the monotonic clock is shown past its end, and
    every client that verifies refuses it. So it is kept by the clock its own life is counted by."""
    made, began = Authority(*new_authority()), authority.now()
    first = made.context_for("api.example.com")
    assert made.context_for("api.example.com") is first                          # kept while it is good,
    monkeypatch.setattr(authority, "now", lambda: began + datetime.timedelta(hours=11, minutes=50))
    assert made.context_for("api.example.com") is first                          # for the first half of its life
    # The machine slept: almost no monotonic time has passed, and by the wall clock the certificate is past half its life.
    monkeypatch.setattr(authority, "now", lambda: began + datetime.timedelta(hours=12, minutes=1))
    again = made.context_for("api.example.com")
    assert again is not first and made.context_for("api.example.com") is again   # made again, and that one kept
    # Another is made at half a certificate's life: the other half is left for a clock that jumps, or a machine that stops.
    assert authority.RENEWED_BEFORE == authority.HOST_LASTS / 2 and datetime.timedelta(hours=1) <= authority.RENEWED_BEFORE


def test_the_proxy_never_keeps_more_hosts_certificates_than_it_says_and_forgets_the_one_asked_for_longest_ago(monkeypatch):
    """A sandbox on an open network may name any number of hosts. What is kept for each is bounded: past the most
    that are kept, the host asked for longest ago is forgotten, and is made a certificate again if it is asked for."""
    monkeypatch.setattr(authority, "HOSTS_KEPT", 3)
    made = Authority(*new_authority())
    first, second, third = (made.context_for(f"{name}.example.com") for name in ("a", "b", "c"))
    assert made.context_for("a.example.com") is first                            # asked for again: the latest asked for
    made.context_for("d.example.com")                                            # a fourth: one more than are kept
    assert made.kept == 3
    assert made.context_for("a.example.com") is first and made.context_for("c.example.com") is third
    assert made.context_for("b.example.com") is not second                       # the one asked for longest ago went
    assert made.kept == 3


def test_a_strict_client_trusts_what_the_authority_signs_for_a_host(tmp_path):
    certificate, key = new_authority()
    bundle = tmp_path / "ca.pem"
    bundle.write_text(trust_bundle(certificate))
    server_side, client_side = socket.socketpair()
    client = ssl.create_default_context(cafile=str(bundle))
    client.verify_flags |= ssl.VERIFY_X509_STRICT                       # what Python 3.13 and later do by default
    served: list[Exception] = []

    def serve() -> None:
        try:
            with Authority(certificate, key).context_for("api.example.com").wrap_socket(server_side, server_side=True) as tls:
                tls.sendall(b"ok")
        except Exception as error:
            served.append(error)
    import threading
    thread = threading.Thread(target=serve)
    thread.start()
    with client.wrap_socket(client_side, server_hostname="api.example.com") as tls:
        assert tls.recv(2) == b"ok"
    thread.join()
    assert served == []
    other_side, wrong_side = socket.socketpair()
    threading.Thread(target=lambda: _quietly(Authority(certificate, key).context_for("api.example.com"), other_side)).start()
    with pytest.raises(ssl.SSLCertVerificationError):
        client.wrap_socket(wrong_side, server_hostname="other.example.com")


def test_a_strict_client_still_trusts_a_host_a_day_after_the_proxy_first_showed_it_though_the_machine_slept(tmp_path, monkeypatch):
    """What a harness saw when this was wrong: `SSL certificate has expired`, from a proxy that had been up a day on a
    machine that had slept. Here the proxy first shows a host's certificate a day and an hour ago; a client that
    verifies as strictly as any, by the real clock, is shown one that is good now."""
    import threading
    certificate, key = new_authority()
    bundle = tmp_path / "ca.pem"
    bundle.write_text(trust_bundle(certificate))
    client = ssl.create_default_context(cafile=str(bundle))
    client.verify_flags |= ssl.VERIFY_X509_STRICT
    made, real = Authority(certificate, key), authority.now
    monkeypatch.setattr(authority, "now", lambda: real() - datetime.timedelta(hours=25))
    old = made.context_for("api.example.com")                           # made a day and an hour ago: it has ended
    stale_side, refusing_side = socket.socketpair()
    threading.Thread(target=lambda: _quietly(old, stale_side)).start()
    with pytest.raises(ssl.SSLCertVerificationError, match="expired"):   # which is what a client says of it,
        client.wrap_socket(refusing_side, server_hostname="api.example.com")
    monkeypatch.setattr(authority, "now", real)                          # and the proxy, a day on, never shows it
    server_side, client_side = socket.socketpair()
    thread = threading.Thread(target=lambda: made.context_for("api.example.com").wrap_socket(server_side, server_side=True).sendall(b"ok"))
    thread.start()
    with client.wrap_socket(client_side, server_hostname="api.example.com") as tls:
        assert tls.recv(2) == b"ok"
    thread.join()


def _quietly(context: ssl.SSLContext, sock: socket.socket) -> None:
    with contextlib.suppress(ssl.SSLError, OSError):
        context.wrap_socket(sock, server_side=True).close()


def test_a_sealed_value_opens_only_where_it_belongs_and_settings_are_checked_when_a_process_starts():
    sealer = KeySealer(bytes(range(32)))
    sealed = sealer.seal("sk-real", "org", "providers", "p", "key")
    assert "sk-real" not in sealed and sealed != sealer.seal("sk-real", "org", "providers", "p", "key")
    assert sealer.open(sealed, "org", "providers", "p", "key") == "sk-real"
    for attempt in (lambda: sealer.open(sealed, "org", "providers", "other", "key"), lambda: sealer.open(sealed[:-4] + "AAAA", "org", "providers", "p", "key"),
                    lambda: KeySealer(bytes(32)).open(sealed, "org", "providers", "p", "key")):
        with pytest.raises(ValueError, match="does not open"):
            attempt()
    # A turn's secrets are sealed for the runner: whoever holds the public key seals, and only the runner opens.
    public, private = TurnSealer.new()
    api, runner = TurnSealer(public), TurnSealer(public, private)
    kept = api.seal("sk-real", "org", "providers", "p", "key", "api.example.com")
    assert kept.startswith("t1.") and "sk-real" not in kept and kept != api.seal("sk-real", "org", "providers", "p", "key", "api.example.com")
    assert runner.open(kept, "org", "providers", "p", "key", "api.example.com") == "sk-real" and runner.opens and not api.opens
    with pytest.raises(ValueError, match="opened by the runner alone"):
        api.open(kept, "org", "providers", "p", "key", "api.example.com")       # the process that sealed it cannot open it
    for attempt in (lambda: runner.open(kept, "org", "providers", "p", "key", "elsewhere.example.com"),       # moved: where it goes is part
                    lambda: runner.open(kept[:-4] + "AAAA", "org", "providers", "p", "key", "api.example.com"),      # of where it belongs
                    lambda: TurnSealer(*TurnSealer.new()).open(kept, "org", "providers", "p", "key", "api.example.com")):
        with pytest.raises(ValueError, match="does not open"):
            attempt()
    with pytest.raises(ValueError, match="not sealed for the runner"):       # there is one way a turn's secret is sealed: what the
        runner.open(sealed, "org", "providers", "p", "key")                     # installation's own key sealed is not opened as one
    assert key_from("a long random secret", "one purpose") != key_from("a long random secret", "another") and len(key_from("s", "p")) == 32
    good = {"HG_DATABASE_URL": "postgresql://x", "HG_SECRET_KEY": "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=", "HG_PROXY_KEY": "k"}
    settings = Settings.from_env({**good, "HG_EXTENSIONS": "a:B, c:D"})
    assert (settings.namespace, settings.port, settings.blobs, settings.extensions) == ("hg", 8000, "/data/blobs", ("a:B", "c:D"))
    assert Settings.from_env({**good, "HG_SECRET_KEY": ""}).secret_key is None       # an extension's sealer may stand in for it
    assert settings.proxy_key == "k" and Settings.from_env({**good, "HG_PROXY_KEY": ""}).proxy_key is None       # the API is given none
    assert settings.runtime == "runsc" and Settings.from_env({**good, "HG_RUNTIME": "runc"}).runtime == "runc"   # gVisor, unless it is said
    assert settings.sandbox_subnet == "198.18.0.0/16" and Settings.from_env({**good, "HG_SANDBOX_SUBNET": "10.9.0.0/20"}).sandbox_subnet == "10.9.0.0/20"
    for wrong, why in (({"HG_SECRET_KEY": "short"}, "32 random bytes"), ({"HG_PORT": "0"}, "HG_PORT"), ({"HG_RUNTIME": "kata"}, "HG_RUNTIME"), ({"HG_RUNTIME": "auto"}, "must be said"),
                       ({"HG_SANDBOX_SUBNET": "10.9.8.0/28"}, "HG_SANDBOX_SUBNET"), ({"HG_SANDBOX_SUBNET": "nonsense"}, "HG_SANDBOX_SUBNET"),
                       ({"HG_DATABASE_URL": ""}, "HG_DATABASE_URL is required")):
        with pytest.raises(SettingsError, match=why):
            Settings.from_env({**good, **wrong})
    assert ProxySettings.from_env({"HG_PROXY_KEY": "k", "HG_PRIVATE_HOSTS": "10.0.0.5:11434"}).private_hosts == ("10.0.0.5:11434",)
    with pytest.raises(SettingsError, match="HG_PRIVATE_HOSTS"):
        ProxySettings.from_env({"HG_PROXY_KEY": "k", "HG_PRIVATE_HOSTS": "http://x"})
