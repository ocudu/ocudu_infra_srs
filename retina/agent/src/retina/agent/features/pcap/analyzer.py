# SPDX-FileCopyrightText: Copyright (C) 2021-2026 Software Radio Systems Limited
# SPDX-License-Identifier: BSD-3-Clause-Open-MPI

"""
Pcap analysis logic.
"""

import argparse
import importlib
import logging
import subprocess
import sys
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Callable, Dict, List, Sequence, Set, Tuple

import pyshark
from google.protobuf.text_format import MessageToString
from retina.protocol.base_pb2 import Metrics, StopResponse


class PcapAnalyzer(ABC):
    """
    Base class for pcap packet analyzers.

    Subclass this, implement `process` and `report`, and optionally override `display_filter`.
    """

    @property
    def tshark_params(self) -> Tuple[str, ...]:
        """
        custom parameters for tshark
        """
        return ()

    @property
    def display_filter(self) -> str:
        """
        display filter applied at the tshark level (most efficient).
        Return an empty string to receive all packets.
        """
        return ""

    @abstractmethod
    def process(self, packet) -> None:
        """Called for every packet that passes `display_filter`."""

    @abstractmethod
    def report(self) -> Metrics:
        """Called once when the capture ends. Return the analysis result."""


class PcapAnalysisError(RuntimeError):
    """The pcap analysis failed, so its metrics can't be trusted."""


def report_analysis_error(response: StopResponse, extract_metrics: Callable[[], None]) -> None:
    """Run *extract_metrics*. A PcapAnalysisError becomes an error of the Stop *response*, so the test fails with it."""
    try:
        extract_metrics()
    except PcapAnalysisError as err:
        logging.error("[Pcap Parsing] %s", err)
        response.error_count += 1
        response.error_msg = response.error_msg or f"Pcap analysis failed: {err}"


# Custom column syntax: '"title","%Cus:expression"'
_COLUMN_UNSAFE_CHARACTERS = ('"', ":")


def is_column_safe(display_filter: str) -> bool:
    """True if *display_filter* fits in a tshark custom column, as frame matching needs."""
    return not any(c in display_filter for c in _COLUMN_UNSAFE_CHARACTERS)


def _parse_frame_matches(output: str, display_filter_array: Sequence[str]) -> Dict[int, Set[str]]:
    """Parse `tshark -T tabs` output (frame number, then one column per filter, non-empty when it matches)."""
    frame_filter_dict: Dict[int, Set[str]] = {}
    for line in output.splitlines():
        column_array = line.split("\t")
        frame_filter_dict[int(column_array[0])] = {
            display_filter for display_filter, column in zip(display_filter_array, column_array[1:]) if column.strip()
        }
    return frame_filter_dict


def _match_frames(pcap_file: str, display_filter_array: Sequence[str], tshark_param: str) -> Dict[int, Set[str]]:
    """Frame number -> display filters it matches, from a single tshark pass. Frames matching none are left out."""
    unsafe_filter_array = [f for f in display_filter_array if not is_column_safe(f)]
    if unsafe_filter_array:
        raise PcapAnalysisError(f"Filters can't contain {_COLUMN_UNSAFE_CHARACTERS}: {unsafe_filter_array}")
    column_format = ",".join(
        ['"frame","%m"'] + [f'"f{i}","%Cus:({f}) && frame"' for i, f in enumerate(display_filter_array)]
    )
    try:
        output = subprocess.run(
            [
                pyshark.tshark.tshark.get_process_path(),
                "-r",
                pcap_file,
                *tshark_param.split(),
                "-Y",
                " || ".join(f"({f})" for f in display_filter_array),
                "-o",
                f"gui.column.format:{column_format}",
                "-T",
                "tabs",
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        return _parse_frame_matches(output, display_filter_array)
    except subprocess.CalledProcessError as err:
        raise PcapAnalysisError(f"TShark failed matching frames in {pcap_file}: {err.stderr.strip()}") from err
    except (OSError, ValueError, pyshark.tshark.tshark.TSharkNotFoundException) as err:
        raise PcapAnalysisError(f"Can't match frames to filters in {pcap_file}: {err}") from err


def _run_pass(
    pcap_file: str,
    display_filter: str,
    tshark_param: str,
    get_analyzers: Callable[[object], Sequence[PcapAnalyzer]],
) -> None:
    """
    One tshark pass over *pcap_file*: each packet goes to the analyzers *get_analyzers* returns for it.
    An analyzer failing on a packet doesn't stop the pass, the failures are raised at its end.
    """
    failure_dict: Dict[str, int] = {}
    try:
        with pyshark.FileCapture(
            pcap_file,
            keep_packets=False,
            display_filter=display_filter,
            custom_parameters=tshark_param.split() if tshark_param else [],
        ) as capture:
            for packet in capture:
                for analyzer in get_analyzers(packet):
                    try:
                        analyzer.process(packet)
                    except Exception:  # pylint: disable=broad-except
                        name = type(analyzer).__name__
                        if name not in failure_dict:
                            logging.exception("Error in %s while processing packet %s", name, packet.number)
                        failure_dict[name] = failure_dict.get(name, 0) + 1
    except PcapAnalysisError:
        raise
    except Exception as err:
        raise PcapAnalysisError(f"TShark failed on {pcap_file} for filter {display_filter}: {err}") from err
    if failure_dict:
        raise PcapAnalysisError(
            f"Analyzers failed processing packets of {pcap_file}: "
            + ", ".join(f"{name} on {count} packets" for name, count in failure_dict.items())
        )


def run_analyzers(pcap_file: str, analyzers: Sequence[PcapAnalyzer], tshark_param: str = "") -> Metrics:
    """
    Runs all analyzers against *pcap_file*.  *tshark_param* is passed verbatim
    to every tshark invocation (e.g. "--enable-heuristic rlc_nr_udp").

    With several display filters, a first tshark pass finds the filters each frame
    matches, and a single pyshark pass gives each packet to the analyzers of those filters.
    Every pass decodes the whole capture, so this costs two passes instead of one per filter.

    Raises PcapAnalysisError if tshark or an analyzer fails, so no partial metrics are reported.
    """

    if Path(pcap_file).exists():
        logging.info("[Pcap Parsing] %s", pcap_file)

        analyzers_grouped: Dict[str, List[PcapAnalyzer]] = {}
        for a in analyzers:
            if a.display_filter not in analyzers_grouped:
                analyzers_grouped[a.display_filter] = []
            analyzers_grouped[a.display_filter].append(a)

        if len(analyzers_grouped) == 1:
            display_filter, analyzers_with_same_filter = next(iter(analyzers_grouped.items()))
            _run_pass(pcap_file, display_filter, tshark_param, lambda _packet: analyzers_with_same_filter)
        elif analyzers_grouped:
            # Empty filter: every packet, no need to match frames
            all_packet_analyzers = analyzers_grouped.get("", [])
            filter_array = tuple(f for f in analyzers_grouped if f)
            frame_filter_dict = _match_frames(pcap_file, filter_array, tshark_param)

            def get_analyzers(packet) -> List[PcapAnalyzer]:
                matched_filter_set = frame_filter_dict.get(int(packet.number))
                if matched_filter_set is None:
                    if all_packet_analyzers:
                        return all_packet_analyzers
                    raise PcapAnalysisError(f"Frame {packet.number} of {pcap_file} matches no filter")
                return all_packet_analyzers + [a for f in matched_filter_set for a in analyzers_grouped[f]]

            union_filter = "" if all_packet_analyzers else " || ".join(f"({f})" for f in filter_array)
            _run_pass(pcap_file, union_filter, tshark_param, get_analyzers)

    else:
        logging.warning("[Pcap Parsing] file not found: %s", pcap_file)

    result = Metrics()
    for analyzer in analyzers:
        report = analyzer.report()
        logging.info("[Pcap Parsing] %s Output: %s", type(analyzer).__name__, MessageToString(report, as_one_line=True))
        result.MergeFrom(report)

    return result


############################################
# Logic to call this file to run analyzers #
############################################


def _this_package() -> str:
    if __package__:
        return __package__

    path = Path(__file__).resolve().parent
    parts: list = []
    while (path / "__init__.py").exists():
        parts.append(path.name)
        path = path.parent

    root = str(path)
    if root not in sys.path:
        sys.path.insert(0, root)

    return ".".join(reversed(parts))


def _load_analyzer(spec: str) -> PcapAnalyzer:
    parts = spec.rsplit(".", 1)
    if len(parts) != 2:
        raise ValueError(f"Invalid analyzer spec '{spec}': expected 'module.ClassName'")
    module_name, class_name = parts
    full_module = f"{_this_package()}.{module_name}"
    try:
        mod = importlib.import_module(full_module)
    except ImportError as exc:
        raise ImportError(f"Cannot import '{full_module}': {exc}") from exc
    cls = getattr(mod, class_name, None)
    if cls is None:
        raise AttributeError(f"'{class_name}' not found in '{full_module}'")
    analyzer: PcapAnalyzer = cls()
    return analyzer


def _main():
    logging.basicConfig(
        format="%(asctime)s \x1b[32;20m[%(levelname)s]\x1b[0m %(message)s",
        level=logging.INFO,
    )
    parser = argparse.ArgumentParser(
        description="Run pcap analyzers on a capture file and print results.",
        epilog="Example: python -m retina.agent.features.pcap.analyzer "
        "f1ap.pcap rrc.HandoverAnalyzer rrc.ReestablishmentAnalyzer ",
    )
    parser.add_argument("pcap_file", help="Path to the pcap/pcapng file")
    parser.add_argument(
        "analyzers",
        nargs="+",
        metavar="module.ClassName",
        help='Analyzer specs relative to this package, e.g. "rrc.HandoverAnalyzer"',
    )
    parser.add_argument("--tshark-param", help="Tshark Parameters", required=False, default="")
    args = parser.parse_args()

    instances = []
    for analyzer_name in args.analyzers:
        try:
            instances.append(_load_analyzer(analyzer_name))
        except (ValueError, ImportError, AttributeError) as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)

    results = run_analyzers(args.pcap_file, instances, args.tshark_param)
    logging.info("%s", MessageToString(results, as_one_line=True))


if __name__ == "__main__":
    _main()
