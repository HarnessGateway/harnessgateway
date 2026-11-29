"""The handover log: what every turn after a session's first is told of the turns before it. Nothing of what was
said is in it. One entry for each earlier turn says which harness ran it, on which model line, and where that
harness stores its mind: the harness of this turn reads up by itself, with its own tools."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from harnessgateway.domain import contract

NOTE_MAX = 16 * 1024                           # the longest note of where a harness's mind is that is repeated


@dataclass(frozen=True)
class Ran:
    """An earlier turn of a session: its response, the harness that ran it, and the model line it ran on."""

    response: str
    harness: str
    line: str


def note_path(harness: str) -> str:
    """Where a harness's package says where its mind is: what its `run` writes as `$HG_STATE/memory`."""
    return f"{contract.MIND}/{contract.STATE_DIR}/{harness}/{contract.MEMORY}"


def pointer(harness: str) -> str:
    """What stands in for a note too long to repeat: where the note itself is."""
    return f"it says where in {note_path(harness)}"


def handover(past: Sequence[Ran], harness: str, notes: Mapping[str, str | None]) -> str:
    """What a turn's harness is told of the session it works on: the handover log, in words. Nothing for a
    session's first turn. `past` is every turn before this one, oldest first; `notes` is each other harness's
    note of where its mind is, None for one that left none."""
    if not past:
        return ""

    def stores(ran: Ran) -> str:
        if ran.harness == harness:
            return "This is the harness you are: its mind is your own."
        note = (notes.get(ran.harness) or "").strip().replace("\n", "\n   ")
        return "Stores its mind in: " + (note or f"it left no note of where; look in {contract.MIND}.")

    return "\n".join([
        "Handover log for this session. To the person, every harness that works on it is one assistant: carry on "
        "from where the last turn stopped.",
        "",
        "Nothing of what was said or done is repeated here. Every harness of a session shares its two folders: the "
        f"mind ({contract.MIND}, which is $HOME), where each stores its own memory of the session, and the work "
        f"({contract.WORK}), which holds what the session is working on. Read what you need from them before you "
        "answer.",
        "",
        "Each turn before this one, oldest first: which harness ran it, on which model line, and where that harness "
        "stores its mind.",
        "",
        *(f"Turn {number}. {ran.response}: {ran.harness}, on {ran.line}\n   {stores(ran)}"
          for number, ran in enumerate(past, 1)),
    ]) + "\n"
