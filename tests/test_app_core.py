"""Offline tests for the v2 desktop app backend (no GUI, no desktop, no network)."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from luozi_v2.app import AppApi, EventBus, SettingsStore, TaskRunner, default_settings


class FakeKeyring:
    def __init__(self):
        self.value = ""
        self.deleted = 0

    def get(self) -> str:
        return self.value

    def set(self, value: str) -> None:
        self.value = value

    def delete(self) -> None:
        self.deleted += 1
        self.value = ""


class AppSettingsTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="luozi_v2_app_")
        self.path = Path(self._td.name) / "settings.json"
        self.kr = FakeKeyring()
        self.store = SettingsStore(self.path, keyring_backend=self.kr)

    def tearDown(self):
        self._td.cleanup()

    def test_defaults(self):
        s = self.store.get()
        self.assertEqual(s["model"], "qwen3.8-flash")
        self.assertTrue(s["keep_apps_open"])
        self.assertEqual(s["max_steps"], 8)
        self.assertFalse(self.store.has_api_key())

    def test_save_roundtrip_and_key_not_in_file(self):
        saved = self.store.save({"model": "qwen3.8-max", "keep_apps_open": False, "max_steps": 10, "api_key": "sk-test-12345678"})
        self.assertEqual(saved["model"], "qwen3.8-max")
        self.assertFalse(saved["keep_apps_open"])
        self.assertEqual(saved["max_steps"], 10)
        self.assertEqual(self.kr.value, "sk-test-12345678")
        self.assertTrue(self.store.has_api_key())
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("sk-test-12345678", raw)
        again = SettingsStore(self.path, keyring_backend=self.kr)
        self.assertEqual(again.get()["model"], "qwen3.8-max")
        self.assertFalse(again.get()["keep_apps_open"])
        self.assertEqual(again.api_key(), "sk-test-12345678")

    def test_clear_key_and_not_override_when_blank(self):
        self.store.save({"api_key": "sk-test-12345678"})
        self.store.save({"model": "qwen4-max", "api_key": ""})
        self.assertEqual(self.kr.value, "sk-test-12345678")
        self.store.save({"clear_api_key": True})
        self.assertEqual(self.kr.value, "")
        self.assertEqual(self.kr.deleted, 1)
        self.assertFalse(self.store.has_api_key())

    def test_invalid_values_rejected(self):
        with self.assertRaises(ValueError):
            self.store.save({"model": "no-such-model"})
        with self.assertRaises(ValueError):
            self.store.save({"max_steps": 99})
        with self.assertRaises(ValueError):
            self.store.save({"base_url": "ftp://bad"})
        with self.assertRaises(ValueError):
            self.store.save({"api_key": "short"})
        self.assertEqual(self.store.get()["model"], "qwen3.8-flash")

    def test_accepts_partial_payload(self):
        self.store.save({"model": "qwen3.8-max"})
        self.assertTrue(self.store.get()["keep_apps_open"])
        self.assertEqual(self.store.get()["max_steps"], 8)


class FakeOrchestrator:
    def __init__(self, settings, on_step, delay=0.12, fail=False):
        self.settings = settings
        self.on_step = on_step
        self.delay = delay
        self.fail = fail

    def run(self, task):
        self.on_step({"kind": "tool", "turn": 1, "tool": "fake_tool", "summary": f"working {task}", "ok": True, "verified": True, "elapsed_s": 0.01})
        time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("boom")
        return {"success": True, "answer": f"done:{task}", "steps": 1, "elapsed_s": self.delay, "error": None, "trace": None, "model": self.settings.get("model")}


class AppQueueTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="luozi_v2_appq_")
        self.store = SettingsStore(Path(self._td.name) / "settings.json", keyring_backend=FakeKeyring())

    def tearDown(self):
        self._td.cleanup()

    def _wait_answer(self, bus, task, timeout=6.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            for ev in bus.after(0):
                if ev.get("type") == "answer" and ev.get("task") == task:
                    return ev
            time.sleep(0.03)
        return None

    def test_queue_fifo_and_events(self):
        bus = EventBus()
        made = []

        def factory(settings, on_step):
            o = FakeOrchestrator(settings, on_step)
            made.append(o)
            return o

        runner = TaskRunner(self.store, bus=bus, orchestrator_factory=factory)
        try:
            r1 = runner.submit("first")
            self.assertTrue(r1["ok"])
            self.assertFalse(r1["queued"])
            r2 = runner.submit("second")
            self.assertTrue(r2["queued"])
            r3 = runner.submit("third")
            self.assertTrue(r3["queued"])
            self.assertGreaterEqual(r3["position"], 1)
            a2 = self._wait_answer(bus, "second")
            a3 = self._wait_answer(bus, "third")
            self.assertIsNotNone(a2)
            self.assertIsNotNone(a3)
            self.assertEqual(a2["answer"], "done:second")
            self.assertEqual(a3["answer"], "done:third")
            events = bus.after(0)
            types = [e["type"] for e in events]
            self.assertIn("user", types)
            self.assertIn("queued", types)
            self.assertIn("start", types)
            self.assertIn("step", types)
            self.assertIn("answer", types)
            answers = [e["task"] for e in events if e["type"] == "answer"]
            self.assertEqual(answers, ["first", "second", "third"])
            starts = [e["task"] for e in events if e["type"] == "start"]
            self.assertEqual(starts, ["first", "second", "third"])
            self.assertEqual([h["task"] for h in runner.history(5)], ["first", "second", "third"])
            # poll_events(after) only returns newer events
            last_id = events[-1]["id"]
            self.assertEqual(bus.after(last_id), [])
        finally:
            runner.stop()

    def test_failure_does_not_block_next_task(self):
        bus = EventBus()
        count = {"n": 0}

        def factory(settings, on_step):
            count["n"] += 1
            return FakeOrchestrator(settings, on_step, delay=0.05, fail=(count["n"] == 1))

        runner = TaskRunner(self.store, bus=bus, orchestrator_factory=factory)
        try:
            runner.submit("bad")
            runner.submit("good")
            deadline = time.time() + 5
            ans = {}
            while time.time() < deadline and len(ans) < 2:
                for ev in bus.after(0):
                    if ev.get("type") == "answer":
                        ans[ev["task"]] = ev
                time.sleep(0.03)
            self.assertFalse(ans["bad"]["success"])
            self.assertIn("boom", ans["bad"]["error"])
            self.assertTrue(ans["good"]["success"])
            self.assertEqual(ans["good"]["answer"], "done:good")
        finally:
            runner.stop()

    def test_empty_task_rejected(self):
        runner = TaskRunner(self.store, bus=EventBus(), orchestrator_factory=lambda s, cb: FakeOrchestrator(s, cb))
        try:
            self.assertFalse(runner.submit("   ")["ok"])
            self.assertEqual(runner.status()["queue_len"], 0)
        finally:
            runner.stop()


class AppApiTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="luozi_v2_api_")
        self.kr = FakeKeyring()
        self.store = SettingsStore(Path(self._td.name) / "settings.json", keyring_backend=self.kr)
        self.bus = EventBus()
        self.runner = TaskRunner(self.store, bus=self.bus, orchestrator_factory=lambda s, cb: FakeOrchestrator(s, cb, delay=0.05))
        self.api = AppApi(self.store, self.runner)

    def tearDown(self):
        self.runner.stop()
        self._td.cleanup()

    def test_bootstrap_and_poll_and_settings(self):
        boot = self.api.bootstrap()
        self.assertTrue(boot["ok"])
        self.assertEqual(boot["version"], "0.2.1")
        self.assertIn("settings", boot)
        self.assertIn("has_api_key", boot)
        self.assertFalse(boot["has_api_key"])
        res = self.api.save_settings({"model": "qwen3.8-max", "api_key": "sk-test-12345678", "keep_apps_open": False, "max_steps": 9})
        self.assertTrue(res["ok"])
        self.assertTrue(res["has_api_key"])
        self.assertEqual(res["settings"]["model"], "qwen3.8-max")
        self.assertFalse(res["settings"]["keep_apps_open"])
        self.assertTrue(self.api.bootstrap()["has_api_key"])
        r = self.api.run_task("hello")
        self.assertTrue(r["ok"])
        deadline = time.time() + 4
        events = []
        after = 0
        while time.time() < deadline:
            polled = self.api.poll_events(after)
            events.extend(polled["events"])
            after = polled["next"]
            if any(e["type"] == "answer" for e in events):
                break
            time.sleep(0.03)
        self.assertTrue(any(e["type"] == "answer" for e in events))
        self.assertTrue(any(e["type"] == "step" for e in events))
        self.assertEqual(self.api.get_status()["status"]["queue_len"], 0)
        self.assertFalse(self.api.save_settings({"model": "bad-model"})["ok"])

    def test_window_noop_methods_do_not_crash_without_window(self):
        self.assertTrue(self.api.minimize()["ok"])
        self.assertTrue(self.api.hide_window()["ok"])
        self.assertTrue(self.api.show_window()["ok"])

    def test_clear_history(self):
        self.api.run_task("x")
        deadline = time.time() + 4
        while time.time() < deadline and not self.runner.history():
            time.sleep(0.03)
        self.assertTrue(self.runner.history())
        self.api.clear_history()
        self.assertEqual(self.runner.history(), [])

    def test_compact_mode_resizes_window_and_bootstrap_voice(self):
        class FakeWindow:
            def __init__(self):
                self.calls = []

            def resize(self, width, height):
                self.calls.append((width, height))

        fw = FakeWindow()
        api = AppApi(self.store, self.runner, window=fw, voice_event_path=Path(self._td.name) / "voice_ui.jsonl")
        boot = api.bootstrap()
        self.assertFalse(boot["compact"])
        self.assertIn("中文", boot["voice"]["language"])
        self.assertFalse(boot["voice"]["running"])
        self.assertEqual(boot["voice"]["state"], "idle")

        r = api.set_compact(True)
        self.assertTrue(r["ok"])
        self.assertTrue(r["compact"])
        self.assertEqual((r["width"], r["height"]), (440, 360))
        self.assertEqual(fw.calls[-1], (440, 360))
        self.assertTrue(api.bootstrap()["compact"])

        r = api.set_compact(False)
        self.assertTrue(r["ok"])
        self.assertFalse(r["compact"])
        self.assertEqual(fw.calls[-1], (440, 700))
        # string values coming from a JS layer are accepted too
        r = api.set_compact("true")
        self.assertTrue(r["compact"])
        self.assertEqual(fw.calls[-1], (440, 360))

    def test_voice_event_file_is_tailed_once_and_mapped_to_bus(self):
        path = Path(self._td.name) / "voice_ui.jsonl"
        api = AppApi(self.store, self.runner, voice_event_path=path)
        lines = [
            {"type": "voice_state", "running": True, "state": "connecting", "language": "中文（自动识别）"},
            {"type": "voice_state", "running": True, "state": "listening", "language": "中文（自动识别）"},
            {"type": "voice_partial", "text": "打开计算"},
            {"type": "voice_final", "text": "打开计算器", "executing": False, "queued": False},
            {"type": "voice_task_start", "task": "打开计算器"},
            {"type": "voice_answer", "task": "打开计算器", "success": True, "answer": "46", "steps": 2, "elapsed_s": 1.2},
        ]
        # last line is intentionally split: app must only consume complete lines
        raw = "\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n" + '{"type":"voice_partial","text":"半'
        path.write_text(raw, encoding="utf-8")
        got = api.poll_events(0)
        types = [e["type"] for e in got["events"]]
        self.assertEqual(types, ["voice_state", "voice_state", "voice_partial", "voice_final", "voice_task_start", "voice_answer"])
        self.assertEqual(got["next"], got["events"][-1]["id"])
        # nothing new on the next poll
        again = api.poll_events(got["next"])
        self.assertEqual(again["events"], [])
        # complete the trailing line; only the single new event is delivered
        with open(path, "a", encoding="utf-8") as fh:
            fh.write('句"}\n')
        got2 = api.poll_events(again["next"])
        self.assertEqual([e["type"] for e in got2["events"]], ["voice_partial"])
        self.assertEqual(got2["events"][0]["text"], "半句")

    def test_voice_start_command_uses_ui_events_and_exit_is_reported(self):
        path = Path(self._td.name) / "voice_ui.jsonl"
        api = AppApi(self.store, self.runner, voice_event_path=path)
        fake_proc = mock.Mock()
        fake_proc.poll.return_value = None
        with mock.patch("luozi_v2.app.subprocess.Popen", return_value=fake_proc) as popen:
            r = api.voice_start()
            self.assertTrue(r["ok"])
            self.assertFalse(r["already_running"])
            self.assertTrue(r["running"])
            self.assertIn("中文", r["language"])
            cmd = popen.call_args[0][0]
            self.assertIn("--ui-events", cmd)
            self.assertEqual(cmd[cmd.index("--ui-events") + 1], str(path))
            boot = api.bootstrap()
            self.assertTrue(boot["voice"]["running"])
            self.assertEqual(boot["voice"]["state"], "connecting")
            r2 = api.voice_start()
            self.assertTrue(r2["already_running"])
            self.assertEqual(popen.call_count, 1)
        # the voice process exits without writing events: app still emits exit
        fake_proc.poll.return_value = 0
        evs = api.poll_events(0)["events"]
        types = [e["type"] for e in evs]
        self.assertIn("voice_exit", types)
        self.assertEqual(types[-1], "voice_state")
        self.assertFalse(evs[-1]["running"])
        self.assertEqual(evs[-1]["state"], "exited")
        self.assertFalse(api.bootstrap()["voice"]["running"])

    def test_stale_voice_log_is_not_replayed_on_startup(self):
        path = Path(self._td.name) / "voice_ui.jsonl"
        path.write_text(
            json.dumps({"type": "voice_state", "running": True, "state": "listening"}) + "\n"
            + json.dumps({"type": "voice_final", "text": "旧会话的话"}) + "\n",
            encoding="utf-8",
        )
        api = AppApi(self.store, self.runner, voice_event_path=path)
        boot = api.bootstrap()
        self.assertFalse(boot["voice"]["running"])
        self.assertEqual(boot["voice"]["state"], "idle")
        self.assertEqual([e for e in api.poll_events(0)["events"] if e["type"].startswith("voice_")], [])
        # starting a new voice session resets the log and starts delivering events
        fake_proc = mock.Mock()
        fake_proc.poll.return_value = None
        with mock.patch("luozi_v2.app.subprocess.Popen", return_value=fake_proc):
            r = api.voice_start()
            self.assertTrue(r["ok"])
            path.write_text(json.dumps({"type": "voice_partial", "text": "新会话"}) + "\n", encoding="utf-8")
            evs = api.poll_events(0)["events"]
            self.assertTrue(any(e["type"] == "voice_partial" and e.get("text") == "新会话" for e in evs))


if __name__ == "__main__":
    unittest.main()
