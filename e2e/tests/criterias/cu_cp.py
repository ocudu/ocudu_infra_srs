# SPDX-FileCopyrightText: Copyright (C) 2021-2026 Software Radio Systems Limited
# SPDX-License-Identifier: BSD-3-Clause-Open-MPI

"""
CU-CP pass/fail criteria definitions
"""

import operator
from typing import Dict, List, Sequence

from google.protobuf.empty_pb2 import Empty
from google.protobuf.wrappers_pb2 import UInt32Value
from retina.launcher.criteria import CuCpCriteria

# pylint: disable=invalid-name,missing-function-docstring,too-few-public-methods


class errors_le(CuCpCriteria):
    """Errors"""

    operator_method = operator.le

    def callback(self) -> int:
        return sum(s.Stop.with_call(UInt32Value(value=15), timeout=15)[0].error_count for s in self._stub_array)


class warnings_le(CuCpCriteria):
    """Warnings"""

    operator_method = operator.le

    def callback(self) -> int:
        return sum(s.Stop.with_call(UInt32Value(value=15), timeout=15)[0].warning_count for s in self._stub_array)


class nof_e_cid_measurement_initiation_request_eq(CuCpCriteria):
    """E-CID Measurement Initiation Request"""

    operator_method = operator.eq

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_e_cid_measurement_initiation_request for s in self._stub_array)


class nof_e_cid_measurement_initiation_response_eq(CuCpCriteria):
    """E-CID Measurement Initiation Response"""

    operator_method = operator.eq

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_e_cid_measurement_initiation_response for s in self._stub_array)


class nof_e_cid_measurement_report_geq(CuCpCriteria):
    """E-CID Measurement Report"""

    operator_method = operator.ge

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_e_cid_measurement_report for s in self._stub_array)


class nof_e_cid_measurement_result_with_aoa_geq(CuCpCriteria):
    """E-CID Measurement Result with AoA"""

    operator_method = operator.ge

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_e_cid_measurement_result_with_aoa for s in self._stub_array)


class trp_information_request_eq(CuCpCriteria):
    """TRP Information Request"""

    operator_method = operator.eq

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_trp_information_request for s in self._stub_array)


class trp_information_response_eq(CuCpCriteria):
    """TRP Information Response"""

    operator_method = operator.eq

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_trp_information_response for s in self._stub_array)


class trp_information_response_ge(CuCpCriteria):
    """TRP Information Response"""

    operator_method = operator.ge

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_trp_information_response for s in self._stub_array)


class nof_nr_dl_tdoa_measurements_ge(CuCpCriteria):
    """LPP NR DL-TDOA Measurements"""

    operator_method = operator.ge

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_nr_dl_tdoa_measurements for s in self._stub_array)


class nof_xn_handover_request_acknowledge_geq(CuCpCriteria):
    """XN Handover Request Acknowledge"""

    operator_method = operator.ge

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_xn_handover_request_acknowledge for s in self._stub_array)


class nof_sn_status_transfer_geq(CuCpCriteria):
    """SN Status Transfer"""

    operator_method = operator.ge

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_sn_status_transfer for s in self._stub_array)


class nof_xn_retrieve_ue_context_request_ge(CuCpCriteria):
    """XN Retrieve UE Context Request"""

    operator_method = operator.ge

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_xn_retrieve_ue_context_request for s in self._stub_array)


class nof_xn_retrieve_ue_context_response_ge(CuCpCriteria):
    """XN Retrieve UE Context Response"""

    operator_method = operator.ge

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_xn_retrieve_ue_context_response for s in self._stub_array)


class nof_rohc_profile_1_configured_eq(CuCpCriteria):
    """RoHC Profile 1 DRBs"""

    operator_method = operator.eq

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_rohc_profile_1_configured for s in self._stub_array)


class nof_rohc_profile_1_configured_ge(CuCpCriteria):
    """RoHC Profile 1 DRBs"""

    operator_method = operator.ge

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_rohc_profile_1_configured for s in self._stub_array)


class nof_rohc_profile_2_configured_ge(CuCpCriteria):
    """RoHC Profile 2 DRBs"""

    operator_method = operator.ge

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_rohc_profile_2_configured for s in self._stub_array)


class nof_5qi_1_drb_configured_eq(CuCpCriteria):
    """5QI-1 DRBs"""

    operator_method = operator.eq

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_5qi_1_drb_configured for s in self._stub_array)


class nof_5qi_1_drb_configured_ge(CuCpCriteria):
    """5QI-1 DRBs"""

    operator_method = operator.ge

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_5qi_1_drb_configured for s in self._stub_array)


class nof_5qi_2_drb_configured_ge(CuCpCriteria):
    """5QI-2 DRBs"""

    operator_method = operator.ge

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_5qi_2_drb_configured for s in self._stub_array)


class nof_5qi_5_drb_configured_ge(CuCpCriteria):
    """5QI-5 DRBs"""

    operator_method = operator.ge

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_5qi_5_drb_configured for s in self._stub_array)


class nof_write_replace_warning_request_ge(CuCpCriteria):
    """NGAP Write-Replace Warning Request"""

    operator_method = operator.ge

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_write_replace_warning_request for s in self._stub_array)


class nof_write_replace_warning_response_ge(CuCpCriteria):
    """NGAP Write-Replace Warning Response"""

    operator_method = operator.ge

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_write_replace_warning_response for s in self._stub_array)


def _all_ge(result: List[int], expected: List[int]) -> bool:
    ">="
    return all(a >= b for a, b in zip(result, expected))


def _count_per_amf_pointer(stub_array: Sequence, field: str) -> Dict[int, int]:
    """
    Adds the counters per AMF Pointer of all the CU-CPs.
    """
    counts: Dict[int, int] = {}
    for s in stub_array:
        for amf_pointer, count in getattr(s.GetMetrics(Empty()).cu_cp, field).items():
            counts[amf_pointer] = counts.get(amf_pointer, 0) + count
    return counts


class nof_registration_accept_eq(CuCpCriteria):
    """Registration Accept"""

    operator_method = operator.eq

    def callback(self) -> int:
        return sum(_count_per_amf_pointer(self._stub_array, "nof_registration_accept_per_amf_pointer").values())


class nof_registration_accept_per_amf_ge(CuCpCriteria):
    """Registration Accept per AMF"""

    operator_method = _all_ge

    @property
    def expected(self):
        return [item["value"] for item in self._input]

    def callback(self) -> List[int]:
        counts = _count_per_amf_pointer(self._stub_array, "nof_registration_accept_per_amf_pointer")
        return [counts.get(item["amf_pointer"], 0) for item in self._input]


class nof_service_accept_eq(CuCpCriteria):
    """Service Accept"""

    operator_method = operator.eq

    def callback(self) -> int:
        return sum(_count_per_amf_pointer(self._stub_array, "nof_service_accept_per_amf_pointer").values())


class nof_service_accept_per_amf_ge(CuCpCriteria):
    """Service Accept per AMF"""

    operator_method = _all_ge

    @property
    def expected(self):
        return [item["value"] for item in self._input]

    def callback(self) -> List[int]:
        counts = _count_per_amf_pointer(self._stub_array, "nof_service_accept_per_amf_pointer")
        return [counts.get(item["amf_pointer"], 0) for item in self._input]


class nof_service_reject_eq(CuCpCriteria):
    """Service Reject"""

    operator_method = operator.eq

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_service_reject for s in self._stub_array)


class nof_ng_reset_eq(CuCpCriteria):
    """NG Reset"""

    operator_method = operator.eq

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_ng_reset for s in self._stub_array)


class nof_ngap_error_indication_eq(CuCpCriteria):
    """NGAP Error Indication"""

    operator_method = operator.eq

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_ngap_error_indication for s in self._stub_array)


class nof_duplicate_ran_ue_ngap_id_eq(CuCpCriteria):
    """Duplicate RAN UE NGAP ID"""

    operator_method = operator.eq

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_duplicate_ran_ue_ngap_id for s in self._stub_array)


class nof_mt_access_rrc_connection_establishments_ge(CuCpCriteria):
    """MT-Access RRC Setups"""

    operator_method = operator.ge

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_mt_access_rrc_connection_establishments for s in self._stub_array)


class nof_write_replace_warning_request_ue_connected_ge(CuCpCriteria):
    """NGAP Write-Replace Warning Request with a connected UE"""

    operator_method = operator.ge

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_write_replace_warning_request_ue_connected for s in self._stub_array)


class nof_write_replace_warning_request_ue_connected_eq(CuCpCriteria):
    """NGAP Write-Replace Warning Request with a connected UE"""

    operator_method = operator.eq

    def callback(self) -> int:
        return sum(s.GetMetrics(Empty()).cu_cp.nof_write_replace_warning_request_ue_connected for s in self._stub_array)
