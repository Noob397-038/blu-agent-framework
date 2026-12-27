import threading
import time
import unittest

from blu import paths, wire
from blu.engine import catalogue
from blu.engine.catalogue import Model
from blu.engine.manager import Manager
from blu.engine.service import Engine
from tests.support import Sandboxed


class FakeRunner:
    loads = []

    def __init__(self, model):
        self.model = model
        self.stopped = False
        FakeRunner.loads.append(model.id)

    def chat(self, messages, max_tokens, temperature, json_only):
        time.sleep(0.05)
        return {"text": f"{self.model.id}: {messages[-1]['content']}", "timings": {}}

    def stop(self):
        self.stopped = True


FAKES = {"llm": FakeRunner, "whisper": FakeRunner, "detector": FakeRunner, "voice": FakeRunner}


class ManagerTests(unittest.TestCase):
    def setUp(self):
        FakeRunner.loads = []

    def test_only_one_big_model_is_loaded_and_swaps_wait_for_running_jobs(self):
        manager = Manager(FAKES)
        big_a = Model("a", "llm", "a", {}, 4000)
        big_b = Model("b", "llm", "b", {}, 5000)
        small = Model("s", "llm", "s", {}, 1000)
        order = []
        with manager.lease(big_a):
            with manager.lease(small):
                pass
            self.assertEqual(sorted(manager.status()["loaded"]), ["a", "s"])

            def second():
                with manager.lease(big_b):
                    order.append("b running")
            thread = threading.Thread(target=second)
            thread.start()
            time.sleep(0.2)
            order.append("a finishing")             # b must not load while a's job runs
        thread.join(5)
        self.assertEqual(order, ["a finishing", "b running"])
        self.assertEqual(sorted(manager.status()["loaded"]), ["b"])     # the idle small one made room
        self.assertEqual(manager.swaps, 1)

    def test_idle_small_models_are_tidied(self):
        manager = Manager(FAKES, idle_s=0)
        with manager.lease(Model("s", "llm", "s", {}, 100)):
            pass
        manager.tidy()
        self.assertEqual(manager.status()["loaded"], [])


class EngineTests(Sandboxed):
    def setUp(self):
        super().setUp()
        FakeRunner.loads = []
        self.engine = Engine(Manager(FAKES), limits={})
        self.server = wire.serve(paths.socket("engine"), self.engine.connection)

    def tearDown(self):
        self.server.shutdown()
        super().tearDown()

    def test_a_task_goes_to_its_model(self):
        from blu.engine import client
        self.assertEqual(client.chat("review", "sys", "hello"), "qwen3.5-2b: hello")
        self.assertEqual(client.chat("summarise-meeting", "sys", "x"), "qwen3.5-4b: x")
        with self.assertRaises(client.EngineError):
            client.ask("no-such-task")

    def test_the_table_can_be_changed_but_only_to_a_model_of_the_same_kind(self):
        (paths.root() / "engine").mkdir(parents=True, exist_ok=True)
        (paths.root() / "engine" / "tasks.json").write_text('{"talk": "qwen3.5-2b", "review": "whisper-turbo"}')
        table = catalogue.tasks()
        self.assertEqual(table["talk"], "qwen3.5-2b")
        self.assertEqual(table["review"], "qwen3.5-2b")

    def test_bangla_is_transcribed_by_the_bangla_model_where_it_is_and_english_by_turbo(self):
        class Heard(FakeRunner):
            def transcribe(self, audio, language, beam=None):
                return {"text": f"{self.model.id}:{language}", "segments": [], "seconds": 0}
        engine = Engine(Manager({**FAKES, "whisper": Heard}), limits={})
        ask = lambda language: engine.handle({"task": "transcribe", "audio": "a.wav", "language": language}, "blu-gate")
        self.assertEqual((ask("bn")["model"], ask("en")["model"]), ("whisper-turbo", "whisper-turbo"))   # not there yet
        model = catalogue.MODELS["whisper-bn"]
        (paths.models() / model.folder).mkdir(parents=True)
        (paths.models() / model.folder / model.files["model"]).write_bytes(b"ggml")
        self.assertEqual((ask("bn")["model"], ask("bn")["text"]), ("whisper-bn", "whisper-bn:bn"))
        self.assertEqual(ask("en")["model"], "whisper-turbo")

    def test_a_caller_over_its_daily_limit_is_refused(self):
        self.engine.limits = {}
        import pwd, os
        me = pwd.getpwuid(os.getuid()).pw_name
        self.engine.usage[me] = 10 ** 9
        reply = wire.call(paths.socket("engine"), {"task": "talk", "messages": []})
        self.assertFalse(reply["ok"])
        self.assertIn("model time", reply["error"])


if __name__ == "__main__":
    unittest.main()


class SpeechSettingTests(Sandboxed):
    def test_banglas_beam_is_one_unless_siam_changes_it(self):
        from blu.engine import runners
        self.assertEqual(runners.speech_setting("beam_bn", 1), 1)
        (paths.root() / "engine").mkdir(parents=True, exist_ok=True)
        (paths.root() / "engine" / "speech.json").write_text('{"beam_bn": 5, "beam_en": 99}')
        self.assertEqual(runners.speech_setting("beam_bn", 1), 5)
        self.assertEqual(runners.speech_setting("beam_en", 5), 5)          # out of range: the default
