# SPDX-FileCopyrightText: Copyright (C) 2021-2026 Software Radio Systems Limited
# SPDX-License-Identifier: BSD-3-Clause-Open-MPI

"""
Multi Core Network Test
"""

from typing import Callable, Tuple

from google.protobuf.empty_pb2 import Empty
from retina.client.manager import RetinaTestManager
from retina.launcher.artifacts import RetinaTestData
from retina.launcher.criteria import CriteriaTable
from retina.launcher.utils import configure_artifacts
from retina.protocol import FiveGCClient, GNBClient, UEClient
from retina.protocol.base_pb2 import Subscriber

from .steps.configuration import set_config_files
from .steps.stub import (
    fivegc_start,
    gnb_start,
    stop,
    ue_start_and_attach,
)
from .steps.test_loader import load_tests, RetinaTestDefinition
from .steps.traffic import ping_start, ping_wait_until_finish


@load_tests
# pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
def test(
    retina_manager: RetinaTestManager,
    retina_data: RetinaTestData,
    criteria: CriteriaTable,
    test_definition: RetinaTestDefinition,
    ue_multiple: Callable[[int], Tuple[UEClient, ...]],
    gnb: GNBClient,
    fivegc_multiple: Callable[[int], Tuple[FiveGCClient, ...]],
):
    """
    Multi Core Network Test
    """

    core1, core2 = fivegc_multiple(2)
    ue1, ue2 = ue_multiple(2)

    # Apply configurations
    configure_artifacts(
        retina_data=retina_data,
        always_download_artifacts=True,
    )
    set_config_files(retina_manager=retina_manager, retina_data=retina_data, test_definition=test_definition)

    # Apply criteria
    for criteria_id, criteria_expected_value in test_definition.criteria.items():
        criteria.add_criteria(criteria_id, criteria_expected_value)

    try:
        # Start the cores and gnb
        core1_def = fivegc_start(core1)
        core2_def = fivegc_start(core2)

        gnb_def = gnb_start(
            gnb,
            ue_definition=ue1.GetDefinition(Empty()),
            fivegc_definition_array=(core1_def, core2_def),
        )

        # Register one UE per core
        for idx, (ue, core) in enumerate(((ue1, core1), (ue2, core2))):
            ue_subscriber: Subscriber = ue.GetDefinition(Empty()).subscriber
            if len(test_definition.core.items) > idx and "slices" in test_definition.core.items[idx].parameters:
                ue_subscriber.sd = str(test_definition.core.items[idx].parameters["slices"][0])
            core.AddUESubscriber(ue_subscriber)

        # Start both UEs and wait until each one is attached
        ue_attach_info_dict = ue_start_and_attach(
            ue_array=(ue1, ue2),
            du_definition=(gnb_def.du_definition,),
            fivegc_array=(core1, core2),
        )

        # Generate some traffic
        ping_tasks = []
        for ue, core in ((ue1, core1), (ue2, core2)):
            ping_tasks.extend(
                ping_start(
                    ue_attach_info_dict={ue: ue_attach_info_dict[ue]},
                    fivegc=core,
                    ping_count=10,
                )
            )
        ping_wait_until_finish(ping_tasks)
    finally:
        # Stop and validate criteria
        try:
            stop(
                ue_array=(ue1, ue2),
                gnb_array=(gnb,),
                fivegc_array=(core1, core2),
                retina_data=retina_data,
                warning_as_errors=False,
            )
        finally:
            criteria.validate()
