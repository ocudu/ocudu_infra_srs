# SPDX-FileCopyrightText: Copyright (C) 2021-2026 Software Radio Systems Limited
# SPDX-License-Identifier: BSD-3-Clause-Open-MPI

"""
Unit tests for the labels of the Retina pods.
"""

import unittest
from typing import List, Optional

from retina.orchestrator.configs import PodConfig
from retina.orchestrator.const import (
    LABEL,
    RETINA_DEPLOY_LABEL_KEY,
    RETINA_REQUEST_LABEL_KEY,
    RETINA_RESOURCE_LABEL_PREFIX,
    RETINA_TYPE_LABEL_KEY,
)
from retina.orchestrator.requirement import RequirementManager
from retina.orchestrator.reservation.resources import (
    RequestReservation,
    ResourceAndroid,
    ResourceLicense,
    ResourceList,
    ResourceSDR,
    ResourceZmq,
)
from retina.orchestrator.retina_kubernetes import _pod_labels
from retina.orchestrator.utils import get_request_label_value


def _pod_config(node_type: str, request_name: str = "", resource_types: Optional[List[str]] = None) -> PodConfig:
    return PodConfig(
        name="open5gs-1234",
        orch_id="1234",
        user_name="user",
        timeout=60,
        dns_policy="ClusterFirst",
        image="image",
        node_type=node_type,
        request_name=request_name,
        resource_types=resource_types or [],
        resource_data_configmap_list=[],
        retina_ports=[],
        extra_ports=[],
        privileged=True,
        taint_list=[],
        label_list=[],
        request_list=[],
        node_name=None,
        enable_usb_connection=False,
        enable_pci_connection=False,
        enable_network_connection=False,
        environment=[],
        command=None,
        args=None,
        not_finite_execution=None,
        grace_period=0,
        sidecars=[],
    )


class TestPodLabels(unittest.TestCase):
    """Test cases for _pod_labels."""

    def test_node_type_label(self):
        """The node type of the request is a label, next to the existing ones."""
        self.assertEqual(
            _pod_labels(_pod_config("5gc")),
            {"app": LABEL, RETINA_DEPLOY_LABEL_KEY: "open5gs-1234", RETINA_TYPE_LABEL_KEY: "5gc"},
        )

    def test_no_node_type(self):
        """Without node type, the label is not added (an empty value would select nothing useful)."""
        self.assertEqual(
            _pod_labels(_pod_config("")),
            {"app": LABEL, RETINA_DEPLOY_LABEL_KEY: "open5gs-1234"},
        )

    def test_request_and_resource_labels(self):
        """The request name and every used resource type are labels."""
        self.assertEqual(
            _pod_labels(_pod_config("5gc", "zmq_mme", ["license", "remote"])),
            {
                "app": LABEL,
                RETINA_DEPLOY_LABEL_KEY: "open5gs-1234",
                RETINA_TYPE_LABEL_KEY: "5gc",
                RETINA_REQUEST_LABEL_KEY: "zmq_mme",
                f"{RETINA_RESOURCE_LABEL_PREFIX}license": "true",
                f"{RETINA_RESOURCE_LABEL_PREFIX}remote": "true",
            },
        )


class TestGetRequestLabelValue(unittest.TestCase):
    """Test cases for get_request_label_value."""

    def test_file_name_without_extension(self):
        """The label is the request file name, without folder or extension."""
        self.assertEqual(get_request_label_value("/workdir/e2e/retina_requests/android_b200.yml"), "android_b200")

    def test_invalid_characters(self):
        """Characters not allowed in a label value are replaced, and the ends are alphanumeric."""
        self.assertEqual(get_request_label_value("/tmp/_my request+v2_.yaml"), "my-request-v2")

    def test_max_size(self):
        """Label values are at most 63 characters."""
        self.assertEqual(len(get_request_label_value("/tmp/" + "a" * 100 + ".yml")), 63)

    def test_nothing_valid(self):
        """Without any valid character, the value is empty (and no label is added)."""
        self.assertEqual(get_request_label_value("/tmp/__.yml"), "")


class TestGetUsedResourceTypes(unittest.TestCase):
    """Test cases for RequestReservation.get_used_resource_types."""

    def test_used_resource_types(self):
        """Schema types of the reserved resources, sorted and without duplicates; dummy and ZMQ resources are left out."""
        request = RequestReservation(
            name="amarisoft-mme",
            type_r="5gc",
            image="image",
            nof_ports=1,
            labels=[],
            resources=ResourceList([]),
            requirement_manager=RequirementManager({}, []),
            binary_list=[],
            environment=[],
        )
        request.set_reserved_resources(
            ResourceList(
                [
                    ResourceSDR(model="b200"),
                    ResourceLicense(model="mme", ip_address="10.0.0.1", args=""),
                    ResourceSDR(model="b200"),
                    # ZMQ: only places the pods of the request on the same node
                    ResourceZmq(model=".*"),
                    # Dummy: only places the pod next to the resource
                    ResourceAndroid(model=".*", capacity=0),
                    ResourceAndroid(model=".*", capacity=-1),
                ]
            )
        )
        self.assertEqual(request.get_used_resource_types(), ["license", "sdr"])


if __name__ == "__main__":
    unittest.main()
