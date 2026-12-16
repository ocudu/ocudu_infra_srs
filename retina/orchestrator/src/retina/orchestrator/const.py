# SPDX-FileCopyrightText: Copyright (C) 2021-2026 Software Radio Systems Limited
# SPDX-License-Identifier: BSD-3-Clause-Open-MPI

"""
Constants definition
"""

# Prefix in the name of the cluster elements
ELEMENT_PREFIX = "retina"
# Prefix in the resource space of the cluster elements
RESOURCE_SPACE_PREFIX = "retina-rs"
# Prefix in the resource cluster of the cluster elements
CLUSTER_RESOURCE_SPACE_PREFIX = "retina-rcluster"
# Prefix in the name of the service opening the ports
RESOURCE_DATA_PREFIX = "rdata"
RESOURCE_DATA_FILE = "resource.yml"

# Name of the service opening the ports
PORT_SERVICE_NAME = "retina-service"

# Name of the main container in a pod, as opposed to any sidecar containers
MAIN_CONTAINER_NAME = "retina-app"

NUMBER_PORT_INIT = 32000
NUMBER_OF_PORTS = 700

SERVICE_LOADBALANCER = "LoadBalancer"
SERVICE_NODEPORT = "NodePort"
LABEL = "retina-label"

# Pods in privileged mode
PRIVILEGED_MODE = True

CLUSTER_CONFIGURATION_CONFIGMAP_NAME = "retina-info"
DEFAULT_USERNAME = "codeboot"

KUBERNETES_REQUEST_TIMEOUT = 30

TERMINATION_GRACE_PERIOD_SECONDS = 10

DEFAULT_RESERVATION_TIMEOUT = 900

ZMQ_TAINT_LABEL = "retina_zmq"

RETINA_DEPLOY_LABEL_KEY = "retina-deploy"
# Node type of the request (5gc, gnb, ue...): lets cluster operators select pods by role, e.g. in network policies
RETINA_TYPE_LABEL_KEY = "retina-type"
# Request file the pod comes from (android_b200, zmq_mme...): lets cluster operators select pods by deployment
RETINA_REQUEST_LABEL_KEY = "retina-request"
# One label per type of resource the pod uses (license, remote, android...), set to "true": lets cluster operators
# allow only what each resource needs. Dummy and ZMQ resources (only used to place the pod) are left out
RETINA_RESOURCE_LABEL_PREFIX = "retina-resource-"

MAX_NUMBER_OF_EXTRA_PORTS = 8

RESERVATION_NUM_RETRIES = 10

RESERVATION_NUM_SECONDS_BETWEEN_RETRIES = 10
