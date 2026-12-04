"""What a link to a session's files serves: one span of a file, and what a browser is told the file is."""

import pytest

from harnessgateway.domain import view


@pytest.mark.parametrize(("header", "size", "span"), [
    (None, 10, None), ("bytes=0-3", 10, (0, 3)), ("bytes=4-", 10, (4, 9)), ("bytes=-3", 10, (7, 9)), ("bytes=2-99", 10, (2, 9)),
    ("bytes=0-1,4-5", 10, None), ("items=0-1", 10, None), ("bytes=-", 10, None), ("bytes=0-3", 0, None)])
def test_a_range_is_one_span_inside_the_file(header: str | None, size: int, span: tuple[int, int] | None):
    assert view.byte_range(header, size) == span


@pytest.mark.parametrize("header", ["bytes=10-", "bytes=5-2", "bytes=-0"])
def test_a_range_outside_the_file_is_refused(header: str):
    with pytest.raises(ValueError):
        view.byte_range(header, 10)


def test_a_file_is_what_its_name_says_and_source_is_shown_not_run():
    assert view.content_type("site/index.html") == "text/html; charset=utf-8"
    assert view.content_type("a.PNG") == "image/png" and view.content_type("clip.mov") == "video/quicktime"
    assert view.content_type("notes.md") == "text/markdown; charset=utf-8" and view.content_type("main.py") == "text/plain; charset=utf-8"
    assert view.content_type("data.ipynb") == "application/json; charset=utf-8" and view.content_type("blob") == "application/octet-stream"
    assert view.POLICY.startswith("sandbox ") and "allow-same-origin" not in view.POLICY
