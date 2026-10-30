# SPDX-FileCopyrightText: Copyright (C) 2021-2026 Software Radio Systems Limited
# SPDX-License-Identifier: BSD-3-Clause-Open-MPI

"""
Amarisoft UE Agent
"""

import ipaddress
import json
import logging
import math
import os
from abc import ABCMeta
from contextlib import suppress
from dataclasses import dataclass, field as dataclass_field
from datetime import datetime
from threading import Event, Lock, Thread
from time import sleep
from typing import Dict, Generator, Optional, Set, Tuple

import grpc
import websocket
from google.protobuf.empty_pb2 import Empty
from google.protobuf.wrappers_pb2 import UInt32Value
from retina.protocol.base_pb2 import Metrics, StopResponse, Subscriber, UEDefinition
from retina.protocol.ue_pb2 import Position, UEAttachedInfo, UEStartInfo

from retina.agent.drivers.amarisoft_ws import AmarisoftBaseDriver, AmarisoftWebSocket
from retina.agent.drivers.base import notify_grpc_exception
from retina.agent.drivers.ue import SubscriberWithStatus, UEDriver
from retina.agent.drivers.ue_simulator import UESimulatorDriver
from retina.agent.features.executor import LocalExecutor, SshExecutor
from retina.agent.features.json_metrics.amarisoft_ue_metrics import AmarisoftUeMetricsAnalyzer
from retina.agent.features.sut_handler import StopInfo
from retina.agent.features.utils import get_module_variables
from retina.agent.parameters import template_defaults, testbed_defaults, ue_defaults
from retina.agent.templates import template_path
from retina.agent.tools.thread_affinity import pin_thread
from retina.agent.tools.threading import join_thread
from retina.agent.tools.time import TimeoutHandler


# pylint: disable=too-many-instance-attributes
@dataclass
class _CellInfo:
    rf_port: int
    band: int
    bandwidth: int
    dl_nr_arfcn: int
    ssb_nr_arfcn: int
    subcarrier_spacing: int
    ssb_subcarrier_spacing: int
    position: Position = dataclass_field(default_factory=Position)
    pdcch_log_filename: str = ""


@dataclass
class _RFSplit72Info:
    interface: str = ""
    du_mac_addr: str = ""


# pylint: disable=too-many-instance-attributes
class AmarisoftUeBase(AmarisoftBaseDriver, metaclass=ABCMeta):
    """
    Amarisoft lteue process common logic: configuration, launch, websocket, metrics and teardown.
    It doesn't define any gRPC role: AmarisoftUe (UE) and AmarisoftUeSimulator (UE simulator) add it.
    """

    AMARISOFT_STDOUT_NAME: str = "stdout"
    AMARISOFT_LOG_FILENAME: str = "ue.log"
    AMARISOFT_CONF_FILE_BASE_NAME: str = "amarisoft_ue_base.cfg"
    AMARISOFT_CONF_FILE_DATA_NAME: str = "amarisoft_ue_data.cfg"
    AMARISOFT_CONF_FILE_FINAL_NAME: str = "amarisoft_ue.cfg"
    AMARISOFT_START_UP_TIMEOUT: int = 5
    AMARISOFT_POWER_ON_SLEEP: float = 0.3
    AMARISOFT_S72_TX_THREAD: str = "lteue:s72-tx"
    AMARISOFT_S72_TX_THREAD_TIMEOUT: float = 30
    AMARISOFT_WAIT_BEFORE_STOP: int = 3
    AMARISOFT_VERSION_REGEX: str = r"UE version (.*), Copyright"
    AMARISOFT_PWS_MSG_EVENT: str = "pws_msg"
    # 3GPP TS 23.041 table 9.4.1.2.2-1: ETWS message identifiers end at 0x1104
    # (0x1105-0x1111 reserved); CMAS/EU-Alert/KPAS identifiers start at 0x1112.
    AMARISOFT_CMAS_MESSAGE_ID_THRESHOLD: int = 0x1112
    _METRICS_ENCODING: str = "utf-8"

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._amarisoft_lock: Lock = Lock()
        self._metrics_lock: Lock = Lock()
        self._ue_analyzer: AmarisoftUeMetricsAnalyzer = AmarisoftUeMetricsAnalyzer()
        # message_id -> count, snapshotted at Stop() (like the "stats" aggregate is)
        self._pws_msg_counts_snapshot: Dict[int, int] = {}
        self._metrics_file_closed: bool = True

    def _get_binary_name(self) -> str:
        return "lteue"

    def _get_subscriber_array(self) -> Tuple[Subscriber, ...]:
        """
        Subscribers (UEs) to write in the lteue configuration. None by default: lteue config defines them.
        """
        return ()

    @staticmethod
    def _validate_start_request(request: UEStartInfo) -> None:
        if len(request.du_definition) > 1 and ue_defaults.num_cells * max(
            ue_defaults.nof_antennas_dl, ue_defaults.nof_antennas_ul
        ) > len(request.du_definition):
            logging.warning(
                "Number of cells (%d) and antennas (%d) exceeds the number of DU definitions (%d)",
                ue_defaults.num_cells,
                max(ue_defaults.nof_antennas_dl, ue_defaults.nof_antennas_ul),
                len(request.du_definition),
            )
            raise ValueError(
                f"Number of cells ({ue_defaults.num_cells}) and antennas "
                f"({max(ue_defaults.nof_antennas_dl, ue_defaults.nof_antennas_ul)}) "
                f"exceeds the number of DU definitions ({len(request.du_definition)})"
            )

    def _render_config(self, request: UEStartInfo) -> str:
        if testbed_defaults.type == "ru":
            if len(testbed_defaults.ru_network_interface) != len(testbed_defaults.ru_du_mac_addr):
                logging.warning("Incorrect split 7.2 request: RU properties in the testbed should have the same size")
                raise ValueError("The UE agent can't be started in split 7.2 mode due to incorrect testbed parameters")

            if ue_defaults.num_cells > len(testbed_defaults.ru_network_interface):
                logging.warning(
                    "Incorrect split 7.2 config: %s cells are requested while "
                    "%s network interfaces are supported by the testbed",
                    ue_defaults.num_cells,
                    len(testbed_defaults.ru_network_interface),
                )
                raise ValueError("The UE agent can't be started in split 7.2 mode due to incorrect config")

        subscriber_array = self._get_subscriber_array()
        prach_ports = str(list(range(4, 4 + ue_defaults.nof_antennas_ul)))
        sample_rate = testbed_defaults.sample_rate if ue_defaults.sample_rate < 0 else ue_defaults.sample_rate
        nb_threads_args = "".join(
            f", {name}: {value}"
            for name, value in (
                ("nb_threads_dl", ue_defaults.nb_threads_dl),
                ("nb_threads_ul", ue_defaults.nb_threads_ul),
            )
            if value > 0
        )
        return self._render(
            filename=self.AMARISOFT_CONF_FILE_FINAL_NAME,
            templates={
                self.AMARISOFT_CONF_FILE_BASE_NAME: template_defaults.main,
                self.AMARISOFT_CONF_FILE_DATA_NAME: template_defaults.ue,
            },
            prefix="{",
            suffix="\n}",
            values={
                **get_module_variables(testbed_defaults),
                **get_module_variables(ue_defaults),
                # Logging
                **self._get_log_variables(ue_defaults.log_level, self.AMARISOFT_LOG_FILENAME),
                # RF drivers
                # Indexed by the template to apply rx_port_list
                "zmq_def": tuple(
                    (
                        f"tcp://*:{testbed_defaults.port_array[i]}",
                        f"tcp://{request.du_definition[i if len(request.du_definition) > 1 else 0].zmq_ip}:"
                        + str(
                            request.du_definition[i if len(request.du_definition) > 1 else 0].zmq_port_array[
                                i if len(request.du_definition) == 1 else 0
                            ]
                        ),
                    )
                    for i in range(
                        ue_defaults.num_cells * max(ue_defaults.nof_antennas_dl, ue_defaults.nof_antennas_ul)
                    )
                ),
                "s72_def": tuple(
                    _RFSplit72Info(
                        interface=testbed_defaults.ru_network_interface[i],
                        du_mac_addr=testbed_defaults.ru_du_mac_addr[i],
                    )
                    for i in range(ue_defaults.num_cells if testbed_defaults.type == "ru" else 0)
                ),
                "prach_ports": prach_ports,
                "sdr_driver_args": f"type={testbed_defaults.model}," f"{testbed_defaults.args}",
                "tx_gain": testbed_defaults.tx_gain if ue_defaults.tx_gain < 0 else ue_defaults.tx_gain,
                "rx_gain": testbed_defaults.rx_gain if ue_defaults.rx_gain < 0 else ue_defaults.rx_gain,
                # Cell
                "sample_rate": sample_rate,
                "cell_array": tuple(
                    _CellInfo(
                        rf_port=i,
                        band=ue_defaults.cells[i]["band"] if ue_defaults.cells else -1,
                        bandwidth=ue_defaults.cells[i]["bandwidth"] if ue_defaults.cells else -1,
                        dl_nr_arfcn=ue_defaults.cells[i]["dl_nr_arfcn"] if ue_defaults.cells else -1,
                        ssb_nr_arfcn=ue_defaults.cells[i]["ssb_nr_arfcn"] if ue_defaults.cells else -1,
                        subcarrier_spacing=(ue_defaults.cells[i]["subcarrier_spacing"] if ue_defaults.cells else -1),
                        ssb_subcarrier_spacing=(
                            ue_defaults.cells[i]["ssb_subcarrier_spacing"] if ue_defaults.cells else -1
                        ),
                        position=Position(
                            x=i * ue_defaults.cell_position_offset[0],
                            y=i * ue_defaults.cell_position_offset[1],
                            z=i * ue_defaults.cell_position_offset[2],
                        ),
                        pdcch_log_filename=(
                            self.get_filepath_in_report_folder(f"ue_pdcch_{i}.log") if ue_defaults.pdcch_log else ""
                        ),
                    )
                    for i in range(ue_defaults.num_cells)
                ),
                # UE List
                "ue_count": len(subscriber_array),
                "subscriber_array": subscriber_array,
                "subnet_prefix": str(
                    ipaddress.ip_network(f"{request.fivegc_definition[0].tun_ip}/16", False).network_address
                ).replace(".0", ""),
                # HW related cell info
                "cell_ru_cfg": (
                    (
                        f"s72: {{rtc_id: 0x0000, ud_comp_hdr: 0x91, port_mapping_prach: {prach_ports}, gen_prb0: true}}"
                        if testbed_defaults.type == "ru"
                        else f"sample_rate: {sample_rate / 1000000}"
                    )
                    + nb_threads_args
                ),
            },
        )

    def _launch_lteue(self, request: UEStartInfo) -> None:
        """
        Render the config, start lteue (retrying while the license is in use) and wait until the cells are up.
        Caller holds _amarisoft_lock.
        """
        config_file = self._render_config(request)

        logfile = self.get_filepath_in_report_folder(self.AMARISOFT_STDOUT_NAME + ".log")
        self._last_log_array = (
            logfile,
            self.get_filepath_in_report_folder(self.AMARISOFT_LOG_FILENAME),
        )

        timeout_handler = TimeoutHandler(
            request.start_info.timeout if request.start_info.timeout else self.AMARISOFT_START_UP_TIMEOUT,
            msg="Amarisoft lteue start timeout reached",
        )

        # Add -t flag for ZMQ mode to use radio-derived clock
        zmq_args = ["-t"] if testbed_defaults.type == "zmq" else []
        # Every core but the S72 TX one, so lteue sizes its PHY pools without it
        s72_tx_core = self._s72_tx_core()
        affinity_args = (
            ["taskset", "-c", ",".join(str(cpu) for cpu in sorted(os.sched_getaffinity(0) - {s72_tx_core}))]
            if s72_tx_core is not None
            else []
        )
        binary = self._executor.find_in_path(self._get_binary_name()) if affinity_args else self._get_binary_name()

        # Launch (and launch again while the license is in use)
        while True:
            self.start_sut(
                *(item for pre_command in request.start_info.pre_commands for item in pre_command.split(" ")),
                *affinity_args,
                binary,
                *zmq_args,
                config_file,
                *(item for post_command in request.start_info.post_commands for item in post_command.split(" ")),
                logfile=logfile,
                dryrun=request.start_info.dryrun,
            )
            if request.start_info.dryrun or self._is_license_available(timeout_handler):
                break

        if not request.start_info.dryrun:
            self._pin_s72_tx_thread()

        try:
            self._websocket = AmarisoftWebSocket()
            if ue_defaults.pws_events:
                # pws_msg events aren't self-identifying: "message" holds
                # the decoded warning-text array (not the string
                # "pws_msg"), and "message_id"/"serial_number" are the
                # 3GPP PWS Message Identifier/Serial Number, not
                # request-correlation IDs. Match on that distinctive
                # shape instead.
                self._websocket.register_event(
                    self.AMARISOFT_PWS_MSG_EVENT,
                    matcher=lambda msg: "serial_number" in msg and isinstance(msg.get("message"), list),
                    key_fn=lambda msg: (msg.get("ue_id"), msg.get("message_id")),
                )
        except (ConnectionRefusedError, ConnectionResetError) as err:
            raise ChildProcessError("Process has died") from err

        self._ue_analyzer = AmarisoftUeMetricsAnalyzer()
        self._metrics_file_closed = False

        if testbed_defaults.type == "ru":
            if self._process is not None and self._process.stdin is not None:
                with suppress(BrokenPipeError):
                    # Enter (stop previous command) + t
                    self._process.stdin.write("\nt s72\n")
                    self._process.stdin.flush()

        while timeout_handler.not_reached():
            cells: Dict = self._websocket.send_command_and_wait_response(message="config_get").get("cells", {})
            if all("pci" in cell_info for cell_info in cells.values()):
                break
            sleep(self.AMARISOFT_POWER_ON_SLEEP)

    def _s72_tx_core(self) -> Optional[int]:
        """
        Core reserved for the S72 TX thread, or None when not applicable. Local runs only (same PID namespace).
        """
        if (
            testbed_defaults.type != "ru"
            or not ue_defaults.s72_tx_dedicated_core
            or not isinstance(self._executor, LocalExecutor)
            or isinstance(self._executor, SshExecutor)
        ):
            return None
        cpus = os.sched_getaffinity(0)
        if len(cpus) < 2:
            logging.warning("Only %d CPU available, S72 TX thread shares cores with lteue", len(cpus))
            return None
        return max(cpus)

    def _pin_s72_tx_thread(self) -> None:
        """
        Move the S72 TX thread to its reserved core, off the PHY workers that would otherwise preempt it.
        Runs in the background from launch: sim_events may start traffic before the cells are reported up.
        """
        core = self._s72_tx_core()
        if core is None:
            return
        # Bound to this launch: a later lteue gets its own search
        process = self._process
        Thread(
            target=pin_thread,
            args=(
                self.AMARISOFT_S72_TX_THREAD,
                {core},
                self.AMARISOFT_S72_TX_THREAD_TIMEOUT,
                lambda: process is not None and process.is_running(),
            ),
            name="s72_tx_affinity",
            daemon=True,
        ).start()

    def _after_launch(self) -> None:
        """
        Check lteue is still reachable and set the console trace
        """
        if self._websocket is None or not self._websocket.connected:
            raise ChildProcessError("Process has died")

        if self._process is not None and self._process.stdin is not None:
            with suppress(BrokenPipeError):
                # Enter (stop previous command) + optionally t
                self._process.stdin.write("\nt\n" if ue_defaults.console_trace else "\n")
                self._process.stdin.flush()

    def _check_lteue_alive(self) -> None:
        if not self._check_alive_thread.is_alive():
            raise ChildProcessError("Process has died")

    def _teardown_lteue_unlock(self) -> None:
        """
        Read the final stats, quit lteue and close the metrics file. Caller holds _amarisoft_lock.
        """
        if self._process is not None and self._websocket is not None:
            self._pws_msg_counts_snapshot = self._pws_msg_counts_by_id(subscriber_id=None)
            # Only the first Stop still reaches the websocket
            if self._websocket.connected:
                sleep(self.AMARISOFT_WAIT_BEFORE_STOP)
                try:
                    self._get_stats()
                    self._websocket.quit()
                except TimeoutError:
                    # Stuck lteue (e.g. ZMQ peer died): close the websocket, Stop kills the process
                    logging.warning("lteue is not responding, it will be killed")
                    self._websocket.close()
            # Close metrics file
            if not self._metrics_file_closed:
                self._metrics_file_closed = True
                with open(
                    self.get_filepath_in_report_folder(ue_defaults.metrics_filename_json),
                    "a+",
                    encoding=self._METRICS_ENCODING,
                ) as fd:
                    if fd.tell() > 0:
                        fd.write("]")

    def _stop_binary(self, stop_timeout: int = 0) -> StopInfo:
        process_running = self._process is not None and self._process.is_running()
        if process_running:
            sleep(self.AMARISOFT_WAIT_BEFORE_STOP)
        stop_info = super()._stop_binary(stop_timeout)
        # Clean binary generated files from report folder
        if process_running:
            for path_object in self.get_current_report_folder().rglob("*"):
                if path_object.is_file() and path_object.suffix == ".bin":
                    path_object.unlink()
        return stop_info

    @property
    def _warning_regex(self) -> str:
        return (
            r"^.*Warning(?!.*unused property)(?!.*CPU hyperthreading is enabled).*$"
            r"|^.*s72 timestamp rollback on.*$"
            r"|^.*\[S72\].*(?:missing prb for symbol|packet too late for).*$"
            r"|^.*\[TRX\].*packet\(s\) late.*$"
            r"|^.*scheduled during measurement gap.*$"
        )

    @property
    def _error_regex(self) -> str:
        return r"^.*(?:Error|Unknown message).*$"

    def _save_metrics_unlock(self, metric_info: Dict) -> None:
        """
        Append a ue_get or stats response to the metrics file. Caller holds _metrics_lock.
        """
        if not metric_info:
            return
        with open(
            self.get_filepath_in_report_folder(ue_defaults.metrics_filename_json),
            "a+",
            encoding=self._METRICS_ENCODING,
        ) as fd:
            if fd.tell() == 0:
                # First line
                fd.write("[")
                fd.flush()
            else:
                fd.write("," + os.linesep)
            fd.write(json.dumps(metric_info))

    def _get_stats(self, response_timeout: float = 30) -> Dict:
        if self._websocket is None:
            raise ChildProcessError("Process has died")
        stats = self._websocket.send_command_and_wait_response(
            response_timeout=response_timeout, message="stats", samples=False, rf=True
        )
        with self._metrics_lock:
            self._save_metrics_unlock(stats)
            self._ue_analyzer.process(stats)
        return stats

    def _pws_msg_counts_by_id(self, subscriber_id: Optional[int]) -> Dict[int, int]:
        """
        Per-message-id pws_msg counts from the live websocket, summed across
        UEs matching `subscriber_id` (or all UEs if None).
        """
        counts: Dict[int, int] = {}
        if self._websocket is None:
            return counts
        for (ue_id, message_id), count in self._websocket.event_counts(self.AMARISOFT_PWS_MSG_EVENT).items():
            if subscriber_id is not None and ue_id != subscriber_id:
                continue
            counts[message_id] = counts.get(message_id, 0) + count
        return counts

    def _add_ue_metrics(self, metrics: Metrics, ue_ids: Optional[Set[Tuple[int, int]]], pws_counts: Dict[int, int]):
        """
        Add the lteue metrics (all UEs if `ue_ids` is None) and the pws_msg counts to `metrics`
        """
        metrics.MergeFrom(self._ue_analyzer.report(ue_ids))
        for message_id, count in pws_counts.items():
            if message_id < self.AMARISOFT_CMAS_MESSAGE_ID_THRESHOLD:
                metrics.aggregate.nof_etws_msg_received += count
            else:
                metrics.aggregate.nof_cmas_msg_received += count


class AmarisoftUe(UEDriver, AmarisoftUeBase):
    """
    Amarisoft UE Agent: Retina drives each virtual UE (one subscriber per client)
    """

    AMARISOFT_STOP_TIMEOUT: int = 64
    AMARISOFT_UE_INFO_WAIT: float = 0.6
    AMARISOFT_ATTACH_WAIT: float = 4
    AMARISOFT_WAIT_BETWEEN_TRAFFIC_AND_STOP: int = 20

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._5gc_mask: int
        # Dict of subscriber for each client
        self._subscriber_client_dict: Dict[str, SubscriberWithStatus] = {}
        self._subscriber_count: int = 0
        self._peer_ue_ids: Dict[str, Set[Tuple[int, int]]] = {}  # peer -> set of (rnti, pci)

    def GetDefinition(self, request: Empty, context: grpc.ServicerContext) -> UEDefinition:
        ue_definition: UEDefinition = super().GetDefinition(request, context)

        if context.peer() not in self._subscriber_client_dict:
            # New subscriber
            with self._amarisoft_lock:
                self._subscriber_count += 1

                # Change the imsi by adding the internal subscriber_id
                # so each connection has a different subscriber
                ue_definition.subscriber.imsi = str(int(ue_definition.subscriber.imsi) + self._subscriber_count).zfill(
                    len(ue_definition.subscriber.imsi)
                )
                ue_definition.subscriber.tel = ue_definition.subscriber.tel + self._subscriber_count
                if len(ue_defaults.ue_sds) >= self._subscriber_count:
                    ue_definition.subscriber.sd = ue_defaults.ue_sds[self._subscriber_count - 1]

                # Add to the dictionary: peer - subscriber(+status)
                self._subscriber_client_dict[context.peer()] = SubscriberWithStatus(
                    ue_definition.subscriber, self._subscriber_count
                )
        else:
            # Existing subscriber. Reuse imsi
            ue_definition.subscriber.imsi = self._subscriber_client_dict[context.peer()].subscriber.imsi
            ue_definition.subscriber.tel = self._subscriber_client_dict[context.peer()].subscriber.tel
            ue_definition.subscriber.sd = self._subscriber_client_dict[context.peer()].subscriber.sd

        return ue_definition

    def _get_subscriber_array(self) -> Tuple[Subscriber, ...]:
        return tuple(
            map(
                lambda item: item.subscriber,
                sorted(
                    self._subscriber_client_dict.values(),
                    key=lambda item: item.subscriber_id,
                ),
            )
        )

    @property
    def _any_virtual_ue_already_started(self) -> bool:
        return any(
            map(
                lambda sub_with_status: sub_with_status.started,
                self._subscriber_client_dict.values(),
            )
        )

    def Start(self, request: UEStartInfo, context: grpc.ServicerContext) -> Empty:
        with notify_grpc_exception(context):
            self._validate_start_request(request)
            with self._amarisoft_lock:
                return self._start_unlock(request, context)

    def _start_unlock(self, request: UEStartInfo, context: grpc.ServicerContext) -> Empty:
        if not self._any_virtual_ue_already_started:
            self._stop_unlock(UInt32Value(value=request.start_info.timeout), context.peer())
            self._5gc_mask = request.fivegc_definition[0].tun_mask
            self._launch_lteue(request)
            self._peer_ue_ids.clear()

        self._after_launch()

        if len(self._subscriber_client_dict) > 0:
            subscriber_id = self._subscriber_client_dict[context.peer()].subscriber_id
            assert self._websocket is not None  # checked by _after_launch
            self._websocket.send_command_and_wait_response(message="power_on", ue_id=subscriber_id)
            sleep(self.AMARISOFT_POWER_ON_SLEEP)
            self._subscriber_client_dict[context.peer()].started = True
            logging.info("Power on user with id %s", subscriber_id)
        else:
            logging.warning("No subscriber defined (GetDefinition not called): no UE powered on")

        self._check_lteue_alive()
        return Empty()

    def WaitUntilAttached(self, request: UInt32Value, context: grpc.ServicerContext) -> UEAttachedInfo:
        with notify_grpc_exception(context):
            for ue_info in self._ue_get(
                context_peer=context.peer(),
                update=False,
                timeout=request.value,
                interval=self.AMARISOFT_UE_INFO_WAIT,
            ):
                for apn in ue_info.get("pdn_list", []):
                    if apn.get("apn", "").startswith(ue_defaults.apn):
                        ipv4 = apn["ipv4"]
                        logging.info(
                            "Attached user with id %s (msg id %s)",
                            self._subscriber_client_dict[context.peer()].subscriber_id,
                            ue_info["message_id"],
                        )
                        sleep(self.AMARISOFT_ATTACH_WAIT)
                        return UEAttachedInfo(
                            ipv4=ipv4,
                            ipv4_gateway=str(
                                ipaddress.ip_network(f"{ipv4}/{self._5gc_mask}", False).network_address + 1
                            ),
                            rnti=int(ue_info["rnti"]),
                            ue_id=int(ue_info["ue_id"]),
                        )
        return UEAttachedInfo()

    def Stop(self, request: UInt32Value, context: Optional[grpc.ServicerContext]) -> StopResponse:
        with self._amarisoft_lock:
            response = self._stop_unlock(request, context.peer() if context is not None else "unknown")
            if response is not None:
                return response
            return super().Stop(request, context)

    # pylint: disable=too-many-branches
    def _stop_unlock(self, request: UInt32Value, context_peer: str) -> Optional[StopResponse]:

        if self._any_virtual_ue_already_started and context_peer in self._subscriber_client_dict:
            subscriber_id = self._subscriber_client_dict[context_peer].subscriber_id

            if not self._subscriber_client_dict[context_peer].started:
                # Already stopped
                logging.info("UE %s already stopped", subscriber_id)
                return StopResponse()

            try:
                if self._websocket is None or not self._websocket.connected:
                    raise ChildProcessError("Process has died")
                try:
                    time_spend_after_traffic = (datetime.now() - self._last_traffic_timestamp).total_seconds()
                    if time_spend_after_traffic < self.AMARISOFT_WAIT_BETWEEN_TRAFFIC_AND_STOP:
                        logging.info("Waiting for traffic to be scheduled before powering off")
                        sleep(self.AMARISOFT_WAIT_BETWEEN_TRAFFIC_AND_STOP - time_spend_after_traffic)
                    timeout_value = (
                        request.value if request.value > 0 else (self.AMARISOFT_STOP_TIMEOUT / self._subscriber_count)
                    )
                    logging.info("Stopping UE %s with timeout %s seconds", subscriber_id, timeout_value)
                    timeout_handler = TimeoutHandler(timeout_value)
                    self._validate_state(
                        context_peer=context_peer,
                        cmd="deregister",
                        field="rrc_state",
                        state_list=("idle",),
                        timeout=timeout_handler.get_remaining_timeout(),
                    )
                    self._validate_state(
                        context_peer=context_peer,
                        cmd="power_off",
                        field="emm_state",
                        state_list=("power off",),
                        timeout=timeout_handler.get_remaining_timeout(),
                    )
                except TimeoutError:
                    # We send a final power_off
                    logging.warning("Timeout reached while trying to stop UE %s in a safe way", subscriber_id)
                    self._websocket.send_command_and_wait_response(message="power_off", ue_id=subscriber_id)
                    # Last status query to save metrics
                    for _ in self._ue_get(
                        context_peer=context_peer,
                        update=False,
                        timeout=self.AMARISOFT_STOP_TIMEOUT,
                    ):
                        break

            except (ChildProcessError, websocket.WebSocketConnectionClosedException):
                logging.warning("Can not stop UE %s in a safe way due to a process error", subscriber_id)

            self._subscriber_client_dict[context_peer].started = False
            logging.info("Power off UE id %s", subscriber_id)

            # After power off this virtualUE, there are still some active virtual UEs,
            # so we can't call real Stop, just return success
            if self._any_virtual_ue_already_started:
                return StopResponse()
            self._subscriber_client_dict.clear()
            self._subscriber_count = 0

        elif self._any_virtual_ue_already_started and context_peer not in self._subscriber_client_dict:
            # There are virtual UEs started BUT the client that request the stop is UNKNOWN
            # Causes:
            #  1 - Virtual UEs not stopped in the test and this is final Stop called by agent itself
            #  2 - Unknown client
            # Then we need to power_off all virtualUEs and stop everything
            logging.warning("Unknown client [%s]. Stopping all virtual UEs", context_peer)

            for (
                active_context_peer,
                sub_with_status,
            ) in list(self._subscriber_client_dict.items()):
                if sub_with_status.started:
                    self._stop_unlock(request, active_context_peer)
            return None

        # No pending virtual UEs to stop or sut already stopped
        self._teardown_lteue_unlock()
        return None

    def _validate_state(
        self,
        *,
        context_peer: str,
        cmd: str,
        field: str,
        state_list: Tuple[str, ...],
        timeout: float = AMARISOFT_STOP_TIMEOUT,
    ):  # pylint: disable=too-many-arguments
        subscriber_id = self._subscriber_client_dict[context_peer].subscriber_id

        if self._websocket is None or not self._websocket.connected:
            raise ChildProcessError("Process has died")

        # Run command
        self._websocket.send_command_and_wait_response(message=cmd, ue_id=subscriber_id)

        # Query ue status with timeout
        for ue_info in self._ue_get(
            context_peer=context_peer,
            update=True,
            timeout=timeout,
        ):
            if ue_info.get(field, "") in state_list:
                return

    # pylint: disable=too-many-arguments,too-many-positional-arguments
    def _ue_get(
        self,
        *,
        context_peer: str,
        update: bool,
        timeout: Optional[float] = -1,
        interval: float = 0,
        timeout_msg: str = "Timeout reached",
    ) -> Generator[Dict, None, None]:
        # Query ue status with timeout
        subscriber_id = self._subscriber_client_dict[context_peer].subscriber_id
        timeout_handler = TimeoutHandler(timeout, msg=timeout_msg)
        while True:
            if self._websocket is None:
                raise ChildProcessError("Process has died")
            if update:
                response = self._websocket.send_command_and_wait_response(
                    message="ue_get",
                    ue_id=subscriber_id,
                    update=True,
                    timeout=math.ceil(timeout_handler.get_remaining_timeout()),
                )
            else:
                sleep(interval)
                response = self._websocket.send_command_and_wait_response(
                    message="ue_get",
                    ue_id=subscriber_id,
                )

            with self._metrics_lock:
                # Save metrics into file
                self._save_metrics_unlock(response)
                # Save metrics from ue_get
                self._parse_metrics(context_peer, response)

            for ue_info in response.get("ue_list", ()):
                if ue_info["ue_id"] == subscriber_id:
                    yield {**ue_info, "message_id": response["message_id"]}

            if update:
                try:
                    timeout_handler.not_reached()
                except TimeoutError:
                    # When timeout is reached for a ue_get+update operation
                    # Let's do a final extra request with ue_get+update
                    update = False
                    continue

            timeout_handler.not_reached()

    def _parse_metrics(self, context_peer: str, metric_info: Dict):
        subscriber_id = self._subscriber_client_dict[context_peer].subscriber_id
        self._ue_analyzer.process(metric_info)
        subscriber_ue_list = [u for u in metric_info.get("ue_list", []) if u.get("ue_id") == subscriber_id]
        peer_ids = self._peer_ue_ids.setdefault(context_peer, set())
        for ue_info in subscriber_ue_list:
            rnti = ue_info.get("rnti", 0)
            for cell_info in ue_info.get("cells", []):
                peer_ids.add((rnti, cell_info["pci"]))

    def GetMetrics(self, request: Empty, context: grpc.ServicerContext) -> Metrics:
        metrics = super().GetMetrics(request, context)
        peer = context.peer()
        if peer in self._subscriber_client_dict:
            self._add_ue_metrics(
                metrics,
                ue_ids=self._peer_ue_ids.get(peer),
                pws_counts=self._pws_msg_counts_by_id(self._subscriber_client_dict[peer].subscriber_id),
            )
        else:
            # Stop() already cleared _subscriber_client_dict, so per-UE
            # attribution is gone; fall back to the snapshot taken at Stop()
            # time, same as the "stats"-derived aggregate above does.
            # The launcher relies on this: it queries one stub per agent (_one_stub_per_agent).
            self._add_ue_metrics(metrics, ue_ids=None, pws_counts=self._pws_msg_counts_snapshot)
        return metrics


class AmarisoftUeSimulator(UESimulatorDriver, AmarisoftUeBase):
    """
    Amarisoft UE simulator Agent: lteue drives the simulated UEs on its own (no per client subscriber, no power_on)
    """

    AMARISOFT_STATS_POLL_PERIOD: float = 1
    AMARISOFT_STATS_POLL_TIMEOUT: float = 5

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._stats_poll_thread: Optional[Thread] = None
        self._stats_poll_event: Event = Event()

    def Start(self, request: UEStartInfo, context: grpc.ServicerContext) -> Empty:
        with notify_grpc_exception(context):
            self._validate_start_request(request)
            with self._amarisoft_lock:
                self._stop_lteue_unlock()
                self._launch_lteue(request)
                self._start_stats_poll()
                self._after_launch()
                logging.info("UE simulator: lteue drives the simulated UEs")
                self._check_lteue_alive()
                return Empty()

    def Stop(self, request: UInt32Value, context: Optional[grpc.ServicerContext]) -> StopResponse:
        with self._amarisoft_lock:
            self._stop_lteue_unlock()
            return super().Stop(request, context)

    def _stop_lteue_unlock(self) -> None:
        # Stop the stats poll first. It must not write to the metrics file after the file is closed.
        self._stop_stats_poll()
        self._teardown_lteue_unlock()

    def GetMetrics(self, request: Empty, context: grpc.ServicerContext) -> Metrics:
        metrics = super().GetMetrics(request, context)
        self._add_ue_metrics(metrics, ue_ids=None, pws_counts=self._pws_msg_counts_snapshot)
        return metrics

    def _start_stats_poll(self) -> None:
        self._stop_stats_poll()
        self._stats_poll_event = Event()
        self._stats_poll_thread = Thread(target=self._poll_stats, args=(self._stats_poll_event,))
        self._stats_poll_thread.start()

    def _stop_stats_poll(self) -> None:
        self._stats_poll_event.set()
        if self._stats_poll_thread is not None:
            join_thread(self._stats_poll_thread)
            self._stats_poll_thread = None

    def _poll_stats(self, stop_event: Event) -> None:
        """
        Read the stats periodically, and the UE states if save_ue_states is set.

        lteue quits on its own and closes the websocket.
        Stop then cannot read the final stats, so the last stats read before the quit gives the metrics.
        The UE config must keep the UE idle for a few seconds before the quit, so that a read occurs in that time.
        """
        while not stop_event.wait(self.AMARISOFT_STATS_POLL_PERIOD):
            if self._websocket is None or not self._websocket.connected:
                return
            try:
                self._get_stats(response_timeout=self.AMARISOFT_STATS_POLL_TIMEOUT)
                if ue_defaults.save_ue_states:
                    self._save_ue_states(response_timeout=self.AMARISOFT_STATS_POLL_TIMEOUT)
            except TimeoutError:
                logging.debug("No response to the stats or ue_get request")
            except (ChildProcessError, OSError, websocket.WebSocketException):
                return

    def _save_ue_states(self, response_timeout: float) -> None:
        """
        Save the state of every simulated UE to the metrics file.

        The ue_get response has the per-cell values that the stats lack, like the DL SNR and CQI and, with the channel
        simulator, the simulated path loss and the UE position. It only goes to the metrics file, not to the reported
        metrics.
        """
        if self._websocket is None:
            raise ChildProcessError("Process has died")
        ue_states = self._websocket.send_command_and_wait_response(response_timeout=response_timeout, message="ue_get")
        with self._metrics_lock:
            self._save_metrics_unlock(ue_states)


class LocalAmarisoftUe(AmarisoftUe):  # pylint: disable=too-many-ancestors
    """
    Amarisoft UE Agent for local execution
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs, executor=LocalExecutor())
        testbed_defaults.api_address = testbed_defaults.ip


class LocalAmarisoftUeSimulator(AmarisoftUeSimulator):  # pylint: disable=too-many-ancestors
    """
    Amarisoft UE simulator Agent for local execution.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs, executor=LocalExecutor())
        testbed_defaults.api_address = testbed_defaults.ip


class RemoteAmarisoftUe(AmarisoftUe):  # pylint: disable=too-many-ancestors
    """
    Amarisoft UE Agent for remote execution
    """

    _ZMQ_DRIVER = "trx_ocudu.so"
    _NETNS_TUN_SH = "amarisoft_ue_tun_netns.sh"

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs, executor=SshExecutor())

    def _get_sut_version(self) -> str:
        return ""

    def GetDefinition(self, request: Empty, context: grpc.ServicerContext) -> UEDefinition:
        testbed_defaults.ip_zmq = testbed_defaults.api_address
        return super().GetDefinition(request, context)

    def _start_unlock(self, request: UEStartInfo, context: grpc.ServicerContext) -> Empty:
        if not self._any_virtual_ue_already_started:
            self.GetDefinition(Empty(), context)  # Force ip tweak
            remote_tun_sh = str(self._get_amarisoft_folder().joinpath(self._NETNS_TUN_SH))
            self._executor.copy_file(template_path(self._NETNS_TUN_SH), remote_tun_sh)
            ue_defaults.tun_sh_path = remote_tun_sh
        return super()._start_unlock(request, context)

    def start_sut(self, *args, **kwargs) -> None:
        if testbed_defaults.type == "zmq":
            zmq_driver_path = str(self._get_amarisoft_folder().joinpath(self._ZMQ_DRIVER))
            self._executor.copy_file(zmq_driver_path, zmq_driver_path)
        self._kill_existing_lte()
        return super().start_sut(*args, **kwargs)

    def _get_iperf_binary(self, context: grpc.ServicerContext) -> Tuple[str, ...]:
        return ("ip", "netns", "exec", f"ue{self._subscriber_client_dict[context.peer()].subscriber_id}", "iperf3")

    def _get_ping_binary(self, context: grpc.ServicerContext) -> Tuple[str, ...]:
        return ("ip", "netns", "exec", f"ue{self._subscriber_client_dict[context.peer()].subscriber_id}", "ping")
