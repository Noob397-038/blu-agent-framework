import unittest
import json

from blu import paths
from blu.breakers.watch import CIRCUITS, Watch, interface_bytes
from tests.support import Sandboxed


class WatchTests(Sandboxed):
    def test_rates_per_circuit_and_everything_else_and_never_a_trip(self):
        counters = {"bluaos.service": [0, 0], "machine": [0, 0]}

        def units(unit):
            return tuple(counters.get(unit, [0, 0]))

        watch = Watch(units=units, interfaces=lambda: tuple(counters["machine"]), log_s=0)
        watch.sample()
        counters["bluaos.service"] = [1000, 500]
        counters["machine"] = [5000, 900]
        state = watch.sample()
        by_id = {c["id"]: c for c in state["circuits"]}
        self.assertEqual(state["mode"], "watch-only")
        self.assertEqual(len(by_id), len(CIRCUITS))
        self.assertGreater(by_id["browser"]["out_bps"], 0)
        self.assertEqual(by_id["else"]["in_bytes"], 4000)
        saved = json.loads((paths.root() / "breakers" / "state.json").read_text())
        self.assertEqual(saved["mode"], "watch-only")
        self.assertTrue((paths.root() / "breakers" / "log.jsonl").read_text().strip())

    def test_reads_the_machines_interfaces(self):
        received, sent = interface_bytes()
        self.assertGreaterEqual(received, 0)
        self.assertGreaterEqual(sent, 0)


class CloudBrainTests(Sandboxed):
    def test_the_engines_own_loopback_is_never_counted_as_cloud_traffic(self):
        asked = []
        watch = Watch(units=lambda unit: asked.append(unit) or (0, 0), interfaces=lambda: (0, 0), log_s=0)
        watch.sample()
        self.assertNotIn("blu-engine.service", asked)


class MachineCountersTests(unittest.TestCase):
    def test_the_machines_interfaces_are_read_through_pid_1_not_blus_own_namespace(self):
        import inspect
        from blu.breakers import watch
        self.assertIn("/proc/1/net/dev", inspect.getsource(watch.interface_bytes))
        received, sent = watch.interface_bytes()
        self.assertGreaterEqual(received + sent, 0)
