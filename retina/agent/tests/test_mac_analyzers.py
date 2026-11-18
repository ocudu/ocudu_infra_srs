# SPDX-FileCopyrightText: Copyright (C) 2021-2026 Software Radio Systems Limited
# SPDX-License-Identifier: BSD-3-Clause-Open-MPI

"""
Unit tests for the MAC pcap analyzers: DifferentialKoffsetAnalyzer and PrachTdOccasionAnalyzer.
"""

import unittest

from retina.agent.features.pcap.mac import DifferentialKoffsetAnalyzer, PrachTdOccasionAnalyzer

# ── Packet factory helpers ────────────────────────────────────────────────────


class _FakeLayer:  # pylint: disable=too-few-public-methods
    """The mac-nr layer of a packet, as pyshark exposes it."""

    def __init__(self, koffset):
        self.differential_koffset = str(koffset)


class _FakePacket:  # pylint: disable=too-few-public-methods
    """A captured packet, carrying a mac-nr layer."""

    def __init__(self, layer):
        self._layer = layer

    def __getitem__(self, name):
        if name != "mac-nr":
            raise KeyError(name)
        return self._layer


class _FakeOtherPacket:  # pylint: disable=too-few-public-methods
    """A captured packet of some other protocol, which the analyzer has to look past."""

    def __getitem__(self, name):
        raise KeyError(name)


class _FakeRarLayer:  # pylint: disable=too-few-public-methods
    """The mac-nr layer of a RAR, as pyshark exposes its RA-RNTI."""

    def __init__(self, ra_rnti):
        self.rnti = f"0x{ra_rnti:04x}"


def ra_rnti(s_id, t_id=0, f_id=0):
    """RA-RNTI of TS 38.321, 5.1.3, on the normal uplink carrier."""
    return 1 + s_id + 14 * t_id + 14 * 80 * f_id


def td_occasions_of(ra_rnti_array):
    analyzer = PrachTdOccasionAnalyzer()
    for value in ra_rnti_array:
        analyzer.process(_FakePacket(_FakeRarLayer(value)))
    return analyzer.report().du.nof_prach_td_occasions


def make_packet(koffset):
    return _FakePacket(_FakeLayer(koffset))


def koffsets_of(koffset_array):
    analyzer = DifferentialKoffsetAnalyzer()
    for koffset in koffset_array:
        analyzer.process(make_packet(koffset))
    return list(analyzer.report().du.differential_koffset_array)


# ── Tests ─────────────────────────────────────────────────────────────────────


class TestDifferentialKoffsetAnalyzer(unittest.TestCase):
    """Values the analyzer takes from the Differential Koffset MAC CEs of a capture."""

    def test_no_packets_reports_no_koffset(self):
        self.assertEqual(koffsets_of([]), [])

    def test_single_value_is_reported(self):
        self.assertEqual(koffsets_of([11]), [11])

    def test_values_are_kept_in_the_order_they_were_sent(self):
        self.assertEqual(koffsets_of([10, 11, 12, 13, 14]), [10, 11, 12, 13, 14])

    def test_repeated_value_is_recorded_once(self):
        # A retransmitted MAC CE, and the value in force signalled again after one was lost.
        self.assertEqual(koffsets_of([12, 12, 12]), [12])

    def test_value_returning_is_recorded_again(self):
        # The round trip of a pass falls and grows again, so an earlier value comes back.
        self.assertEqual(koffsets_of([12, 11, 12]), [12, 11, 12])

    def test_zero_is_a_value_like_any_other(self):
        # The derivation clamps at zero once the round trip leaves no room under the cell-specific Koffset.
        self.assertEqual(koffsets_of([11, 0]), [11, 0])

    def test_packet_without_the_field_is_ignored(self):
        analyzer = DifferentialKoffsetAnalyzer()
        analyzer.process(make_packet(12))
        analyzer.process(_FakePacket(object()))
        analyzer.process(make_packet(12))
        self.assertEqual(list(analyzer.report().du.differential_koffset_array), [12])

    def test_packet_of_another_protocol_is_ignored(self):
        analyzer = DifferentialKoffsetAnalyzer()
        analyzer.process(make_packet(12))
        analyzer.process(_FakeOtherPacket())
        analyzer.process(make_packet(13))
        self.assertEqual(list(analyzer.report().du.differential_koffset_array), [12, 13])


class TestPrachTdOccasionAnalyzer(unittest.TestCase):
    """PRACH time-domain occasions the analyzer finds in the RARs of a capture."""

    def test_no_rar_reports_no_occasion(self):
        self.assertEqual(td_occasions_of([]), 0)

    def test_single_rar_is_one_occasion(self):
        self.assertEqual(td_occasions_of([ra_rnti(s_id=0, t_id=9)]), 1)

    def test_occasions_starting_at_different_symbols_are_counted_apart(self):
        # Format A1 occasions start every two symbols.
        self.assertEqual(td_occasions_of([ra_rnti(s_id=s, t_id=9) for s in (0, 2, 4, 6, 8, 10)]), 6)

    def test_same_occasion_in_another_slot_or_frequency_is_counted_once(self):
        self.assertEqual(td_occasions_of([ra_rnti(2, t_id=9), ra_rnti(2, t_id=19), ra_rnti(2, t_id=9, f_id=1)]), 1)

    def test_repeated_rar_is_counted_once(self):
        self.assertEqual(td_occasions_of([ra_rnti(0, t_id=9)] * 3 + [ra_rnti(8, t_id=9)]), 2)

    def test_packet_without_the_field_is_ignored(self):
        analyzer = PrachTdOccasionAnalyzer()
        analyzer.process(_FakePacket(_FakeRarLayer(ra_rnti(4, t_id=9))))
        analyzer.process(_FakePacket(object()))
        analyzer.process(_FakeOtherPacket())
        self.assertEqual(analyzer.report().du.nof_prach_td_occasions, 1)
