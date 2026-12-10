# SPDX-FileCopyrightText: Copyright (C) 2021-2026 Software Radio Systems Limited
# SPDX-License-Identifier: BSD-3-Clause-Open-MPI

"""
Fixtures to use from tests
"""

import logging
import re
from contextlib import suppress
from pathlib import Path
from typing import Callable, Dict, Generator, Optional, Tuple

import grpc
import pytest
from google.protobuf.wrappers_pb2 import UInt32Value
from requests import HTTPError

from retina.client.exception import ErrorReportedByAgent
from retina.client.manager import RetinaTestManager
from retina.launcher.artifacts import RetinaTestData, TEST_SUCCESS_FIELD
from retina.launcher.criteria import (
    AllCriteria,
    CriteriaTable,
    CuCpCriteria,
    CuCriteria,
    CuUpCriteria,
    DuCriteria,
    FiveGcCriteria,
    GnbCriteria,
    RicCriteria,
    UeCriteria,
    ViaviCriteria,
)
from retina.launcher.reporter import create_report
from retina.protocol import (
    CUClient,
    CUCPClient,
    CUUPClient,
    DUClient,
    FiveGCClient,
    GNBClient,
    NearRtRicClient,
    RanClient,
    UEClient,
    UESimulatorClient,
)
from retina.protocol.base_pb2 import StopResponse
from retina.protocol.exit_codes import exit_code_to_message
from retina.protocol.resource import API, Core, Remote
from retina.viavi.client import CampaignStatusEnum, Viavi


@pytest.fixture
def no_logs_in_error(
    caplog: pytest.LogCaptureFixture,
    request: pytest.FixtureRequest,
) -> Generator[None, None, None]:
    """
    Raise an AssertionError if there are errors in the log
    """
    yield
    test_success: bool = getattr(request.node, TEST_SUCCESS_FIELD, True)
    if test_success:
        # If the test has failed, no need to fail again due to error in the logs
        errors = [record.message for record in caplog.records if record.levelno >= logging.ERROR]
        if errors:
            pytest.fail("Setup / Teardown failed due to following unhandled errors: \n - " + "\n - ".join(errors))


@pytest.fixture
def retina_manager(
    test_log_folder: str,
    orchestration: Dict,
    register_parameter: Tuple[Tuple[str, Optional[str], str, str], ...],
    register_template: Tuple[Tuple[str, Optional[str], str, str], ...],
    no_logs_in_error: None,
) -> Generator[RetinaTestManager, None, None]:
    """
    Start retina test manager, set folder and parse tested and parameters
    """

    try:
        retina_manager_obj = RetinaTestManager()
        retina_manager_obj.set_report_folder(test_log_folder)
        retina_manager_obj.parse_testbed(orchestration)
        for kind, name, key, value in register_parameter:
            retina_manager_obj.register_parameter(kind, name, key, value)
        for kind, name, key, value in register_template:
            retina_manager_obj.register_template(kind, name, key, value)
        yield retina_manager_obj
    finally:
        try:
            # Close clients
            retina_manager_obj.close_all()
        except Exception as err:  # pylint: disable=broad-exception-caught
            logging.exception(err)


@pytest.fixture
def retina_data(
    request: pytest.FixtureRequest,
    retina_manager: RetinaTestManager,
    force_download: bool,
    test_log_folder: str,
) -> Generator[RetinaTestData, None, None]:
    """
    Share retina data with test call and download artifacts at teardown
    """
    try:
        retina_test_data = RetinaTestData(force_download, {})

        # Yield to run the test
        yield retina_test_data

    finally:
        # Download artifacts
        test_success: bool = getattr(request.node, TEST_SUCCESS_FIELD, True)
        if not test_success or retina_test_data.download_artifacts:
            try:
                retina_manager.download_all_artifacts()
            except grpc.RpcError as err:
                logging.error(ErrorReportedByAgent(err))
            except Exception as err:  # pylint: disable=broad-exception-caught
                logging.exception(err)
        # Create report
        create_report(
            test_log_folder,
            str(Path(request.config.getoption("htmlpath")).resolve()),
            retina_test_data.test_config,
            request.node.name,
            retina_manager.get_testbed_info(),
        )


def _one_stub_per_agent(manager: RetinaTestManager, stub_array: Tuple[UEClient, ...]) -> Tuple[UEClient, ...]:
    """
    Keep the first stub of each UE agent. After Stop, stubs of the same agent (nof_ports > 1) report the same UEs.
    The ports of an agent are named <name>-<N>; the address alone is shared by all agents outside the cluster.
    """
    node_array = tuple(manager.get_testbed_info().get("ue", {}).items())[: len(stub_array)]
    seen_agent = set()
    unique_stub_array = []
    for stub, (name, node) in zip(stub_array, node_array):
        agent = (node.address, re.sub(r"-\d+$", "", name))
        if agent not in seen_agent:
            seen_agent.add(agent)
            unique_stub_array.append(stub)
    return tuple(unique_stub_array)


@pytest.fixture
def ue_multiple(
    retina_manager: RetinaTestManager, retina_data: RetinaTestData, criteria: CriteriaTable
) -> Generator[Callable[[int], Tuple[UEClient, ...]], None, None]:
    """
    Return a factory that creates N UEs
    """
    created = []

    def _factory(count: int) -> Tuple[UEClient, ...]:
        stub_array = tuple(retina_manager.get_ue(index) for index in range(count))
        criteria_stub_array = _one_stub_per_agent(retina_manager, stub_array)
        for cls in UeCriteria.subclasses:
            cls(criteria, criteria_stub_array)
        created.append(stub_array)
        return stub_array

    yield _factory

    for stub_array in created:
        for index, stub in enumerate(stub_array):
            _stop_stub(stub, f"UE_{index + 1}", retina_data)


@pytest.fixture
def ue(ue_multiple: Callable[[int], Tuple[UEClient, ...]]) -> UEClient:
    """Return an UE"""
    return ue_multiple(1)[0]


@pytest.fixture
def ue_simulator(
    retina_manager: RetinaTestManager, retina_data: RetinaTestData, criteria: CriteriaTable
) -> Generator[UESimulatorClient, None, None]:
    """
    Return the UE simulator. A single simulator drives all the simulated UEs of the test,
    and it is evaluated with the UE criteria.
    """
    stub = retina_manager.get_ue_simulator(0)
    for cls in UeCriteria.subclasses:
        cls(criteria, (stub,))

    yield stub

    _stop_stub(stub, "UE_SIMULATOR", retina_data)


@pytest.fixture
def cu_cp_multiple(
    retina_manager: RetinaTestManager, retina_data: RetinaTestData, criteria: CriteriaTable
) -> Generator[Callable[[int], Tuple[CUCPClient, ...]], None, None]:
    """
    Return a factory that creates N CU-CPs
    """
    created = []

    def _factory(count: int) -> Tuple[CUCPClient, ...]:
        stub_array = tuple(retina_manager.get_cu_cp(index) for index in range(count))
        for cls in CuCpCriteria.subclasses:
            cls(criteria, stub_array)
        created.append(stub_array)
        return stub_array

    yield _factory

    for stub_array in created:
        for index, stub in enumerate(stub_array):
            _stop_stub(stub, f"CU-CP_{index + 1}", retina_data)


@pytest.fixture
def cu_cp(cu_cp_multiple: Callable[[int], Tuple[CUCPClient, ...]]) -> CUCPClient:
    """Return a CU-CP"""
    return cu_cp_multiple(1)[0]


@pytest.fixture
def cu_up_multiple(
    retina_manager: RetinaTestManager, retina_data: RetinaTestData, criteria: CriteriaTable
) -> Generator[Callable[[int], Tuple[CUUPClient, ...]], None, None]:
    """
    Return a factory that creates N CU-UPs
    """
    created = []

    def _factory(count: int) -> Tuple[CUUPClient, ...]:
        stub_array = tuple(retina_manager.get_cu_up(index) for index in range(count))
        for cls in CuUpCriteria.subclasses:
            cls(criteria, stub_array)
        created.append(stub_array)
        return stub_array

    yield _factory

    for stub_array in created:
        for index, stub in enumerate(stub_array):
            _stop_stub(stub, f"CU-UP_{index + 1}", retina_data)


@pytest.fixture
def cu_up(cu_up_multiple: Callable[[int], Tuple[CUUPClient, ...]]) -> CUUPClient:
    """Return a CU-UP"""
    return cu_up_multiple(1)[0]


@pytest.fixture
def cu_multiple(
    retina_manager: RetinaTestManager, retina_data: RetinaTestData, criteria: CriteriaTable
) -> Generator[Callable[[int], Tuple[CUClient, ...]], None, None]:
    """
    Return a factory that creates N CUs
    """
    created = []

    def _factory(count: int) -> Tuple[CUClient, ...]:
        stub_array = tuple(retina_manager.get_cu(index) for index in range(count))
        for cls in (*CuCpCriteria.subclasses, *CuUpCriteria.subclasses):
            cls(criteria, stub_array)
        created.append(stub_array)
        return stub_array

    yield _factory

    for stub_array in created:
        for index, stub in enumerate(stub_array):
            _stop_stub(stub, f"CU_{index + 1}", retina_data)


@pytest.fixture
def cu(cu_multiple: Callable[[int], Tuple[CUClient, ...]]) -> CUClient:
    """Return a CU"""
    return cu_multiple(1)[0]


@pytest.fixture
def du_multiple(
    retina_manager: RetinaTestManager, retina_data: RetinaTestData, criteria: CriteriaTable
) -> Generator[Callable[[int], Tuple[DUClient, ...]], None, None]:
    """
    Return a factory that creates N DUs
    """
    created = []

    def _factory(count: int) -> Tuple[DUClient, ...]:
        stub_array = tuple(retina_manager.get_du(index) for index in range(count))
        for cls in DuCriteria.subclasses:
            cls(criteria, stub_array)
        created.append(stub_array)
        return stub_array

    yield _factory

    for stub_array in created:
        for index, stub in enumerate(stub_array):
            _stop_stub(stub, f"DU_{index + 1}", retina_data)


@pytest.fixture
# pylint: disable=invalid-name
def du(du_multiple: Callable[[int], Tuple[DUClient, ...]]) -> DUClient:
    """Return a DU"""
    return du_multiple(1)[0]


@pytest.fixture
def gnb_multiple(
    retina_manager: RetinaTestManager, retina_data: RetinaTestData, criteria: CriteriaTable
) -> Generator[Callable[[int], Tuple[GNBClient, ...]], None, None]:
    """
    Return a factory that creates N GNBs
    """
    created = []

    def _factory(count: int) -> Tuple[GNBClient, ...]:
        stub_array = tuple(retina_manager.get_gnb(index) for index in range(count))
        for cls in (*CuCpCriteria.subclasses, *CuUpCriteria.subclasses, *DuCriteria.subclasses):
            cls(criteria, stub_array)
        created.append(stub_array)
        return stub_array

    yield _factory

    for stub_array in created:
        for index, stub in enumerate(stub_array):
            _stop_stub(stub, f"GNB_{index + 1}", retina_data)


@pytest.fixture
def gnb(gnb_multiple: Callable[[int], Tuple[GNBClient, ...]]) -> GNBClient:
    """Return a GNB"""
    return gnb_multiple(1)[0]


@pytest.fixture
def fivegc_multiple(
    retina_manager: RetinaTestManager, retina_data: RetinaTestData, criteria: CriteriaTable
) -> Generator[Callable[[int], Tuple[FiveGCClient, ...]], None, None]:
    """
    Return a factory that creates N 5GC instances
    """
    created = []

    def _factory(count: int) -> Tuple[FiveGCClient, ...]:
        stub_array = tuple(retina_manager.get_5gc(index) for index in range(count))
        for cls in FiveGcCriteria.subclasses:
            cls(criteria, stub_array)
        created.append(stub_array)
        return stub_array

    yield _factory

    for stub_array in created:
        for index, stub in enumerate(stub_array):
            _stop_stub(stub, f"5GC_{index + 1}", retina_data)


@pytest.fixture
def fivegc(fivegc_multiple: Callable[[int], Tuple[FiveGCClient, ...]]) -> FiveGCClient:
    """Return a 5GC"""
    return fivegc_multiple(1)[0]


@pytest.fixture
def ric_multiple(
    retina_manager: RetinaTestManager, retina_data: RetinaTestData, criteria: CriteriaTable
) -> Generator[Callable[[int], Tuple[NearRtRicClient, ...]], None, None]:
    """
    Return a factory that creates N RICs
    """
    created = []

    def _factory(count: int) -> Tuple[NearRtRicClient, ...]:
        stub_array = tuple(retina_manager.get_ric(index) for index in range(count))
        created.append(stub_array)
        for cls in RicCriteria.subclasses:
            cls(criteria, stub_array)
        return stub_array

    yield _factory

    for stub_array in created:
        for index, stub in enumerate(stub_array):
            _stop_stub(stub, f"RIC_{index + 1}", retina_data)


@pytest.fixture
def ric(ric_multiple: Callable[[int], Tuple[NearRtRicClient, ...]]) -> NearRtRicClient:
    """Return a RIC"""
    return ric_multiple(1)[0]


# pylint: disable=redefined-outer-name
def _stop_stub(
    stub: RanClient,
    name: str,
    retina_data: RetinaTestData,
    rpc_timeout: int = 300,
) -> None:
    """
    Stop a stub in the defined timeout (0=auto).
    It uses retina_data to save artifacts in case of failure
    """

    try:
        # Stop
        stop_info: StopResponse = stub.Stop.with_call(UInt32Value(value=15), timeout=rpc_timeout)[0]
        if stop_info.exit_code:
            retina_data.download_artifacts = True
            logging.error(
                "%s crashed with exit code %d (%s)",
                name,
                stop_info.exit_code,
                exit_code_to_message(stop_info.exit_code),
            )
        else:
            logging.debug("%s has successfully stopped", name)
    except grpc.RpcError as err:
        logging.error("%s stop %s.", name, ErrorReportedByAgent(err))


@pytest.fixture
def viavi(
    retina_manager: RetinaTestManager, retina_data: RetinaTestData, criteria: CriteriaTable
) -> Generator[Viavi, None, None]:  # pylint: disable=too-many-nested-blocks
    """
    Return a Viavi Controller
    """

    viavi_client = None
    for nodes_by_type_dict in retina_manager.get_testbed_info().values():
        for node_info in nodes_by_type_dict.values():
            remote: Remote
            api: API
            core: Core
            for resource in node_info.resources:
                if isinstance(resource, Remote):
                    remote = resource
                elif isinstance(resource, API):
                    api = resource
                elif isinstance(resource, Core):
                    core = resource
            if remote is not None or api is not None or core is not None:
                viavi_client = Viavi(
                    address=remote.address,
                    port=api.port,
                    username=remote.user,
                    password=remote.password,
                    tma_path=remote.path,
                    tma_profile="Default User",
                    amf_address=core.address,
                    amf_port=core.port,
                )
                break
        if viavi_client is not None:
            break
    else:
        # When no break -> no viavi def found
        raise KeyError("Viavi resource not found")

    try:
        with suppress(HTTPError):
            viavi_client.delete_tma()
        viavi_client.create_tma()

        for cls in ViaviCriteria.subclasses:
            cls(criteria, viavi_client)

        yield viavi_client
    finally:
        # Stop running campaign
        with suppress(HTTPError):
            viavi_client.stop_running_campaign()
            # If last campaign failed, force artifacts download
            if viavi_client.get_running_campaign_info().status is CampaignStatusEnum.FAIL:
                retina_data.download_artifacts = True
                logging.error("Viavi last campaign failed")
        with suppress(HTTPError):
            viavi_client.delete_tma()


@pytest.fixture
def criteria(capsys: pytest.CaptureFixture[str]) -> Generator[CriteriaTable, None, None]:
    """
    Return a Criteria instance for managing test pass/fail criteria.
    """
    table = CriteriaTable(capsys=capsys)
    for cls in AllCriteria.subclasses:
        cls(table)
    for cls in CuCriteria.subclasses:
        cls(table)
    for cls in GnbCriteria.subclasses:
        cls(table)
    yield table
