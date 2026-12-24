"""The model's service out of reach (server/jarvis/backends.py): known in seconds, asked once more, and
never asked twice for a request it may have taken. Offline: a stand-in HTTP client.
    python -m unittest tests.test_backends"""
import sys
import unittest
from pathlib import Path

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis import backends   # noqa: E402

CHUNKS = [b'data: {"choices": [{"delta": {"content": "Done."}, "finish_reason": "stop"}]}\n', b"data: [DONE]\n"]


class Reply:
    status = 200

    def __init__(self, fail):
        self.fail = fail
        self.content = self._lines()

    async def _lines(self):
        for line in CHUNKS:
            yield line

    async def __aenter__(self):
        if self.fail:
            raise self.fail
        return self

    async def __aexit__(self, *_):
        return False


class Http:
    """post() fails with each of `fails` in turn, then answers."""

    def __init__(self, *fails):
        self.fails, self.timeouts = list(fails), []

    def post(self, url, json=None, headers=None, timeout=None):
        self.timeouts.append(timeout)
        return Reply(self.fails.pop(0) if self.fails else None)


def llm(http):
    return backends.LLM({"url": "http://llm", "model": "m", "temperature": 1.0, "max_tokens": 10, "timeout": 120}, http)


class OutOfReach(unittest.IsolatedAsyncioTestCase):
    async def ask(self, http):
        said = []
        text, calls = await llm(http).stream([{"role": "user", "content": "set an alarm"}], None, said.append)
        return text, calls, said

    async def test_a_service_out_of_reach_is_asked_once_more(self):
        http = Http(aiohttp.ConnectionTimeoutError("connect"))
        self.assertEqual(await self.ask(http), ("Done.", [], ["Done."]))
        self.assertEqual(len(http.timeouts), 2)

    async def test_out_of_reach_twice_fails_within_seconds(self):
        http = Http(*[aiohttp.ConnectionTimeoutError("connect")] * 3)
        with self.assertRaises(aiohttp.ConnectionTimeoutError):
            await self.ask(http)
        self.assertEqual(len(http.timeouts), 2)
        self.assertLessEqual(sum(t.connect for t in http.timeouts), 15)      # (the wearer waited 122 s once)
        self.assertLess(http.timeouts[0].sock_read, http.timeouts[0].total)

    async def test_a_request_the_service_may_have_taken_is_not_sent_again(self):
        for error in (aiohttp.SocketTimeoutError("read"), aiohttp.ServerDisconnectedError()):
            http = Http(error)
            with self.assertRaises(type(error)):
                await self.ask(http)
            self.assertEqual(len(http.timeouts), 1)



class Enough(unittest.IsolatedAsyncioTestCase):
    async def test_the_caller_ends_the_stream_when_it_has_all_it_wants(self):
        read = []

        class Long(Reply):
            async def _lines(self):
                for piece in ("```lua\\nx=1\\n", "```", "\\n \\n", "\\n \\n", "\\n \\n"):
                    read.append(piece)
                    yield b'data: {"choices": [{"delta": {"content": "%s"}}]}\n' % piece.encode()
                yield b"data: [DONE]\n"

        class LongHttp(Http):
            def post(self, *a, **kw):
                return Long(None)
        said, stats = [], {}

        def on_text(s):
            said.append(s)
            return "".join(said).count("```") == 2          # (its code block is whole)
        text, _ = await llm(LongHttp()).stream([{"role": "user", "content": "an app"}], None, on_text, stats)
        self.assertEqual(text, "```lua\nx=1\n```")
        self.assertLessEqual(len(read), 3)                    # (the blank lines after it were never paid for)
        self.assertTrue(stats["stopped"])


if __name__ == "__main__":
    unittest.main()
