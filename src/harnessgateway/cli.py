"""The command line: `api` (what callers reach), `runner` (what runs turns), `proxy` (the egress proxy), `password`
(a user's lost password, reset on the host), `check` (a harness package, run once against the contract), and what
installs a released image: `compose` (how it is started) and `secrets` (a new installation's settings)."""

import argparse
import asyncio
import base64
import io
import json
import logging
import os
import secrets
import sys
from collections.abc import Mapping
from pathlib import Path

from harnessgateway import __version__
from harnessgateway.settings import ProxySettings, Settings, SettingsError

COMPOSE = Path(__file__).parent / "compose.yaml"   # how a released image is run: beside the program, in every image
_BUILT_HERE = "${HG_IMAGE:-harnessgateway:dev}"    # what that file runs when nothing says which image


def compose(env: Mapping[str, str]) -> str:
    """The Compose file this version is run with, naming this image: what HG_IMAGE says the image is, which an
    image is told when it is built. An installation may still name another in its .env (a copy in a registry of
    its own)."""
    image = env.get("HG_IMAGE")
    if not image:
        raise SettingsError("HG_IMAGE is not set: this is not a released image. A checkout is run with "
                            "compose.dev.yaml")
    text = COMPOSE.read_text()
    assert text.count(_BUILT_HERE) == 1, "the Compose file names its image once"
    return text.replace(_BUILT_HERE, f"${{HG_IMAGE:-{image}}}")


def new_secrets() -> str:
    """A new installation's .env: its three secrets, and the defaults a person may change."""
    def secret(size: int) -> str:
        return secrets.token_urlsafe(size)
    return (f"HG_SECRET_KEY={base64.b64encode(secrets.token_bytes(32)).decode()}\n"
            f"HG_PROXY_KEY={secret(32)}\nHG_DB_PASSWORD={secret(24)}\n"
            "HG_PORT=8000\nHG_BIND=127.0.0.1\nHG_NAMESPACE=hg\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="harnessgateway", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("api", help="serve the public API and the console")
    commands.add_parser("runner", help="run turns, housekeeping, and what the egress proxy asks")
    commands.add_parser("proxy", help="run the egress proxy")
    reset = commands.add_parser("password", help="give a user a new password, and print it: the way back in")
    reset.add_argument("name", help="the name the user signs in with")
    commands.add_parser("compose", help="print the Compose file this version is run with")
    commands.add_parser("secrets", help="print a new installation's .env: run once, and keep what it prints")
    commands.add_parser("schema", help="write the Responses schemas the pinned OpenAI SDK gives, into the contract")
    kit = commands.add_parser("check", help="run a harness package once, here, and say whether it keeps the contract")
    kit.add_argument("folder", help="the package's folder: it holds install and run")
    kit.add_argument("--request", help="a Responses request as a JSON file; without it, one that says hello")
    kit.add_argument("--model", default="check/package/none/none", help="the model line the request names")
    args = parser.parse_args(argv)
    logging.basicConfig(level=os.environ.get("HG_LOG_LEVEL", "info").upper(),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)     # it logs every request, and drowns the platform's own
    try:
        if args.command == "compose":
            print(compose(os.environ), end="")
            return 0
        if args.command == "secrets":
            print(new_secrets(), end="")
            return 0
        if args.command == "schema":               # for whoever changes the pin: nothing of an installation is read
            from harnessgateway import shipped
            from harnessgateway.domain import schema
            changed = schema.write(shipped.contract())
            print(f"{schema.SDK}: " + (f"wrote {', '.join(changed)}" if changed else "the schemas are up to date"))
            return 0
        if args.command == "check":                # nothing of an installation is read: a package, and this machine
            from harnessgateway.conformance import check
            request = {"model": args.model, "input": "hello"}
            if args.request:
                request = json.loads(Path(args.request).read_text())
            given = {name: value for name, value in os.environ.items()
                     if name.startswith("HG_PROVIDER") or name == "HG_MODEL"}
            findings = check(Path(args.folder), request, given)
            for finding in findings:
                detail = f": {finding.detail}" if finding.detail else ""
                print(("PASS  " if finding.ok else "FAIL  ") + finding.what + detail)
            return 0 if all(finding.ok for finding in findings) else 1
        if args.command == "proxy":                # imported where it runs: the proxy never loads the platform
            from harnessgateway.proxy.control import run_proxy
            asyncio.run(run_proxy(ProxySettings.from_env(os.environ)))
            return 0
        from harnessgateway.driver.base import DriverError
        from harnessgateway.errors import Refused
        from harnessgateway.serve import Broken, api, new_password, opened, runner
        from harnessgateway.store.db import NewerDatabase
        settings = Settings.from_env(os.environ)
        try:
            if args.command == "password":
                async def reset_one() -> str:
                    async with opened(settings) as platform:
                        typed = io.StringIO() if sys.stdin.isatty() else sys.stdin
                        return await new_password(platform, args.name, typed)
                print(f"Password for {args.name} (shown once): {asyncio.run(reset_one())}")
                return 0
            asyncio.run(api(settings) if args.command == "api" else runner(settings))
        except (Broken, NewerDatabase, DriverError, Refused) as broken:
            print(f"harnessgateway: {broken}", file=sys.stderr)
            return 1
        return 0
    except SettingsError as wrong:
        print(f"harnessgateway: {wrong}", file=sys.stderr)
        return 2
