#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
import copy
import runpy
import unittest
from pathlib import Path

from bf4_reconcile import desired

verify = runpy.run_path(str(Path(__file__).with_name('verify-bf4.py')))


def chain(name):
    return dict(ports=[dict(serviceInterface=dict(matchLabels=dict(interface=name))),
                       dict(service=dict(name='doca-hbn', interface=name + '_if'))],
                serviceMTU=1500)


class BF4ReconcileTest(unittest.TestCase):
    def setUp(self):
        self.switches = [chain('p1'), chain('c0pf0'), chain('p0')]
        self.owner = dict(spec=dict(dpus=dict(flavor='lab-hash'),
                                    serviceChains=dict(switches=self.switches)))

    def test_only_two_uplinks(self):
        self.assertEqual(desired(self.owner, 'lab'), [
            ('/spec/dpus/flavor', 'lab'),
            ('/spec/serviceChains/switches/0/serviceMTU', 9000),
            ('/spec/serviceChains/switches/2/serviceMTU', 9000)])
        self.owner['spec']['dpus']['flavor'] = 'lab'
        for i in (0, 2):
            self.switches[i]['serviceMTU'] = 9000
        self.assertEqual(desired(self.owner, 'lab'), [])

    def test_reject_ambiguous_topology_and_unrelated_flavor(self):
        for replacement in (chain('p0'), chain('p2'), chain('p1')):
            if replacement == chain('p1'):
                replacement['ports'][1]['service']['name'] = 'other'
            obj = copy.deepcopy(self.owner)
            obj['spec']['serviceChains']['switches'][0] = replacement
            with self.assertRaises(ValueError):
                desired(obj, 'lab')
        with self.assertRaises(ValueError):
            desired(self.owner, 'other')

    def test_stale_readiness(self):
        obj = dict(metadata=dict(generation=2), status=dict(conditions=[
            dict(type='Ready', status='True', observedGeneration=1)]))
        self.assertFalse(verify['ready'](obj))
        obj['status']['conditions'][0]['observedGeneration'] = 2
        self.assertTrue(verify['ready'](obj))

    def test_two_stable_peers_required(self):
        peer = dict(state='Established', peerUptimeMsec=60000, pfxRcd=1, pfxSnt=1)
        check = verify['established']
        self.assertFalse(check(dict(peers=dict(dpu1=peer))))
        self.assertTrue(check(dict(peers=dict(dpu1=peer, dpu1b=peer))))
        for field, value in [('state', 'Idle'), ('peerUptimeMsec', 59999),
                             ('pfxSnt', 0), ('pfxRcd', 0)]:
            self.assertFalse(check(dict(peers=dict(dpu1=peer, dpu1b={**peer, field: value}))))


if __name__ == '__main__':
    unittest.main()
