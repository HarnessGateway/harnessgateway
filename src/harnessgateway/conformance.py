"""The conformance kit: `harnessgateway check <folder>`. A harness package is run once, on this machine, against a
Responses request, and everything it prints is read exactly as the platform reads it: with the same reader, against
the same pinned description of the Responses API. A package that passes here is read the same way by every edition.

The check runs the package's `run` as an ordinary process of whoever runs the check, with the contract's folders made
in a temporary place and the contract's variables set. It is not a sandbox: check packages you would run yourself."""

import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harnessgateway.domain import contract
from harnessgateway.domain.events import LineError, RunOutput
from harnessgateway.domain.line import NONE, Line
from harnessgateway.domain.package import PROGRAMS, PackageFile, is_stray, read_archive, write_archive
from harnessgateway.domain.request import validate
from harnessgateway.errors import Refused

TIMEOUT_S = 600                                # how long one checked run may take
A_PACKAGE = "it is a package: a folder with an executable install and run"
STARTED = "its run started"
LINES = "every line it printed is Responses output"
ENDED = "it said how the turn ended"
EXITED = "it exited 0"
NOTED = "it left a note of where its memory is"


@dataclass(frozen=True)
class Finding:
    what: str                                  # what was checked
    ok: bool
    detail: str = ""                           # what was seen: why it failed, or what it said


def _package(folder: Path) -> list[PackageFile]:
    """The folder's files as a package, checked as the platform checks one; or a refusal that says what it lacks."""
    files = [PackageFile(path.relative_to(folder).as_posix(), path.read_bytes(), os.access(path, os.X_OK))
             for path in sorted(folder.rglob("*"))
             if path.is_file() and not is_stray(path.relative_to(folder).as_posix())]
    return list(read_archive(write_archive(files)).files)


def check(folder: Path, request: Mapping[str, Any], env: Mapping[str, str] | None = None) -> list[Finding]:
    """Run a package's `run` once against a request, and say what held. `env` is what else the run is given: a
    provider's variables (`HG_PROVIDER_ANTHROPIC`, `HG_PROVIDER_KEY`, …) for a harness that calls a model."""
    try:
        files = _package(folder)
        line = Line.parse(validate(dict(request)).get("model"))
    except (Refused, OSError) as wrong:
        return [Finding(A_PACKAGE, False, str(wrong))]
    found = [Finding(A_PACKAGE, True, f"{len(files)} files")]
    with tempfile.TemporaryDirectory(prefix="hg-check-") as made:
        root = Path(made)
        places = {name: root / name for name in ("mind", "work", "turn", "harness")}
        for place in places.values():
            place.mkdir()
        for file in files:                         # a copy: the folder being checked is left as it is
            target = places["harness"] / file.path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(file.content)
            target.chmod(0o755 if file.executable else 0o644)
        for name, text in (("request.json", json.dumps(request)), ("previous.json", "null"), ("handover.txt", "")):
            (places["turn"] / name).write_text(text)
        state = places["mind"] / contract.STATE_DIR / line.harness
        variables = {
            "PATH": os.environ.get("PATH", ""), "HOME": str(places["mind"]), "HG_TURN": str(places["turn"]),
            "HG_MIND": str(places["mind"]), "HG_WORK": str(places["work"]), "HG_HARNESS": str(places["harness"]),
            "HG_STATE": str(state), "HG_SESSION": "sess_check", "HG_RESPONSE": "resp_check",
            "HG_HARNESS_NAME": line.harness, "HG_ENVIRONMENT": line.environment,
            "HG_PROVIDER": "" if line.provider == NONE else line.provider, "HG_PROVIDER_KEY": "",
            "HG_MODEL": "" if line.model == NONE else line.model, **(env or {})}
        try:
            ran = subprocess.run([str(places["harness"] / PROGRAMS[1])], cwd=places["work"], env=variables,   # noqa: S603
                                 capture_output=True, timeout=TIMEOUT_S, check=False)
        except (OSError, subprocess.TimeoutExpired) as wrong:
            return [*found, Finding(STARTED, False, str(wrong))]
        found.append(Finding(STARTED, True))
        output, wrong_line, events = RunOutput(), "", 0
        for text in ran.stdout.decode("utf-8", errors="replace").splitlines():
            try:
                events += len(output.read(text))
            except LineError as wrong:
                wrong_line = str(wrong)
                break
        found.append(Finding(LINES, not wrong_line, wrong_line or f"{events} events of the stream"))
        ending = output.terminal
        told = "" if ending is None else ending.status if ending.status != "failed" else f"failed: {ending.code}"
        found.append(Finding(ENDED, ending is not None and not wrong_line,
                             told or "it printed no response.completed, response.incomplete, or response.failed"))
        errors = ran.stderr.decode("utf-8", errors="replace").strip()[-500:]
        found.append(Finding(EXITED, ran.returncode == 0,
                             f"exit code {ran.returncode}" + (f": {errors}" if errors else "")))
        if ending is not None and ending.status == "completed":        # a turn that did its work says where it is kept
            note = state / contract.MEMORY
            found.append(Finding(NOTED, note.is_file() and bool(note.read_text(errors="replace").strip()),
                                 f"$HG_STATE/{contract.MEMORY} says where its harness keeps its record of the session"))
        shutil.rmtree(root, ignore_errors=True)
    return found
