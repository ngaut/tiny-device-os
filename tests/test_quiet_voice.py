"""Quiet checks cannot silently fall back to acoustic playback or replay a partial upload."""
import base64
import json
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import quiet_voice


class QuietVoiceTests(unittest.TestCase):
    def test_lost_begin_ack_releases_upload_for_immediate_retry(self):
        active = None
        actions = []

        def request(operation, *, action, id, **fields):
            nonlocal active
            actions.append((action, id))
            if action == "begin":
                if active is not None:
                    raise RuntimeError("Another voice test is active")
                active = id
                if len(actions) == 1:
                    raise TimeoutError("begin acknowledgement lost")
            elif action == "cancel":
                self.assertEqual(id, active)
                active = None
            return "json", b"{}"

        client = Mock()
        client.request.side_effect = request
        with self.assertRaisesRegex(TimeoutError, "acknowledgement lost"):
            quiet_voice.start(client, bytes(16))
        self.assertEqual(actions, [("begin", actions[0][1]), ("cancel", actions[0][1])])
        retry = quiet_voice.start(client, bytes(16))
        self.assertEqual(actions[2:], [(name, retry) for name in ("begin", "chunk", "play")])

    def test_recorded_fixture_preserves_pcm_without_using_speakers(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wake-and-request.wav"
            samples = bytes.fromhex("23017805") * 30
            with wave.open(str(path), "wb") as out:
                out.setparams((1, 2, 16000, 0, "NONE", ""))
                out.writeframes(samples)
            with patch.object(quiet_voice.subprocess, "run") as play:
                pcm = quiet_voice.fixture(wav=path)
                play.assert_not_called()
            self.assertEqual(pcm, bytes(57600) + samples + bytes(35200))

    def test_failed_chunk_cancels_before_play(self):
        client = Mock()
        client.request.side_effect = [("json", b"{}"), ("json", b"{}"), TimeoutError(), ("json", b"{}")]
        data = bytes(range(256)) * 4
        with self.assertRaises(TimeoutError):
            quiet_voice.start(client, data)
        fields = [call.kwargs for call in client.request.call_args_list]
        self.assertEqual([f["action"] for f in fields], ["begin", "chunk", "chunk", "cancel"])
        self.assertEqual(fields[2]["offset"], 336)
        self.assertEqual(base64.b64decode(fields[1]["pcm"]), data[:672])

    def test_success_requires_transcription_and_nonzero_reply_audio(self):
        result = dict(state="done", phases=14, transcript="test", reply_samples=16000,
                      reply_peak=1000, muted_frames=0)
        client = Mock()
        client.request.return_value = ("json", json.dumps(result).encode())
        with self.assertRaisesRegex(RuntimeError, "Incomplete"):
            quiet_voice.finish(client, 123)
        self.assertEqual(client.request.call_args_list[-1].kwargs["action"], "cancel")
