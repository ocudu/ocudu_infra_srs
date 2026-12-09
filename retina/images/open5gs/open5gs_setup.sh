#! /bin/bash

# SPDX-FileCopyrightText: Copyright (C) 2021-2026 Software Radio Systems Limited
# SPDX-License-Identifier: BSD-3-Clause-Open-MPI


NUM_LOOP_IFACE="${NUM_LOOP_IFACE:-22}"
NUM_SUBNETS="${NUM_SUBNETS:-255}"

TUN_IP_PREFIX="${TUN_IP_PREFIX:-10.45}"
TUN_MASK="${TUN_MASK:-24}"

# create dummy interfaces on localhost ip range for open5gs entities to bind to
###############################################################################
for ((LOIP=2; LOIP <= NUM_LOOP_IFACE; LOIP++)); do
    ip link add name lo$LOIP type dummy
    ip addr add 127.0.0.$LOIP/24 dev lo$LOIP
    ip link set lo$LOIP up >/dev/null 2>&1
done

# Setup TUN interface
#####################
# Set up TUN device inside the container
(mkdir -p /dev/net && mknod /dev/net/tun c 10 200 >/dev/null 2>&1) || true

# Create the ogstun iface and assign an IP to it
ip tuntap add name ogstun mode tun 2>/dev/null
# Support multiple subnets
for ((SUBNET = 0; SUBNET < NUM_SUBNETS; SUBNET++)); do
    ip addr del "$TUN_IP_PREFIX.$SUBNET.1/$TUN_MASK" dev ogstun 2>/dev/null || true
    ip addr add "$TUN_IP_PREFIX.$SUBNET.1/$TUN_MASK" dev ogstun 2>/dev/null || true

    # Redirect traffic to ogstun interface & route via subnet ip (to reach IPs from outside of the container)
    rule=(POSTROUTING -s "$TUN_IP_PREFIX.$SUBNET.0/$TUN_MASK" ! -o ogstun -j MASQUERADE)
    iptables -w 5 -t nat -C "${rule[@]}" 2>/dev/null || iptables -w 5 -t nat -A "${rule[@]}" 2>/dev/null || true
done
rule=(INPUT -i ogstun -j ACCEPT)
iptables -w 5 -C "${rule[@]}" 2>/dev/null || iptables -w 5 -A "${rule[@]}" 2>/dev/null || true
ip link set ogstun up >/dev/null 2>&1

# Block UE traffic to the Internet: only private (RFC1918) destinations are forwarded
#####################################################################################
UE_EGRESS_CHAIN=RETINA_UE_EGRESS
iptables -w 5 -N "$UE_EGRESS_CHAIN" 2>/dev/null || true
iptables -w 5 -F "$UE_EGRESS_CHAIN"
for net in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16; do
    iptables -w 5 -A "$UE_EGRESS_CHAIN" -d "$net" -j RETURN
done
iptables -w 5 -A "$UE_EGRESS_CHAIN" -j DROP
rule=(FORWARD -i ogstun ! -o ogstun -j "$UE_EGRESS_CHAIN")
iptables -w 5 -C "${rule[@]}" 2>/dev/null || iptables -w 5 -I "${rule[@]}"

# run mongodb
#############
mkdir -p /var/log/retina/
mkdir -p /data/db && /usr/bin/mongod >/var/log/retina/mongo.log 2>&1 &

# wait for mongodb to be available, otherwise open5gs will not start correctly
while ! (nc -zv 127.0.0.1 27017 >/dev/null 2>&1); do
    sleep 1
done
