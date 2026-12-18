"""Isolated five-board loop. No TCP connections or physical outputs."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_tmp = tempfile.TemporaryDirectory()
with patch.dict(os.environ, GAKUNA_DATABASE_PATH=str(Path(_tmp.name)/'init.db')):
    import GAKUNA_SERVER_V3 as server

live_estimate = server.live_route_estimate


@unittest.skipUnless(importlib.util.find_spec('onnx'), 'Requires ONNX')
class VerifiedControlTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.client = server.app.test_client()
        self.boards = {}
        for name in server.THERMAL_INSTALLED:
            board = server.NodeState(dict(id=name, name=name, ip='DHCP', port=5001))
            board.conn = Mock()
            board.connected = True
            board.last_seen_epoch = time.time()
            self.boards[name] = board
        self.snapshot = dict(source='live', timestamp=time.time(),
                             segments={k:'clear' for k in server.EDGE_IDS},nodes={})
        for n in self.boards:
            self.snapshot['nodes'][n] = {k:dict(value=v,timestamp=self.snapshot['timestamp'])
                                         for k,v in [('air',25),('thermal',30)]}
        self.result = dict(server.calculate_routes(self.snapshot), valid_for_seconds=1)
        patches = [patch.multiple(server, nodes=self.boards, hardware_mode='graph',
                                  hardware_model=None, hardware_enabled=False, system_enabled=True,
                                  DATABASE_PATH=str(Path(tmp.name)/'cycles.db')),
                   patch.object(server,'live_route_estimate',side_effect=lambda:self.result),
                   patch.object(server.socketio,'emit')]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        self.ack(False)

    def ack(self, armed=True):
        for node in self.boards.values():
            node.update_control_report(dict(control_protocol=3, system_on=True, control_armed=armed,
                control_sign=node.current_sign if node.sign_seq else 'STOP', audio_ready=True,
                sign_ack=node.sign_seq, sound_ack=0))

    def switch(self, **options):
        return self.client.post('/api/hardware-control',json=dict(enabled=True,mode='v5') | options)

    def last(self):
        return self.client.get('/api/hardware-control/v5-log').get_json()[-1]

    def arm(self):
        self.assertEqual(self.switch().status_code,200)
        for board in self.boards.values():
            board.conn.sendall.assert_called_once_with(b'ARM_TEST\n')
        self.ack()
        server.control_cycle()

    def test_mode_guard_and_disarm(self):
        self.assertEqual(self.switch(snapshot=self.snapshot).status_code,400)
        with patch.object(server.verified_control,'load_model',side_effect=RuntimeError), patch.object(server.app.logger,'exception'):
            self.assertEqual(self.switch().status_code,503)
        self.assertFalse(server.hardware_enabled)
        self.arm()
        self.assertEqual(self.switch(mode='graph').status_code,409)
        self.assertEqual(self.switch(enabled=False).get_json()['mode'],'graph')
        self.assertIsNone(server.hardware_model)
        for board in self.boards.values():
            board.conn.sendall.assert_called_with(b'DISARM_TEST\n')

    def test_ack_chain_and_manual_priority(self):
        self.arm()
        entry = self.last()
        self.assertIsNotNone(entry['proposal'])
        self.assertEqual(self.boards['node_11'].current_sign,'LEFT')
        upper = self.boards['node_21']
        self.assertEqual(upper.current_sign,'STOP')
        self.ack()
        server.control_cycle()
        self.assertEqual(upper.current_sign,'RIGHT')
        self.assertIsNotNone(self.last()['boards']['node_11']['ack_ms'])
        self.assertTrue(self.boards['node_11'].send_command('STOP'))
        self.ack()
        server.control_cycle()
        self.assertTrue(self.last()['boards']['node_11']['override'])
        self.assertIn('node_11',self.last()['excluded'])
        self.assertNotEqual(upper.current_sign,'RIGHT')

    def test_no_provisional_or_simulated_control(self):
        self.arm()
        for name in self.boards:
            if not server.THERMAL_INSTALLED[name]:
                del self.snapshot['nodes'][name]['thermal']
        partial = dict(server.calculate_routes(self.snapshot),valid_for_seconds=1)
        for data in [partial, dict(self.result,source='simulated'),dict(self.result,provisional=True),
                     dict(self.result,valid_for_seconds=0), dict(self.result,valid_for_seconds=1e-9)]:
            self.result = data
            server.control_cycle()
            self.assertTrue(all(n.current_sign=='STOP' for n in self.boards.values()))

    def test_live_inventory_rejects_uninstalled_thermal_channels(self):
        for n in self.boards.values():
            n.temperature, n.route_thermal = 25,30
            n.temperature_last_epoch = n.route_thermal_last_epoch = time.time()
        with patch.object(server,'hardware_mode','v5'), patch.object(server,'live_marker_observations',return_value=[]):
            result = live_estimate()
        for name,installed in server.THERMAL_INSTALLED.items():
            self.assertEqual(result['nodes'][name]['source'],'air_and_thermal' if installed else 'air_only')

    def test_fallback_and_closed_exit(self):
        from sign_plans import PLANS
        self.arm()
        with patch('sign_v5.predict',side_effect=RuntimeError):
            server.control_cycle()
            self.assertEqual(self.last()['fallback'],'Inference failed')
        with patch('sign_v5.predict',return_value=PLANS.index(('STOP',)*5)):
            server.control_cycle()
            self.assertEqual(self.last()['fallback'],'Exit or STOP mismatch')
        with patch('sign_v5.predict',return_value=PLANS.index(('LEFT','RIGHT','LEFT','LEFT','LEFT'))):
            server.control_cycle()
            self.assertEqual(self.last()['fallback'],'Higher route cost')
        self.snapshot['segments']['floor1_exit|floor1_hall_mid']='blocked'
        self.result = dict(server.calculate_routes(self.snapshot),valid_for_seconds=1)
        server.control_cycle()
        self.assertEqual(self.last()['selected'],['STOP']*5)
        self.assertTrue(all(n.current_sign=='STOP' for n in self.boards.values()))
