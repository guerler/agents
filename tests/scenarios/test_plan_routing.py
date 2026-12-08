"""The routing tag grades as written; the retired `[galaxy]` is not read as `[remote]`."""

from scenarios.lib.plan import parse_latest_plan


def _plan(tag):
    return f"## Plan A: chrM variant calling [{tag}]\n\n- [ ] Align the reads\n"


def test_remote_is_read_as_remote():
    assert parse_latest_plan(_plan("remote")).routing == "remote"


def test_the_retired_galaxy_tag_is_not_read_as_remote():
    assert parse_latest_plan(_plan("galaxy")).routing == "galaxy"


def test_another_tag_is_left_alone():
    assert parse_latest_plan(_plan("local")).routing == "local"
