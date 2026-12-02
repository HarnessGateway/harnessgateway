"""The egress proxy against a real platform: what it is told, what it lets through, and what it puts in."""

import asyncio
import base64

import httpx

from harnessgateway.api.app import internal_app
from harnessgateway.domain.egress import BoundSecret, Connection, EgressPolicy, HostEntry, Policy
from harnessgateway.platform import Platform
from harnessgateway.proxy.authority import Authority, new_authority
from harnessgateway.proxy.control import PlatformLink
from harnessgateway.proxy.server import EgressProxy
from harnessgateway.testing import package
from tests.integration.conftest import BY, ORG, run


async def test_the_proxy_is_told_what_a_running_sandbox_may_reach_and_no_secret_enters_the_sandbox(platform: Platform):
    await platform.resources.add_package(ORG, "agent", package(), by=BY)
    await platform.resources.apply(ORG, "providers", "claude", {"apis": {"anthropic": "https://api.example.com"}, "key": "sk-real"}, by=BY)
    await platform.resources.apply(ORG, "environments", "default", {
        "image": "node:22", "harnesses": ["agent"], "network": {"allow": ["db.example.com"]},
        "secrets": {"DB": {"hosts": ["db.example.com"], "header": "X-Key", "value": "db-secret"},
                    "TOOL": {"hosts": ["tool.example.com"], "value": "tool-secret"}}}, by=BY)
    transport, seen = httpx.ASGITransport(app=internal_app(platform)), {}
    link = PlatformLink("http://internal", "proxy-key", transport=transport)
    async with httpx.AsyncClient(transport=transport, base_url="http://internal") as stranger:
        assert (await stranger.get("/internal/authority")).status_code == 401
    assert "BEGIN CERTIFICATE" in (await link.authority())[0]
    original = platform.driver.run

    async def sandbox(plan, on_stdout, on_stderr):
        subject, token = plan.env["HTTPS_PROXY"].split("//")[1].split("@")[0].split(":")
        seen["install" if plan.command.endswith("/install") else "turn"] = (plan, await link.policy(subject, token))
        assert await link.policy(subject, "not-its-token") is None
        link.report(Connection(ORG, subject, "default", "api.example.com", 443, sent=10, received=20))
        link.report(Connection(ORG, subject, "default", "elsewhere.example.com", 443, refused="it is not allowed"))
        await link.tell()
        return await original(plan, on_stdout, on_stderr)
    platform.driver.run = sandbox
    turn = await run(platform, model="default/agent/claude/claude-x")
    plan, policy = seen["turn"]
    assert seen["install"][1].secrets == () and "registry.npmjs.org" in seen["install"][1].egress.allow
    assert policy.egress.mode == "limited" and {"api.example.com", "db.example.com"} <= set(policy.egress.allow)
    assert "tool.example.com" in policy.egress.allow                                   # where a secret goes is reachable
    secrets = {secret.value: secret for secret in policy.secrets}
    assert secrets["sk-real"].placeholder == plan.env["HG_PROVIDER_KEY"] and secrets["sk-real"].hosts == ("api.example.com",)
    assert secrets["db-secret"].header == "X-Key" and secrets["tool-secret"].placeholder == plan.env["TOOL"]
    assert not {"sk-real", "db-secret", "tool-secret"} & set(plan.env.values())        # no secret enters a sandbox
    assert (plan.env["HG_PROVIDER_ANTHROPIC"], plan.env["HG_MODEL"]) == ("https://api.example.com", "claude-x")
    fresh = PlatformLink("http://internal", "proxy-key", transport=transport)          # one that has kept nothing
    assert await fresh.policy(turn.id, plan.env["HTTPS_PROXY"].split("@")[0].rsplit(":", 1)[1]) is None
    used = await platform.usage.total(ORG)
    assert (used["network_out_bytes"], used["network_in_bytes"]) == (20, 40)
    await link.close()
    await fresh.close()


async def test_the_proxy_refuses_what_a_policy_does_not_allow_and_puts_secrets_into_what_it_does():
    asked: list[bytes] = []

    async def upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        asked.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
        await writer.drain()
        writer.close()
    host = await asyncio.start_server(upstream, "127.0.0.1", 0)
    port = host.sockets[0].getsockname()[1]
    policy = Policy(ORG, "resp_1", "default", EgressPolicy("limited", (f"127.0.0.1:{port}", "127.0.0.9")),
                    (BoundSecret((f"127.0.0.1:{port}",), "real-value", "hgs_placeholder", "X-Key", "Key ", tls=False),))
    counted: list[Connection] = []

    async def policy_of(subject: str, token: str) -> Policy | None:
        return policy if (subject, token) == ("resp_1", "token") else None
    proxy = EgressProxy(policy_of, counted.append, Authority(*new_authority()),
                        private_hosts=[f"127.0.0.1:{port}"])
    server = await proxy.start("127.0.0.1", 0)
    proxy_port = server.sockets[0].getsockname()[1]

    async def through(request: bytes) -> bytes:
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
        writer.write(request)
        await writer.drain()
        answer = await reader.read()
        writer.close()
        return answer
    credentials = base64.b64encode(b"resp_1:token").decode()
    known = f"Proxy-Authorization: Basic {credentials}\r\n".encode()
    assert (await through(b"GET http://example.com/ HTTP/1.1\r\nHost: example.com\r\n\r\n")).startswith(b"HTTP/1.1 407")
    refused = await through(b"GET http://example.com/ HTTP/1.1\r\nHost: example.com\r\n" + known + b"\r\n")
    assert refused.startswith(b"HTTP/1.1 403") and b"not in the environment's network.allow (environment 'default')" in refused
    private = await through(b"GET http://127.0.0.9/ HTTP/1.1\r\n" + known + b"\r\n")       # allowed, yet never reachable
    assert private.startswith(b"HTTP/1.1 403") and b"private or local network" in private
    answer = await through(f"GET http://127.0.0.1:{port}/data?token=hgs_placeholder HTTP/1.1\r\nHost: x\r\n"
                           f"Authorization: Bearer hgs_placeholder\r\n".encode() + known + b"\r\n")
    assert answer.endswith(b"ok") and len(asked) == 1
    sent = asked[0].decode()
    assert sent.startswith("GET /data?token=real-value HTTP/1.1") and "Authorization: Bearer real-value" in sent
    assert "X-Key: Key real-value" in sent and "Proxy-Authorization" not in sent and "hgs_placeholder" not in sent
    made = counted[-1]                                         # each connection is reported: where to, and how much,
    assert (made.org_id, made.subject_id, made.environment, made.host, made.port, made.refused) == (ORG, "resp_1", "default", "127.0.0.1", port, "")
    assert made.sent > 0 and made.received > 0
    assert [(each.host, each.port, bool(each.refused), each.sent) for each in counted[:-1]] == [      # and each refusal, with why
        ("example.com", 80, True, 0), ("127.0.0.9", 80, True, 0)]
    assert "network.allow" in counted[0].refused and "private or local network" in counted[1].refused
    server.close()
    host.close()


async def test_a_secret_never_leaves_any_way_it_was_not_bound_and_no_rule_is_written_around():
    asked: list[bytes] = []

    async def upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        asked.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
        await writer.drain()
        writer.close()
    host = await asyncio.start_server(upstream, "127.0.0.1", 0)
    port = host.sockets[0].getsockname()[1]
    here = f"127.0.0.1:{port}"
    held = {"policy": Policy(ORG, "resp_1", "default", EgressPolicy("open"), (            # bound as most secrets are:
        BoundSecret((here,), "real-value", "hgs_placeholder"),                           # to its host, over TLS
        BoundSecret(("elsewhere.example.com",), "other-value", "hgs_other")))}
    counted: list[Connection] = []

    async def policy_of(subject: str, token: str) -> Policy | None:
        return held["policy"]
    proxy = EgressProxy(policy_of, counted.append, Authority(*new_authority()), private_hosts=[here], connections_max=2)
    server = await proxy.start("127.0.0.1", 0)
    known = f"Proxy-Authorization: Basic {base64.b64encode(b'resp_1:token').decode()}\r\n".encode()

    async def through(*sent: bytes, read: bool = True) -> tuple[bytes, asyncio.StreamWriter]:
        reader, writer = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
        answer = b""
        for piece in sent:
            writer.write(piece)
            await writer.drain()
            answer = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10) if piece is not sent[-1] else answer
        return (await asyncio.wait_for(reader.read(), 10) if read else b""), writer       # an answer, or a failure: never a wait

    # Plain HTTP to the host a secret is bound to over TLS: the placeholder does not become the secret, and is refused.
    for request in (f"GET http://{here}/?k=hgs_placeholder HTTP/1.1\r\nHost: x\r\n".encode(),
                    f"GET http://{here}/ HTTP/1.1\r\nAuthorization: Bearer hgs_placeholder\r\n".encode(),
                    f"GET http://{here}/ HTTP/1.1\r\nX-Other: hgs_other\r\n".encode()):          # or one bound elsewhere
        answer, _ = await through(request + known + b"\r\n")
        assert answer.startswith(b"HTTP/1.1 403") and b"only to the host it is bound to, over TLS" in answer, answer
    # The same inside a tunnel to the port, when what is spoken inside it is not TLS.
    answer, _ = await through(f"CONNECT {here} HTTP/1.1\r\n".encode() + known + b"\r\n",
                              b"GET /v1 HTTP/1.1\r\nAuthorization: Bearer hgs_placeholder\r\n\r\n")
    assert answer.startswith(b"HTTP/1.1 403") and asked == []          # nothing reached the host: no secret was sent
    assert all("only to the host it is bound to" in each.refused for each in counted) and len(counted) == 4
    # A request that carries no placeholder is the sandbox's own business: it passes, with nothing put in.
    answer, _ = await through(f"GET http://{here}/plain HTTP/1.1\r\nHost: x\r\n".encode() + known + b"\r\n")
    assert answer.endswith(b"ok") and b"real-value" not in asked[0] and asked[0].startswith(b"GET /plain ")

    # A host on the deny list is denied however it is written, and by every name that resolves to it.
    held["policy"] = Policy(ORG, "resp_1", "default", EgressPolicy("open", (), (here,)))
    for written in ("127.0.0.1", "127.0.0.1.", "2130706433", "0x7f.1", "017700000001", "[::ffff:127.0.0.1]", "localhost"):
        answer, _ = await through(f"CONNECT {written}:{port} HTTP/1.1\r\n".encode() + known + b"\r\n")
        assert answer.startswith(b"HTTP/1.1 403") and (b"deny list" in answer or b"private or local" in answer), (written, answer)
    assert len(asked) == 1
    # An address only some networks route to is no public host: a carrier's, a cluster's, a cloud's metadata service.
    held["policy"] = Policy(ORG, "resp_1", "default", EgressPolicy("open"))
    for written in ("100.64.0.1", "100.100.100.200", "198.18.0.1", "169.254.169.254", "10.0.0.1"):
        answer, _ = await through(f"CONNECT {written}:80 HTTP/1.1\r\n".encode() + known + b"\r\n")
        assert answer.startswith(b"HTTP/1.1 403") and b"private or local network" in answer, (written, answer)

    # One sandbox holds no more connections at once than it is allowed: the next is refused, and says so.
    kept: list[asyncio.StreamWriter] = []          # a host that answers nothing and keeps every connection: one that
    async def stall(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:      # nobody keeps is closed
        kept.append(writer)                                                                  # when it is collected
        await asyncio.sleep(30)
    stalled = await asyncio.start_server(stall, "127.0.0.1", 0)
    slow = f"127.0.0.1:{stalled.sockets[0].getsockname()[1]}"
    proxy._private_hosts.append(HostEntry.parse(slow))
    holding = [(await through(f"CONNECT {slow} HTTP/1.1\r\n".encode() + known + b"\r\n", read=False))[1] for _ in range(2)]
    async with asyncio.timeout(10):                # both are held once the proxy has counted them, however long that takes
        while proxy._open["resp_1"] < 2:
            await asyncio.sleep(0.02)
    answer, _ = await through(f"CONNECT {slow} HTTP/1.1\r\n".encode() + known + b"\r\n")
    assert answer.startswith(b"HTTP/1.1 429") and b"the most it may hold at once" in answer
    for writer in holding:
        writer.close()
    for each in (server, host, stalled):
        each.close()
