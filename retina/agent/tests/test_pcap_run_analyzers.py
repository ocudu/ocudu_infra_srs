# SPDX-FileCopyrightText: Copyright (C) 2021-2026 Software Radio Systems Limited
# SPDX-License-Identifier: BSD-3-Clause-Open-MPI

"""
Unit tests for run_analyzers: frame matching and the dispatch of packets to analyzers.
"""

import importlib
import pkgutil
import subprocess
import tempfile
import unittest
from typing import Dict, List, Optional, Set
from unittest import mock

from google.protobuf.wrappers_pb2 import UInt32Value
from retina.protocol.base_pb2 import DuMetrics, Metrics, StopResponse

import retina.agent.features.pcap as pcap_package
from retina.agent.drivers import ocudu_gnb
from retina.agent.drivers.ocudu_gnb import OcuduGnb
from retina.agent.features.pcap import analyzer as analyzer_module
from retina.agent.features.pcap.analyzer import (
    _parse_frame_matches,
    is_column_safe,
    PcapAnalysisError,
    PcapAnalyzer,
    report_analysis_error,
    run_analyzers,
)

# ── Helpers ───────────────────────────────────────────────────────────────────


class _FakePacket:  # pylint: disable=too-few-public-methods
    """A captured packet, as pyshark exposes it."""

    def __init__(self, number: int):
        self.number = str(number)


class _FakeCapture:
    """pyshark.FileCapture yielding the given frames, recording the display filter of each pass."""

    display_filter_array: List[str] = []
    frame_array: List[int] = []
    error: Optional[Exception] = None

    def __init__(self, _pcap_file, display_filter="", **_kwargs):
        _FakeCapture.display_filter_array.append(display_filter)
        if _FakeCapture.error is not None:
            raise _FakeCapture.error

    def __enter__(self):
        return iter(_FakePacket(n) for n in _FakeCapture.frame_array)

    def __exit__(self, *_):
        return False


class _RecordingAnalyzer(PcapAnalyzer):
    """Records the frame numbers it receives."""

    def __init__(self, display_filter: str, failing_frame_set: Optional[Set[int]] = None):
        self._display_filter = display_filter
        self.frame_array: List[int] = []
        self._failing_frame_set = failing_frame_set or set()

    @property
    def display_filter(self) -> str:
        return self._display_filter

    def process(self, packet) -> None:
        if int(packet.number) in self._failing_frame_set:
            raise ValueError("malformed packet")
        self.frame_array.append(int(packet.number))

    def report(self) -> Metrics:
        return Metrics(du=DuMetrics(nof_paging_messages=len(self.frame_array)))


def _run(analyzer_array, frame_array, frame_filter_dict: Optional[Dict[int, Set[str]]], error=None):
    _FakeCapture.display_filter_array = []
    _FakeCapture.frame_array = frame_array
    _FakeCapture.error = error
    with (
        tempfile.NamedTemporaryFile(suffix=".pcap") as pcap,
        mock.patch.object(analyzer_module.pyshark, "FileCapture", _FakeCapture),
        mock.patch.object(analyzer_module, "_match_frames", return_value=frame_filter_dict) as match_frames,
    ):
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

    def test_frame_missing_from_matches_raises(self):
        paging, sib = _RecordingAnalyzer("paging"), _RecordingAnalyzer("sib")
        with self.assertRaisesRegex(PcapAnalysisError, "Frame 2 .* matches no filter"):
            _run([paging, sib], [1, 2], {1: {"paging"}})

    def test_tshark_failure_raises(self):
        paging = _RecordingAnalyzer("paging")
        with self.assertRaisesRegex(PcapAnalysisError, "TShark failed .* filter paging"):
            _run([paging], [1], None, error=RuntimeError("tshark crashed"))

    def test_analyzer_failures_raise_after_the_pass(self):
        paging, sib = _RecordingAnalyzer("paging", failing_frame_set={1, 3}), _RecordingAnalyzer("sib")
        with (
            self.assertRaisesRegex(PcapAnalysisError, "_RecordingAnalyzer on 2 packets"),
            self.assertLogs(level="ERROR"),
        ):
            _run([paging, sib], [1, 2, 3], {1: {"paging"}, 2: {"sib"}, 3: {"paging", "sib"}})
        # The failing packets don't stop the pass
        self.assertEqual(paging.frame_array, [])
        self.assertEqual(sib.frame_array, [2, 3])


class TestMatchFrames(unittest.TestCase):
    """Matching frames to filters fails loudly."""

    def setUp(self) -> None:
        patcher = mock.patch.object(analyzer_module.pyshark.tshark.tshark, "get_process_path", return_value="tshark")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_tshark_not_found_raises(self):
        error = analyzer_module.pyshark.tshark.tshark.TSharkNotFoundException("TShark not found")
        with mock.patch.object(analyzer_module.pyshark.tshark.tshark, "get_process_path", side_effect=error):
            with self.assertRaisesRegex(PcapAnalysisError, "TShark not found"):
                analyzer_module._match_frames("x.pcap", ("paging",), "")

    def test_unsupported_filter_characters_raise(self):
        for display_filter in ('ngap.name == "x"', "eth.addr == 00:11:22:33:44:55"):
            with self.assertRaises(PcapAnalysisError):
                analyzer_module._match_frames("x.pcap", (display_filter,), "")

    def test_tshark_error_raises(self):
        error = subprocess.CalledProcessError(2, "tshark", stderr="invalid filter")
        with mock.patch.object(analyzer_module.subprocess, "run", side_effect=error):
            with self.assertRaisesRegex(PcapAnalysisError, "invalid filter"):
                analyzer_module._match_frames("x.pcap", ("paging",), "")

    def test_unexpected_output_raises(self):
        result = subprocess.CompletedProcess("tshark", 0, stdout="not-a-frame\t✓\n")
        with mock.patch.object(analyzer_module.subprocess, "run", return_value=result):
            with self.assertRaises(PcapAnalysisError):
                analyzer_module._match_frames("x.pcap", ("paging",), "")


def _all_analyzer_classes() -> List[type]:
    for module_info in pkgutil.iter_modules(pcap_package.__path__):
        importlib.import_module(f"{pcap_package.__name__}.{module_info.name}")
    pending, class_array = list(PcapAnalyzer.__subclasses__()), []
    while pending:
        cls = pending.pop()
        pending += cls.__subclasses__()
        if not getattr(cls, "__abstractmethods__", None) and cls.__module__.startswith(pcap_package.__name__):
            class_array.append(cls)
    return class_array


class TestAnalyzerFilters(unittest.TestCase):
    """Every analyzer's display filter can be matched in the single tshark pass."""

    def test_filters_are_column_safe(self):
        class_array = _all_analyzer_classes()
        self.assertGreater(len(class_array), 30)
        for cls in class_array:
            with self.subTest(analyzer=cls.__name__):
                self.assertTrue(is_column_safe(cls().display_filter), cls().display_filter)


def _fail():
    raise PcapAnalysisError("tshark crashed")


class TestReportAnalysisError(unittest.TestCase):
    """A failed pcap analysis becomes an error of the Stop response."""

    def test_error_is_counted_and_described(self):
        response = StopResponse()
        with self.assertLogs(level="ERROR"):
            report_analysis_error(response, _fail)
        self.assertEqual(response.error_count, 1)
        self.assertEqual(response.error_msg, "Pcap analysis failed: tshark crashed")

    def test_first_error_message_is_kept(self):
        response = StopResponse(error_count=2, error_msg="Assertion failed")
        with self.assertLogs(level="ERROR"):
            report_analysis_error(response, _fail)
        self.assertEqual(response.error_count, 3)
        self.assertEqual(response.error_msg, "Assertion failed")

    def test_success_leaves_the_response_unchanged(self):
        response = StopResponse()
        report_analysis_error(response, lambda: None)
        self.assertEqual(response, StopResponse())

    def test_other_exceptions_propagate(self):
        def fail_otherwise():
            raise KeyError("bug")

        with self.assertRaises(KeyError):
            report_analysis_error(StopResponse(), fail_otherwise)


class TestGnbStop(unittest.TestCase):
    """A DU analysis failure fails the gNB Stop, and the CU analysis and metrics transform still run."""

    def test_du_failure_is_reported_and_the_rest_still_runs(self):
        gnb = object.__new__(OcuduGnb)
        # pylint: disable=protected-access
        gnb._du = mock.Mock(
            **{
                "get_metrics_parsing_arguments.return_value": (),
                "extract_metrics.side_effect": PcapAnalysisError("mac.pcap: tshark crashed"),
            }
        )
        gnb._cu = mock.Mock(**{"get_metrics_parsing_arguments.return_value": ()})
        gnb._metrics_json_path = "metrics.json"
        with (
            mock.patch.object(ocudu_gnb.BaseDriverSutHandler, "Stop", return_value=StopResponse()),
            mock.patch.object(ocudu_gnb, "transform_metrics") as transform_metrics,
            self.assertLogs(level="ERROR"),
        ):
            response = gnb.Stop(UInt32Value(value=0), None)
        self.assertEqual(response.error_count, 1)
        self.assertIn("mac.pcap: tshark crashed", response.error_msg)
        gnb._cu.extract_metrics.assert_called_once()
        transform_metrics.assert_called_once_with("metrics.json")


if __name__ == "__main__":
    unittest.main()
