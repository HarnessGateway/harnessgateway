"""The conformance kit: a harness package is run once, on this machine, against a Responses request, and everything it
prints is read exactly as the platform reads it. A package that passes here is read the same way by every edition."""

import json
import shutil
from pathlib import Path

from harnessgateway import shipped
from harnessgateway.conformance import check

SHELL = shipped.folder("packages") / "shell"


def package(tmp_path: Path, run: str, install: str = "#!/bin/sh\n", **more: str) -> Path:
    folder = tmp_path / "package"
    folder.mkdir(parents=True)
    for name, text in {"install": install, "run": run, **more}.items():
        (folder / name).write_text(text)
        (folder / name).chmod(0o755 if name in ("install", "run") else 0o644)
    return folder


def said(findings) -> dict[str, bool]:
    return {finding.what: finding.ok for finding in findings}


def test_the_shell_package_that_ships_passes_every_check():
    findings = check(SHELL, {"model": "check/shell/none/none", "input": "echo conformance"})
    assert all(finding.ok for finding in findings), [(finding.what, finding.detail) for finding in findings if not finding.ok]
    assert list(said(findings)) == [
        "it is a package: a folder with an executable install and run", "its run started", "every line it printed is Responses output",
        "it said how the turn ended", "it exited 0", "it left a note of where its memory is"]
    assert "completed" in next(finding.detail for finding in findings if finding.what == "it said how the turn ended")


def test_a_package_that_fails_the_turn_in_the_contracts_own_words_still_conforms(tmp_path: Path):
    findings = check(SHELL, {"model": "check/shell/none/none", "input": "echo x", "temperature": 0.5})
    assert all(finding.ok for finding in findings)                             # an unsupported field: it says so, as the contract asks
    assert "failed: unsupported_parameter" in next(finding.detail for finding in findings if finding.what == "it said how the turn ended")


def test_a_folder_that_is_no_package_is_told_what_it_lacks(tmp_path: Path):
    folder = tmp_path / "nothing"
    folder.mkdir()
    (folder / "run").write_text("#!/bin/sh\n")                                 # not executable, and no install
    findings = check(folder, {"model": "a/b/none/none", "input": "x"})
    assert [(finding.what, finding.ok) for finding in findings] == [("it is a package: a folder with an executable install and run", False)]
    assert "executable" in findings[0].detail


def test_a_line_that_is_not_responses_output_is_named_and_nothing_after_it_is_read(tmp_path: Path):
    folder = package(tmp_path, '#!/bin/sh\necho \'{"type": "response.output_text.delta", "delta": "hi"}\'\necho "not json at all"\n'
                               'echo \'{"type": "response.completed"}\'\n')
    findings = said(check(folder, {"model": "a/b/none/none", "input": "x"}))
    assert findings["every line it printed is Responses output"] is False and findings["it said how the turn ended"] is False


def test_a_run_that_ends_without_saying_how_or_leaves_no_note_fails_those_checks(tmp_path: Path):
    quiet = package(tmp_path, '#!/bin/sh\necho \'{"type": "response.output_text.delta", "delta": "hi"}\'\nexit 3\n')
    findings = said(check(quiet, {"model": "a/b/none/none", "input": "x"}))
    assert findings["every line it printed is Responses output"] is True
    assert (findings["it said how the turn ended"], findings["it exited 0"]) == (False, False)
    silent = package(tmp_path / "second", '#!/bin/sh\necho \'{"type": "response.completed"}\'\n')
    assert said(check(silent, {"model": "a/b/none/none", "input": "x"}))["it left a note of where its memory is"] is False


def test_the_package_is_run_on_a_copy_with_the_contracts_variables_and_its_own_request(tmp_path: Path):
    seen = tmp_path / "seen.json"
    run = ('#!/bin/sh\nmkdir -p "$HG_STATE"; echo "$HG_STATE/log" > "$HG_STATE/memory"\n'
           f'printf \'{{"turn": "%s", "home": "%s", "mind": "%s", "harness": "%s", "name": "%s", "model": "%s", "cwd": "%s"}}\' '
           f'"$HG_TURN" "$HOME" "$HG_MIND" "$HG_HARNESS" "$HG_HARNESS_NAME" "$HG_MODEL" "$PWD" > {seen}\n'
           'cp "$HG_TURN/request.json" "$HG_WORK/request-copy.json"; cat "$HG_TURN/previous.json" "$HG_TURN/handover.txt" > /dev/null\n'
           'echo \'{"type": "response.completed"}\'\n')
    folder = package(tmp_path, run, **{"notes.txt": "kept beside it"})
    request = {"model": "dev/my-agent/acme/model-x", "input": "hello"}
    findings = check(folder, request, {"HG_PROVIDER_ANTHROPIC": "https://api.example.com"})
    assert all(finding.ok for finding in findings), [(finding.what, finding.detail) for finding in findings if not finding.ok]
    env = json.loads(seen.read_text())
    assert env["home"] == env["mind"] and env["cwd"].endswith("/work") and env["turn"].endswith("/turn")
    assert (env["name"], env["model"]) == ("my-agent", "model-x") and env["harness"] != str(folder)      # a copy: the folder is left as it was
    assert sorted(path.name for path in folder.iterdir()) == ["install", "notes.txt", "run"]
    assert not Path(env["turn"]).exists()                                      # and what the check made is gone
    shutil.rmtree(folder)
