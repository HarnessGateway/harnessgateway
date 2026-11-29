"""The handover log's words: each turn before this one, which harness ran it, and where that harness stores its
mind."""

from harnessgateway.domain.handover import Ran, handover, note_path, pointer

PAST = [Ran("resp_1", "first", "dev/first/p/m"), Ran("resp_2", "first", "dev/first/p/m"), Ran("resp_3", "second", "dev/second/p/m"),
        Ran("resp_4", "second", "prod/second/q/n")]


def test_a_sessions_first_turn_has_no_log_and_every_turn_after_it_has_one_whichever_harness_ran_the_last():
    assert handover([], "first", {}) == ""                                  # a session's first turn: nothing came before
    for harness in ("second", "first", "third"):                            # its own turn came last, another's did, or it is new here
        assert handover(PAST, harness, {}).startswith("Handover log for this session. ")


def test_the_log_has_an_entry_for_each_turn_with_where_its_harness_stores_its_mind_and_repeats_nothing_said():
    said = handover(PAST, "first", {"second": "/mind/.second/log.jsonl: a JSON line a message\nNewest last.\n"})
    assert "/mind, which is $HOME" in said and "(/work)" in said and "Nothing of what was said or done is repeated" in said
    assert said.endswith(
        "Turn 1. resp_1: first, on dev/first/p/m\n   This is the harness you are: its mind is your own.\n"
        "Turn 2. resp_2: first, on dev/first/p/m\n   This is the harness you are: its mind is your own.\n"
        "Turn 3. resp_3: second, on dev/second/p/m\n   Stores its mind in: /mind/.second/log.jsonl: a JSON line a message\n   Newest last.\n"
        "Turn 4. resp_4: second, on prod/second/q/n\n   Stores its mind in: /mind/.second/log.jsonl: a JSON line a message\n   Newest last.\n")


def test_a_harness_that_left_no_note_is_said_to_and_a_note_too_long_to_repeat_is_pointed_at():
    assert note_path("second") == "/mind/.harnessgateway/second/memory"
    said = handover(PAST[1:3], "third", {"first": None, "second": pointer("second")})
    assert "Turn 1. resp_2: first, on dev/first/p/m\n   Stores its mind in: it left no note of where; look in /mind.\n" in said
    assert "   Stores its mind in: it says where in /mind/.harnessgateway/second/memory\n" in said
