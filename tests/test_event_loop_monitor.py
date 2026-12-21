import asyncio
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import server
from vibeone.event_loop_monitor import monitor_event_loop


def _workers():
    return [t for t in threading.enumerate() if t.name == "vibeone-loop-watchdog"]


class LoopMonitorTests(unittest.IsolatedAsyncioTestCase):
    async def test_healthy_loop_and_exception_cleanup(self):
        logger = Mock()
        with self.assertRaisesRegex(ValueError, "shutdown"):
            with monitor_event_loop(logger, interval=.01, stall=.1, warn=.05):
                await asyncio.sleep(.14)
                self.assertEqual(len(_workers()), 1)
                raise ValueError("shutdown")
        self.assertFalse(_workers())
        await asyncio.sleep(.02)
        logger.warning.assert_not_called()

    async def test_late_heartbeat_below_stack_threshold(self):
        logger = Mock()
        with monitor_event_loop(logger, interval=.01, warn=.02, stall=1):
            time.sleep(.05)
            await asyncio.sleep(.02)
        logger.warning.assert_called_once()
        fmt, delay, gap = logger.warning.call_args.args
        self.assertIn("event_loop_recovered", fmt)
        self.assertGreaterEqual(delay, 20)
        self.assertAlmostEqual(gap - delay, 10)

    async def test_blocking_stack_rate_limit_and_recovery(self):
        samples = []
        ready = threading.Event()
        logger = Mock()

        def record(fmt, *args):
            samples.append((time.monotonic(), fmt % args))
            if len(samples) == 2:
                ready.set()

        logger.warning.side_effect = record
        with monitor_event_loop(logger, interval=.01, warn=.02, stall=.05, repeat=.08):
            self.assertTrue(ready.wait(2), "watchdog did not sample the blocked loop")
            await asyncio.sleep(.12)
        self.assertEqual(len(samples), 3)
        self.assertGreaterEqual(samples[1][0] - samples[0][0], .07)
        for _, message in samples[:2]:
            self.assertIn("event_loop_stalled", message)
            self.assertIn("in test_blocking_stack_rate_limit_and_recovery", message)
            self.assertNotIn("watchdog did not sample", message)
        self.assertIn("event_loop_recovered", samples[-1][1])
        self.assertFalse(_workers())

    async def test_server_lifespan(self):
        manager = Mock(stop=AsyncMock())
        bridge = Mock(stop=AsyncMock())
        auth = Mock(shutdown=AsyncMock())
        app = SimpleNamespace(state=SimpleNamespace())
        with patch.multiple(server, manager=manager, relay_bridge=bridge,
                            auth_flow_manager=auth, cleanup_orphan_uploads=Mock()):
            async with server.lifespan(app):
                self.assertEqual(len(_workers()), 1)
                bridge.start.assert_called_once()
                self.assertIs(app.state.relay_bridge, bridge)
        bridge.stop.assert_awaited_once()
        auth.shutdown.assert_awaited_once()
        manager.stop.assert_awaited_once()
        self.assertFalse(_workers())
