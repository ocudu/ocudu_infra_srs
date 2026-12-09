#!/bin/bash

# SPDX-FileCopyrightText: Copyright (C) 2019-2025 Amarisoft
# SPDX-FileCopyrightText: Copyright (C) 2021-2026 Software Radio Systems Limited
# SPDX-License-Identifier: BSD-3-Clause-Open-MPI

MME_TIME_MULTIPLIER="${MME_TIME_MULTIPLIER:-1}"

ifname="$1"     # Interface name
index="$2"      # Network index (PDN index)
apn="$3"        # Access point name
type="$4"       # ipv4 or ipv6

# Filter chain applied to traffic forwarded from the UE tun interfaces
UE_EGRESS_CHAIN=RETINA_UE_EGRESS

if [ "$type" = "ipv4" ] ; then

    ifaddr="$5" # Interface address
    addr1="$6"  # First IP address
    addr2="$7"  # Last IP address
    mask="$8"   # Mask

    # Extract IP prefix (first two octets)
    tun_ip_prefix=$(echo "$addr1" | awk -F. '{print $1"."$2}')

    # Extract subnet numbers by splitting the IP by dot symbol.
    first_subnet=$(echo "$addr1" | awk -F. '{print $3}')
    last_subnet=$(echo "$addr2" | awk -F. '{print $3}')

    # Compute number of subnets
    NUM_SUBNETS=$((last_subnet - first_subnet + 1))

    echo "*** Configuring IPv4 pdn '$apn' on ${ifname} for ip range $tun_ip_prefix.$first_subnet.1:$tun_ip_prefix.$last_subnet.1"

    for ((subnet = first_subnet; subnet <= last_subnet; subnet++)); do
        ip addr del "$tun_ip_prefix.$subnet.1/24" dev $ifname 2>/dev/null || true
        ip addr add "$tun_ip_prefix.$subnet.1/24" dev $ifname 2>/dev/null || true

        rule=(POSTROUTING -s "$tun_ip_prefix.$subnet.0/24" ! -o "$ifname" -j MASQUERADE)
        iptables -w 5 -t nat -C "${rule[@]}" 2>/dev/null || iptables -w 5 -t nat -A "${rule[@]}" 2>/dev/null || true
    done

    # Bring up the interface
    ip link set ${ifname} up >/dev/null 2>&1

    # Accept all traffic coming in via TUN interface
    ipt=$(iptables -w 5 -S | grep "\-A INPUT \-i ${ifname} \-j ACCEPT")
    if [ "$ipt" = "" ] ; then
        iptables -w 5 -I INPUT -i ${ifname} -j ACCEPT 2>/dev/null || true
    fi

    # Block UE traffic to the Internet: only private (RFC1918) destinations are forwarded
    iptables -w 5 -N "$UE_EGRESS_CHAIN" 2>/dev/null || true
    iptables -w 5 -F "$UE_EGRESS_CHAIN"
    for net in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16; do
        iptables -w 5 -A "$UE_EGRESS_CHAIN" -d "$net" -j RETURN
    done
    iptables -w 5 -A "$UE_EGRESS_CHAIN" -j DROP
    rule=(FORWARD -i "$ifname" ! -o "$ifname" -j "$UE_EGRESS_CHAIN")
    iptables -w 5 -C "${rule[@]}" 2>/dev/null || iptables -w 5 -I "${rule[@]}"

    # IPv6 is always disabled after ipv4
    echo '1' > /proc/sys/net/ipv6/conf/"$ifname"/disable_ipv6 2>/dev/null || sysctl -w net.ipv6.conf."$ifname".disable_ipv6=1 2>/dev/null || true

    # run ltesim_server
    echo "*** Running ltesim_server for $tun_ip_prefix.$first_subnet.1:3000 with -S $MME_TIME_MULTIPLIER"
    /opt/amarisoft/mme/ltesim_server -S "$MME_TIME_MULTIPLIER" -a $tun_ip_prefix.$first_subnet.1:3000 &
    echo "*** Running ltesim_server for $tun_ip_prefix.$first_subnet.1:3001 with -S $MME_TIME_MULTIPLIER"
    /opt/amarisoft/mme/ltesim_server -S "$MME_TIME_MULTIPLIER" -a $tun_ip_prefix.$first_subnet.1:3001 &
    echo "*** Running ltesim_server for $tun_ip_prefix.$first_subnet.1:3002 with -S $MME_TIME_MULTIPLIER"
    /opt/amarisoft/mme/ltesim_server -S "$MME_TIME_MULTIPLIER" -a $tun_ip_prefix.$first_subnet.1:3002 &
else

    ll="$5"     # ipv6 link local address
    addr0="$6"  # Interface ipv6 address
    addr1="$7"  # first ipv6 prefix
    addr2="$8"  # last ipv6 prefix
    mask="$9"   # Mask

    echo "*** Configuring IPv6 pdn '$apn' on ${ifname}, $addr0/$mask"

    echo '0' > /proc/sys/net/ipv6/conf/"$ifname"/disable_ipv6 2>/dev/null || sysctl -w net.ipv6.conf."$ifname".disable_ipv6=0 2>/dev/null || true

    # Add link local address
    ifconfig ${ifname} inet6 add ${addr0}/${mask} up

    # Add route for all prefixes
    ip -6 route add ${addr1}/${mask} dev ${ifname}

    ipt=$(ip6tables -w 5 -S | grep "\-A INPUT \-i ${ifname} \-j ACCEPT")
    if [ "$ipt" = "" ] ; then
        ip6tables -w 5 -I INPUT -i ${ifname} -j ACCEPT
    fi

    # Our network does not use IPv6: UEs may only reach the core itself (INPUT, e.g. IMS),
    # any IPv6 traffic forwarded from the UE is dropped
    rule=(FORWARD -i "$ifname" -j DROP)
    ip6tables -w 5 -C "${rule[@]}" 2>/dev/null || ip6tables -w 5 -I "${rule[@]}"
fi

echo "*** Configuration for pdn '$apn' on ${ifname}, $ifaddr/$mask DONE"
