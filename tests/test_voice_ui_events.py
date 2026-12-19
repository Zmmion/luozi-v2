"""Voice mini-window integration: structured voice_* UI events (offline fakes)."""

from __future__ import annotations

import asyncio
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from luozi_v2 import voice
from luozi_v2.voice import Console, VoiceFrontDesk, make_ui_event_sink
from tests.test_voice import (
    FakeClient,
    FakeOrchestrator,
    ScriptedRealtimeClient,
    ScriptedSource,
    completed,
    delta,
    wait_until,
    write_wav,
)


class VoiceUiEventTests(unittest.IsolatedAsyncioTestCase):
    async def test_sink_roundtrip_and_truncate(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "voice_ui.jsonl"
            path.write_text("old garbage that must be truncated\n", encoding="utf-8")
            sink = make_ui_event_sink(path)
            sink({"type": "voice_state", "state": "listening", "language": "中文（自动识别）"})
            sink({"type": "voice_partial", "text": "打开计算器"})
            events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([e["type"] for e in events], ["voice_state", "voice_partial"])
            self.assertEqual(events[0]["language"], "中文（自动识别）")
            self.assertEqual(events[1]["text"], "打开计算器")

    async def test_desk_emits_partial_final_answer_and_queue_events(self):
        client = FakeClient()
        lines: list[str] = []
        events: list[dict] = []
        sink = lambda ev: events.append(dict(ev))  # noqa: E731
        gate = threading.Event()
        orch = FakeOrchestrator(
            result={"success": True, "answer": "第一题答案", "steps": 1, "elapsed_s": 0.05, "trace": None, "error": None},
            gate=gate,
        )
        source = ScriptedSource(endless=True)
        desk = VoiceFrontDesk(
            client=client, source=source, orchestrator=orch, console=Console(write=lines.append),
            settle_s=0.05, event_sink=sink,
        )
        run_task = asyncio.create_task(desk.run())
        self.assertTrue(await wait_until(lambda: client.connected == 1 and source.started and desk.listening and len(client.sent_audio) >= 2))
        client.emit({"type": "session.updated", "session": {}})
        client.emit({"type": "input_audio_buffer.speech_started"})
        client.emit(delta(stash="打开计算器"))
        self.assertTrue(await wait_until(lambda: any(e["type"] == "voice_partial" for e in events)))
        self.assertEqual(next(e for e in events if e["type"] == "voice_partial")["text"], "打开计算器")
        self.assertTrue(any(e["type"] == "voice_speech_started" for e in events))

        # first final starts a blocked task; second final must be queued (not executed yet)
        client.emit(completed("打开计算器", item_id="item-a"))
        self.assertTrue(await wait_until(lambda: orch.started.is_set()))
        client.emit(completed("再打开记事本", item_id="item-b"))
        self.assertTrue(await wait_until(lambda: any(e["type"] == "voice_queued" for e in events)))
        queue_ev = next(e for e in events if e["type"] == "voice_queued")
        self.assertEqual(queue_ev["text"], "再打开记事本")
        self.assertEqual(queue_ev["position"], 1)
        finals = [e for e in events if e["type"] == "voice_final"]
        self.assertEqual(finals[0]["text"], "打开计算器")
        self.assertFalse(finals[0]["queued"])
        self.assertEqual(finals[1]["text"], "再打开记事本")
        self.assertTrue(finals[1]["queued"])
        self.assertTrue(any(e["type"] == "voice_task_start" for e in events))

        gate.set()
        self.assertTrue(await wait_until(lambda: len(desk._turns) == 2 and desk.listening))
        self.assertTrue(await wait_until(lambda: len([e for e in events if e["type"] == "voice_answer"]) == 2))
        answers = [e for e in events if e["type"] == "voice_answer"]
        self.assertEqual(answers[0]["task"], "打开计算器")
        self.assertEqual(answers[0]["answer"], "第一题答案")
        self.assertTrue(answers[0]["success"])
        self.assertEqual(answers[1]["task"], "再打开记事本")

        states = [e.get("state") for e in events if e["type"] == "voice_state"]
        self.assertEqual(states[0], "connecting")
        self.assertIn("listening", states)
        self.assertIn("executing", states)
        desk.stop()
        await asyncio.wait_for(run_task, timeout=3)
        self.assertTrue(any(e["type"] == "voice_exit" for e in events))
        self.assertEqual(events[-1]["type"], "voice_exit")

    def test_audio_file_cli_ui_events_include_step_and_exit(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            wav = write_wav(td / "cmd.wav", seconds=0.35, rate=16_000)
            task = "打开计算器，计算 12 加 34，告诉我结果。"
            script = [{"after_bytes": 3200, "events": [{"type": "input_audio_buffer.speech_started"}, delta(stash="打开计算器"), completed(task)]}]
            client = ScriptedRealtimeClient(script)

            class StepOrch:
                model = "qwen3.8-flash"

                def __init__(self, on_step):
                    self.on_step = on_step

                def run(self, task, prior_turns=None):
                    self.on_step({"kind": "tool", "turn": 1, "tool": "open_app", "summary": "打开应用「计算器」", "ok": True, "verified": True, "elapsed_s": 0.21})
                    return {"success": True, "answer": "12 + 34 = 46", "steps": 1, "elapsed_s": 0.3, "trace": None, "error": None}

            evpath = td / "voice_ui.jsonl"
            lines: list[str] = []
            argv = [
                "--audio-file", wav, "--model", "qwen3.8-flash", "--json", "--block-ms", "50", "--file-speed", "0",
                "--tail-silence-ms", "100", "--settle-s", "0.15", "--no-speech-grace-s", "0.8",
                "--trace-dir", str(td / "traces"), "--ui-events", str(evpath),
            ]
            rc = voice.main(
                argv,
                orchestrator_factory=lambda **kw: StepOrch(kw.get("on_step")),
                client_factory=lambda **kw: client,
                out=lines.append,
            )
            self.assertEqual(rc, 0, "\n".join(lines))
            events = [json.loads(line) for line in evpath.read_text(encoding="utf-8").splitlines() if line.strip()]
            types = [e["type"] for e in events]
            for needed in (
                "voice_state", "voice_speech_started", "voice_partial", "voice_final",
                "voice_task_start", "voice_step", "voice_answer", "voice_exit",
            ):
                self.assertIn(needed, types, types)
            final_ev = next(e for e in events if e["type"] == "voice_final")
            self.assertEqual(final_ev["text"], task)
            self.assertTrue(any("中文" in str(e.get("language", "")) for e in events if e["type"] == "voice_state"))
            step = next(e for e in events if e["type"] == "voice_step")
            self.assertEqual(step["tool"], "open_app")
            self.assertTrue(step["ok"] and step["verified"])
            answer = next(e for e in events if e["type"] == "voice_answer")
            self.assertEqual(answer["task"], task)
            self.assertEqual(answer["answer"], "12 + 34 = 46")
            self.assertTrue(answer["success"])
            self.assertTrue(any(e.get("state") == "listening" for e in events if e["type"] == "voice_state"))
            self.assertFalse(events[-1].get("running", True))  # final voice_exit / exited state carries running=false
            # no sensitive env / API key in the UI event log
            raw = evpath.read_text(encoding="utf-8")
            self.assertNotIn("DASHSCOPE_API_KEY", raw)

    async def test_desk_failure_states_and_exit(self):
        client = FakeClient()
        client.connect_error = RuntimeError("network down")
        events: list[dict] = []
        desk = VoiceFrontDesk(
            client=client, source=ScriptedSource(endless=True), orchestrator=None,
            console=Console(write=lambda s: None), transcribe_only=True, event_sink=events.append,
        )
        with self.assertRaises(RuntimeError):
            await desk.run()
        states = [e.get("state") for e in events if e["type"] == "voice_state"]
        self.assertEqual(states[0], "connecting")
        self.assertIn("error", states)
        self.assertEqual(states[-1], "exited")
        self.assertTrue(any(e["type"] == "voice_exit" for e in events))


if __name__ == "__main__":
    unittest.main()
