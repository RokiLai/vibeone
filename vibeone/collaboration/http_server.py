"""Opt-in loopback listener with no signal handlers or proxy trust."""
import asyncio
import logging
import os
import re
import socket
import time
from contextlib import asynccontextmanager, nullcontext

import uvicorn

from ..config import is_codex_profile, is_muse_profile
from .binding import SessionBinding
from .api import Dispatcher, build_app

logger = logging.getLogger(__name__)


class LocalServer(uvicorn.Server):
    def capture_signals(self):
        return nullcontext()

    def install_signal_handlers(self):
        # Older uvicorn releases use this hook instead of capture_signals.
        pass


class HubServer:
    """Shared loopback HTTP server serving multiple concurrent parent sessions."""

    def __init__(self, app, port=8776):
        self.app = app
        self.requested_port = port
        self.port = None
        self._sock = None
        self._server = None
        self._runner = None

    async def start(self):
        if self._runner is not None:
            return self.port
        sock = socket.socket()
        try:
            sock.bind(("127.0.0.1", self.requested_port))
            sock.listen()
        except OSError:
            sock.close()
            logger.warning("Local delegation hub disabled: cannot bind port %s", self.requested_port)
            return None
        server = LocalServer(uvicorn.Config(
            self.app, lifespan="off", log_config=None, access_log=False, proxy_headers=False,
            ws="none", timeout_graceful_shutdown=3,
        ))
        runner = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if runner.done():
                    await runner
                    raise RuntimeError("Delegation hub failed to start")
                await asyncio.sleep(0.01)
        except Exception:
            sock.close()
            raise
        self._sock = sock
        self._server = server
        self._runner = runner
        self.port = sock.getsockname()[1]
        return self.port

    async def stop(self):
        if self._runner is None:
            return
        server, runner, sock = self._server, self._runner, self._sock
        self._server = self._runner = self._sock = None
        self.port = None
        server.should_exit = True
        try:
            await runner
        finally:
            sock.close()


@asynccontextmanager
async def listener(pool, env=os.environ, *, control=None):
    parent_id = env.get("VIBEONE_DELEGATION_SESSION")
    if not parent_id:
        yield None
        return
    parent = pool.store.get_session(parent_id)
    skill = env.get("VIBEONE_DELEGATION_SKILL") == "1"
    digest = env.get("VIBEONE_DELEGATION_SHA256", "")
    allowed = {name.strip() for name in env.get("VIBEONE_DELEGATION_AGENTS", "").split(",")} - {""}
    try:
        port = int(env.get("VIBEONE_DELEGATION_PORT", "8776"))
        expires = int(env.get("VIBEONE_DELEGATION_EXPIRES", "0"))
        if (not parent or not allowed or (skill and is_muse_profile(parent["profile"]))
                or (not digest and not skill) or (digest and not re.fullmatch("[0-9a-f]{64}", digest))
                or not 0 < expires - time.time() <= 86400 or not 0 <= port <= 65535):
            raise ValueError
    except ValueError:
        logger.warning("Local delegation disabled: invalid or expired settings")
        yield None
        return
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", port))
            sock.listen()
        except OSError:
            logger.warning("Local delegation disabled: cannot bind port %s", port)
            yield None
            return
        dispatcher = Dispatcher(pool, parent, allowed)
        dispatcher.expires = expires
        manager = None
        if skill and not dispatcher.tasks.is_child():
            try:
                manager = pool.get_manager(parent["profile"])
            except ValueError:
                await dispatcher.close()
                logger.warning("Local delegation disabled: parent account unavailable")
                yield None
                return
            manager._delegation_binding = SessionBinding(
                dispatcher, sock.getsockname()[1], expires, acp=not is_codex_profile(parent["profile"])
            )
        app = build_app(dispatcher, digest, expires, manager)
        server = LocalServer(uvicorn.Config(
            app, lifespan="off", log_config=None, access_log=False, proxy_headers=False,
            ws="none", timeout_graceful_shutdown=3,
        ))
        runner = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if runner.done():
                    await runner
                    raise RuntimeError("Delegation listener failed to start")
                await asyncio.sleep(0.01)
            if control:
                control.dispatcher = dispatcher
                control.manager = manager
            yield sock.getsockname()[1]
        finally:
            if control:
                control.dispatcher = control.manager = None
            if manager is not None:
                del manager._delegation_binding
            server.should_exit = True
            try:
                await runner
            finally:
                await dispatcher.close()
