# SPDX-FileCopyrightText: Copyright (C) 2021-2026 Software Radio Systems Limited
# SPDX-License-Identifier: BSD-3-Clause-Open-MPI

"""
Unit tests for run_analyzers: frame matching and the dispatch of packets to analyzers.
"""

import tempfile
import unittest
from typing import Dict, List, Optional, Set
from unittest import mock

from retina.protocol.base_pb2 import DuMetrics, Metrics

from retina.agent.features.pcap import analyzer as analyzer_module
from retina.agent.features.pcap.analyzer import _parse_frame_matches, PcapAnalyzer, run_analyzers

# ── Helpers ───────────────────────────────────────────────────────────────────


class _FakePacket:  # pylint: disable=too-few-public-methods
    """A captured packet, as pyshark exposes it."""

    def __init__(self, number: int):
        self.number = str(number)


class _FakeCapture:
    """pyshark.FileCapture yielding the given frames, recording the display filter of each pass."""

    display_filter_array: List[str] = []
    frame_array: List[int] = []

    def __init__(self, _pcap_file, display_filter="", **_kwargs):
        _FakeCapture.display_filter_array.append(display_filter)

    def __enter__(self):
        return iter(_FakePacket(n) for n in _FakeCapture.frame_array)

    def __exit__(self, *_):
        return False


class _RecordingAnalyzer(PcapAnalyzer):
    """Records the frame numbers it receives."""

    def __init__(self, display_filter: str):
        self._display_filter = display_filter
        self.frame_array: List[int] = []

    @property
    def display_filter(self) -> str:
        return self._display_filter

    def process(self, packet) -> None:
        self.frame_array.append(int(packet.number))

    def report(self) -> Metrics:
        return Metrics(du=DuMetrics(nof_paging_messages=len(self.frame_array)))


def _run(analyzer_array, frame_array, frame_filter_dict: Optional[Dict[int, Set[str]]]):
    _FakeCapture.display_filter_array = []
    _FakeCapture.frame_array = frame_array
    with tempfile.NamedTemporaryFile(suffix=".pcap") as pcap, mock.patch.object(
        analyzer_module.pyshark, "FileCapture", _FakeCapture
    ), mock.patch.object(analyzer_module, "_match_frames", return_value=frame_filter_dict) as match_frames:
        run_analyzers(pcap.name, analyzer_array)
    return match_frames


# ── Tests ─────────────────────────────────────────────────────────────────────


class TestParseFrameMatches(unittest.TestCase):
    """Parsing of the `tshark -T tabs` output with one column per filter."""

    def test_columns_map_to_filters(self):
        output = "    1\t\t159\t\n   62\t✓\t\t\n  100\t✓\t\t✓\n"
        self.assertEqual(
            _parse_frame_matches(output, ("a", "b", "c")),
            {1: {"b"}, 62: {"a"}, 100: {"a", "c"}},
        )

    def test_missing_trailing_columns_do_not_match(self):
        self.assertEqual(_parse_frame_matches("7\t✓\n", ("a", "b")), {7: {"a"}})

    def test_empty_output(self):
        self.assertEqual(_parse_frame_matches("", ("a",)), {})


class TestRunAnalyzers(unittest.TestCase):
    """Packets reach only the analyzers whose filter they match, in a single pyshark pass."""

    def test_single_pass_dispatches_by_filter(self):
        paging, sib, sib_too = _RecordingAnalyzer("paging"), _RecordingAnalyzer("sib"), _RecordingAnalyzer("sib")
        _run([paging, sib, sib_too], [1, 2, 3], {1: {"paging"}, 2: {"sib"}, 3: {"paging", "sib"}})
        self.assertEqual(_FakeCapture.display_filter_array, ["(paging) || (sib)"])
        self.assertEqual(paging.frame_array, [1, 3])
        self.assertEqual(sib.frame_array, [2, 3])
        self.assertEqual(sib_too.frame_array, [2, 3])

    def test_empty_filter_gets_every_packet(self):
        every, paging = _RecordingAnalyzer(""), _RecordingAnalyzer("paging")
        match_frames = _run([every, paging], [1, 2], {2: {"paging"}})
        match_frames.assert_called_once_with(mock.ANY, ("paging",), "")
        self.assertEqual(_FakeCapture.display_filter_array, [""])
        self.assertEqual(every.frame_array, [1, 2])
        self.assertEqual(paging.frame_array, [2])

    def test_single_filter_skips_matching(self):
        paging, paging_too = _RecordingAnalyzer("paging"), _RecordingAnalyzer("paging")
        match_frames = _run([paging, paging_too], [4], None)
        match_frames.assert_not_called()
        self.assertEqual(_FakeCapture.display_filter_array, ["paging"])
        self.assertEqual(paging.frame_array, [4])
        self.assertEqual(paging_too.frame_array, [4])

    def test_falls_back_to_one_pass_per_filter(self):
        paging, sib = _RecordingAnalyzer("paging"), _RecordingAnalyzer("sib")
        _run([paging, sib], [5], None)
        self.assertEqual(_FakeCapture.display_filter_array, ["paging", "sib"])
        self.assertEqual(paging.frame_array, [5])
        self.assertEqual(sib.frame_array, [5])


class TestMatchFrames(unittest.TestCase):
    """Filters the custom column syntax can't carry fall back to one pass per filter."""

    def test_unsupported_filter_characters(self):
        self.assertIsNone(analyzer_module._match_frames("x.pcap", ('ngap.name == "x"',), ""))
        self.assertIsNone(analyzer_module._match_frames("x.pcap", ("eth.addr == 00:11:22:33:44:55",), ""))


if __name__ == "__main__":
    unittest.main()
