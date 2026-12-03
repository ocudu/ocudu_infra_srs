# SPDX-FileCopyrightText: Copyright (C) 2021-2026 Software Radio Systems Limited
# SPDX-License-Identifier: BSD-3-Clause-Open-MPI

"""
OCUDU CU-CP Agent
"""

from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple

import grpc
from google.protobuf.empty_pb2 import Empty
from google.protobuf.wrappers_pb2 import UInt32Value
from retina.protocol.base_pb2 import CUCPDefinition, FiveGCDefinition, Metrics, PLMN
from retina.protocol.gnb_pb2 import CUCPStartInfo

from retina.agent.drivers.base import notify_grpc_exception
from retina.agent.drivers.gnb import CUCPDriver
from retina.agent.drivers.ocudu_du import (
    get_cell_array,
    OCUDU_ERROR_REGEX,
    OCUDU_WARNING_HEADER,
    OCUDU_WERROR_FOOTER,
)
from retina.agent.features.executor import LocalExecutor
from retina.agent.features.pcap.analyzer import report_analysis_error, run_analyzers
from retina.agent.features.pcap.e1ap import (
    Fiveqi1DrbAnalyzer,
    Fiveqi2DrbAnalyzer,
    Fiveqi5DrbAnalyzer,
    RohcProfile1Analyzer,
    RohcProfile2Analyzer,
)
from retina.agent.features.pcap.ngap import (
    DuplicateRanUeNgapIdAnalyzer,
    ECidMeasurementInitiationRequestAnalyzer,
    ECidMeasurementInitiationResponseAnalyzer,
    ECidMeasurementReportAnalyzer,
    ECidMeasurementResultWithAoaAnalyzer,
    ErrorIndicationAnalyzer,
    NgResetAnalyzer,
    NrDlTdoaMeasurementAnalyzer,
    RegistrationAcceptPerAmfAnalyzer,
    ServiceAcceptPerAmfAnalyzer,
    ServiceRejectAnalyzer,
    TrpInformationRequestAnalyzer,
    TrpInformationResponseAnalyzer,
    WriteReplaceWarningRequestAnalyzer,
    WriteReplaceWarningRequestUeConnectedAnalyzer,
    WriteReplaceWarningResponseAnalyzer,
)
from retina.agent.features.pcap.xnap import (
    HandoverRequestAcknowledgeAnalyzer,
    RetrieveUEContextRequestAnalyzer,
    RetrieveUEContextResponseAnalyzer,
    SNStatusTransferAnalyzer,
)
from retina.agent.features.sut_handler import BaseDriverSutHandler
from retina.agent.features.utils import get_module_variables
from retina.agent.parameters import gnb_defaults, template_defaults, testbed_defaults

_NGAP_PCAP_ANALYZER_ARRAY = (
    ECidMeasurementInitiationRequestAnalyzer,
    ECidMeasurementInitiationResponseAnalyzer,
    ECidMeasurementReportAnalyzer,
    ECidMeasurementResultWithAoaAnalyzer,
    TrpInformationRequestAnalyzer,
    TrpInformationResponseAnalyzer,
    NrDlTdoaMeasurementAnalyzer,
    WriteReplaceWarningRequestAnalyzer,
    WriteReplaceWarningRequestUeConnectedAnalyzer,
    WriteReplaceWarningResponseAnalyzer,
    RegistrationAcceptPerAmfAnalyzer,
    ServiceAcceptPerAmfAnalyzer,
    ServiceRejectAnalyzer,
    NgResetAnalyzer,
    ErrorIndicationAnalyzer,
    DuplicateRanUeNgapIdAnalyzer,
)
_XNAP_PCAP_ANALYZER_ARRAY = (
    HandoverRequestAcknowledgeAnalyzer,
    SNStatusTransferAnalyzer,
    RetrieveUEContextRequestAnalyzer,
    RetrieveUEContextResponseAnalyzer,
)

_E1AP_PCAP_ANALYZER_ARRAY = (
    RohcProfile1Analyzer,
    RohcProfile2Analyzer,
    Fiveqi1DrbAnalyzer,
    Fiveqi2DrbAnalyzer,
    Fiveqi5DrbAnalyzer,
)


class OcuduCuCp(CUCPDriver, BaseDriverSutHandler):
    """
    OCUDU CU-CP Agent
    """

    CUCP_BINARY_NAME: str = "ocucp"
    CUCP_STDOUT_NAME: str = "stdout_cu_cp"
    CUCP_LOG_FILENAME: str = "cu_cp.log"
    CUCP_VERSION_REGEX: str = r"(\d+\.\d+(?:\.\d+)? \(\w+\))"
    CUCP_CONF_FINAL_NAME: str = "ocudu_cu_cp.yml"
    CUCP_CONF_MAIN_NAME: str = "ocudu_gnb_base.yml"
    CUCP_CONF_AMF_NAME: str = "ocudu_gnb_amf.yml"
    CUCP_START_UP_TIMEOUT: int = 5

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._metrics = Metrics()
        self._metrics_parsing_done = True

    def reset_pcap_metrics(self) -> None:
        """Reset metrics state at the start of a new test run."""
        self._metrics = Metrics()
        self._metrics_parsing_done = False

    def _get_sut_version(self) -> str:
        output = tuple(
            self._executor.run_binary(
                self.CUCP_BINARY_NAME,
                "-v",
                keeplinebreaks=False,
                timeout=None,
                raise_if_exit_code=False,
            )
        )
        return self._parse_sut_version(output, self.CUCP_VERSION_REGEX)

    def get_parameters(
        self,
        *,
        fivegc_definition: Sequence[FiveGCDefinition],
        plmn: PLMN,
        neighbor_cucp_definition: Sequence[CUCPDefinition] = (),
    ) -> Dict[str, Any]:
        """
        Return parameters for config templates
        """
        return {
            "ngap_filename": self.get_filepath_in_report_folder(gnb_defaults.ngap_filename),
            "f1ap_filename": self.get_filepath_in_report_folder(gnb_defaults.f1ap_filename),
            "e1ap_filename": self.get_filepath_in_report_folder(gnb_defaults.e1ap_filename),
            "xnap_filename": self.get_filepath_in_report_folder(gnb_defaults.xnap_filename),
            "n3_filename": self.get_filepath_in_report_folder(gnb_defaults.n3_filename),
            "fivegc_definition": list(fivegc_definition),
            "cell_array": get_cell_array(num_cells=gnb_defaults.num_cells, cell_offset=gnb_defaults.cell_offset),
            "mcc": plmn.mcc,
            "mnc": plmn.mnc,
            "neighbor_cucp_definition": list(neighbor_cucp_definition),
        }

    def Start(self, request: CUCPStartInfo, context: grpc.ServicerContext) -> Empty:
        with notify_grpc_exception(context):
            self.Stop(UInt32Value(value=request.start_info.timeout), context)
            self.reset_pcap_metrics()

            cucp_logfile = self.get_filepath_in_report_folder(self.CUCP_STDOUT_NAME) + ".log"
            self._last_log_array = (
                cucp_logfile,
                self.get_filepath_in_report_folder(self.CUCP_LOG_FILENAME),
            )

            cucp_conf_file = self._render(
                filename=self.CUCP_CONF_FINAL_NAME,
                templates={
                    self.CUCP_CONF_MAIN_NAME: template_defaults.main,
                    "": template_defaults.cu,
                    self.CUCP_CONF_AMF_NAME: "",
                },
                values={
                    **get_module_variables(testbed_defaults),
                    **get_module_variables(gnb_defaults),
                    **self.get_parameters(
                        fivegc_definition=list(request.fivegc_definition),
                        plmn=request.plmn,
                        neighbor_cucp_definition=list(request.neighbor_cucp_definition),
                    ),
                    "log_filename": self.get_filepath_in_report_folder(self.CUCP_LOG_FILENAME),
                    "cucp_ip": testbed_defaults.ip,
                },
            )

            self.start_sut(
                *(item for pre_command in request.start_info.pre_commands for item in pre_command.split(" ")),
                self.CUCP_BINARY_NAME,
                "-c",
                cucp_conf_file,
                *(item for post_command in request.start_info.post_commands for item in post_command.split(" ")),
                logfile=cucp_logfile,
                dryrun=request.start_info.dryrun,
            )

            if not request.start_info.dryrun:
                self.read_from_log(
                    (r"==== CU-CP started ===",),
                    True,
                    timeout=(request.start_info.timeout if request.start_info.timeout else self.CUCP_START_UP_TIMEOUT),
                )

        return Empty()

    def get_metrics_parsing_arguments(self) -> Tuple[str, ...]:
        """
        Get Arguments for metrics parsing. Needs to be called before stop
        """
        if self._metrics_parsing_done:
            return tuple()
        return (
            self.get_filepath_in_report_folder(gnb_defaults.ngap_filename),
            self.get_filepath_in_report_folder(gnb_defaults.xnap_filename),
            self.get_filepath_in_report_folder(gnb_defaults.e1ap_filename),
        )

    def extract_metrics(self, *args):
        """
        Extract Metrics
        """
        if not self._metrics_parsing_done:
            ngap_pcap_filename, xnap_pcap_filename, e1ap_pcap_filename = args
            # Before parsing: a failed parsing isn't retried by a later Stop
            self._metrics_parsing_done = True
            if Path(ngap_pcap_filename).exists():
                self._metrics.MergeFrom(
                    run_analyzers(
                        ngap_pcap_filename,
                        tuple(analyzer_cls() for analyzer_cls in _NGAP_PCAP_ANALYZER_ARRAY),
                        # The NAS messages are ciphered with 5G-EA0. tshark decodes them only with this preference.
                        "-o nas-5gs.null_decipher:TRUE",
                    )
                )
            if Path(xnap_pcap_filename).exists():
                self._metrics.MergeFrom(
                    run_analyzers(
                        xnap_pcap_filename,
                        tuple(analyzer_cls() for analyzer_cls in _XNAP_PCAP_ANALYZER_ARRAY),
                    )
                )
            if Path(e1ap_pcap_filename).exists():
                self._metrics.MergeFrom(
                    run_analyzers(
                        e1ap_pcap_filename,
                        tuple(analyzer_cls() for analyzer_cls in _E1AP_PCAP_ANALYZER_ARRAY),
                    )
                )

    def Stop(self, request: UInt32Value, context: Optional[grpc.ServicerContext]):
        pcap_args = self.get_metrics_parsing_arguments()
        response = super().Stop(request, context)
        report_analysis_error(response, lambda: self.extract_metrics(*pcap_args))
        return response

    def GetMetrics(self, request: Empty, context: grpc.ServicerContext) -> Metrics:
        metrics = super().GetMetrics(request, context)
        metrics.MergeFrom(self._metrics)
        return metrics

    @property
    def _warning_regex(self) -> str:
        return OCUDU_WARNING_HEADER + OCUDU_CU_CP_WARNING_BODY + OCUDU_WERROR_FOOTER

    @property
    def _error_regex(self) -> str:
        return OCUDU_ERROR_REGEX


OCUDU_CU_CP_WARNING_BODY: str = (
    r"(?!.*Could not check scaling governor)"
    r"(?!.*Dropping UeContextReleaseCommand. UE does not exist)"
    r"(?!.*no metrics will be reported as no layer was enabled)"
)


class LocalOcuduCuCp(OcuduCuCp):
    """
    OCUDU CU-CP Agent for local
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs, executor=LocalExecutor())
