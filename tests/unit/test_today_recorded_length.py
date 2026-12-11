"""Today's "you already recorded the first M:SS" never shows a broken length.

2-Dec-2026 (T-27128): live Today said "the first 237:15" for a first part whose
picture runs 29 s. Its stored length came from the file's sound track, which a
browser recording can stamp with nearly four hours. A length past half an hour is
not a first part of one video, so Today leaves the time out and keeps the rest.
"""
from tce.editorial.continuation import _recorded_length


def test_broken_four_hour_length_is_left_out():
    assert _recorded_length(14234.735) is None


def test_real_lengths_pass_through():
    assert _recorded_length(42.4) == 42.4
    assert _recorded_length(218.0) == 218.0


def test_missing_or_zero_length_is_left_out():
    assert _recorded_length(None) is None
    assert _recorded_length(0) is None
