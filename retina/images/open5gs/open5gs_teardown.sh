#! /bin/bash

# SPDX-FileCopyrightText: Copyright (C) 2021-2026 Software Radio Systems Limited
# SPDX-License-Identifier: BSD-3-Clause-Open-MPI


NUM_LOOP_IFACE="${NUM_LOOP_IFACE:-22}"
NUM_SUBNETS="${NUM_SUBNETS:-255}"

TUN_IP_PREFIX="${TUN_IP_PREFIX:-10.45}"
TUN_MASK="${TUN_MASK:-24}"

# Clean up
##########

for ((SUBNET = 0; SUBNET < NUM_SUBNETS; SUBNET++)); do
    iptables -w 5 -t nat -D POSTROUTING -s "$TUN_IP_PREFIX.$SUBNET.0/$TUN_MASK" ! -o ogstun -j MASQUERADE >/dev/null 2>&1 || true
done
iptables -w 5 -D INPUT -i ogstun -j ACCEPT >/dev/null 2>&1 || true

UE_EGRESS_CHAIN=RETINA_UE_EGRESS
iptables -w 5 -D FORWARD -i ogstun ! -o ogstun -j "$UE_EGRESS_CHAIN" >/dev/null 2>&1 || true
iptables -w 5 -F "$UE_EGRESS_CHAIN" >/dev/null 2>&1 || true
iptables -w 5 -X "$UE_EGRESS_CHAIN" >/dev/null 2>&1 || true
ip link delete ogstun >/dev/null 2>&1 || true

for ((LOIP = 2; LOIP <= NUM_LOOP_IFACE; LOIP++)); do
    ip link delete lo$LOIP >/dev/null 2>&1 || true
done
