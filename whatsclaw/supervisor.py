"""Run many agents at once: one worker thread each, isolated from one another.

* A crash restarts only that agent, after a growing delay.
* A rejected API key, a missing key, an unknown backend or a key shared with another agent
  disables only that agent, with the reason logged. Retrying could not fix those.
* All agents share one cap on simultaneous AI calls (``max_parallel``) and one speech model.
* Every log line is prefixed with the agent's name. API keys are never logged.
"""
import hashlib
import os
import sys
import threading
import time
from dataclasses import dataclass

from .config import ConfigError, agent_dir, resolve_token
from .locks import AgentLock
from .runtime import build_bot, make_transcriber
from .whatsapp import AuthError

CODEX_WARNING = ("Codex cannot disable its shell tool. It runs read-only but may be able to read files "
                 "your user can read. Use it only with your own WhatsApp account.")


@dataclass
class Status:
    state: str = "starting"   # starting | running | restarting | disabled | stopped
    detail: str = ""
    restarts: int = 0


class Supervisor:
    def __init__(self, cfg, home, names=None, build=build_bot, transcriber_factory=make_transcriber,
                 env=os.environ, backoff=(5, 300), stable_after=60, clock=time.monotonic, out=None, locks=True, lock_wait=1.0):
        self.cfg, self.home, self.build, self.env = cfg, home, build, env
        self.transcriber_factory = transcriber_factory
        self.backoff, self.stable_after, self.clock = backoff, stable_after, clock
        self.agents = [cfg.agent(n) for n in names] if names else list(cfg.agents)
        self.stop = threading.Event()
        self.status = {a.name: Status() for a in self.agents}
        self.threads = []
        self.use_locks, self.locks, self.lock_wait = locks, {}, lock_wait
        self._out = out or (lambda line: print(line, file=sys.stderr, flush=True))
        self._lock = threading.Lock()
        self.limiter = threading.BoundedSemaphore(max(1, int(cfg.defaults.get("max_parallel", 3))))

    # -- logging and status -------------------------------------------------
    def log(self, name, message):
        with self._lock:
            self._out(f"[{name}] {message}")

    def _set(self, name, state, detail="", restarts=None):
        with self._lock:
            st = self.status[name]
            st.state, st.detail = state, detail
            if restarts is not None:
                st.restarts = restarts

    def _disable(self, name, reason):
        self._set(name, "disabled", reason)
        self.log(name, f"DISABLED: {reason}")

    def snapshot(self):
        with self._lock:
            return {n: Status(s.state, s.detail, s.restarts) for n, s in self.status.items()}

    # -- start / stop ---------------------------------------------------------
    def start(self):
        """Check every key, then start a worker thread for each usable agent."""
        seen = {}
        runnable = []
        for agent in self.agents:
            try:
                token = resolve_token(agent, self.env, lambda m, n=agent.name: self.log(n, "WARNING: " + m))
            except ConfigError as e:
                self._disable(agent.name, str(e))
                continue
            digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
            if digest in seen:
                self._disable(agent.name, f"uses the same API key as agent {seen[digest]!r}. Each agent "
                                          "needs its own key; two pollers on one key keep replacing each other")
                continue
            if self.use_locks:
                lock = AgentLock(os.path.join(agent_dir(self.home, agent.name), "run.lock"))
                if not lock.acquire(wait=self.lock_wait):
                    pid = AgentLock.holder(lock.path)
                    self._disable(agent.name, "already running in another WhatsClaw process"
                                              + (f" (pid {pid})" if pid else "") + ". Two pollers on one key keep "
                                              "replacing each other, so this one stays off")
                    continue
                self.locks[agent.name] = lock
            seen[digest] = agent.name
            runnable.append(agent)
        transcriber = None
        if any(a.stt for a in runnable):
            transcriber = self.transcriber_factory(self.cfg.defaults, log=lambda m: self.log("voice", m))
        for agent in runnable:
            if agent.backend == "codex-cli":
                self.log(agent.name, "WARNING: " + CODEX_WARNING)
            t = threading.Thread(target=self._worker, args=(agent, transcriber), name=f"agent-{agent.name}", daemon=True)
            self.threads.append(t)
            t.start()
        return len(runnable)

    def shutdown(self):
        self.stop.set()

    def describe(self, current=None):
        """Text for the `!agents` chat command: every agent on this host and what it is doing."""
        lines = ["Agents on this host:"]
        for agent in self.agents:
            st = self.snapshot()[agent.name]
            extra = f", account {agent.account}" if agent.account else ""
            here = "  <- this chat" if agent.name == current else ""
            lines.append(f"- {agent.name} ({agent.backend}{extra}): {st.state}{here}")
        return "\n".join(lines)

    def wait(self, poll=0.5):
        """Block until every worker has finished (Ctrl+C asks them to stop)."""
        try:
            while any(t.is_alive() for t in self.threads):
                for t in self.threads:
                    t.join(poll)
        except KeyboardInterrupt:
            self.shutdown()
            print("\nStopping... (agents mid-request finish within a few seconds)", file=sys.stderr)
            for t in self.threads:
                t.join(1)

    def run(self):
        """Start everything and wait. Returns a process exit code."""
        started = self.start()
        if not started:
            return 1
        self.wait()
        # Every agent ended up disabled (e.g. all keys rejected): report failure to the shell.
        return 1 if all(s.state == "disabled" for s in self.snapshot().values()) else 0

    # -- one agent's worker ---------------------------------------------------
    def _worker(self, agent, transcriber):
        name = agent.name
        delay = self.backoff[0]
        restarts = 0
        while not self.stop.is_set():
            self._set(name, "starting", restarts=restarts)
            try:
                bot = self.build(agent, self.cfg.defaults, self.home, transcriber=transcriber, env=self.env,
                                 warn=lambda m: self.log(name, "WARNING: " + m),
                                 log=lambda m: self.log(name, m), limiter=self.limiter, stop=self.stop,
                                 about=lambda: self.describe(name))
            except (ConfigError, ValueError, ImportError) as e:  # settings problems: retrying can't help
                self._disable(name, str(e))
                return
            began = self.clock()
            self._set(name, "running", restarts=restarts)
            self.log(name, f"running ({agent.backend})")
            try:
                bot.run()
            except AuthError as e:
                self._disable(name, str(e))
                return
            except Exception as e:  # noqa: BLE001  (a bug or an I/O error in one agent must not stop the others)
                if self.clock() - began >= self.stable_after:
                    delay = self.backoff[0]  # it ran fine for a while: start the delay over
                restarts += 1
                self._set(name, "restarting", f"{type(e).__name__}: {e}", restarts)
                self.log(name, f"crashed ({type(e).__name__}: {e}); restarting in {delay}s")
                self.stop.wait(delay)
                delay = min(delay * 2, self.backoff[1])
                continue
            break  # bot.run() returned: asked to stop
        self._set(name, "stopped")
        if name in self.locks:
            self.locks[name].release()
