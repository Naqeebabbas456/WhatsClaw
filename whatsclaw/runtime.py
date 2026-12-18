"""Build the working parts (backend, router, WhatsApp client, bot) for one configured agent."""
import importlib.util
import os
import sys
import threading

from .approvals import Audit, Broker, Gatekeeper, Policy
from .backends import make_backend
from .bot import Bot
from .config import agent_dir, resolve_token
from .prompt import build_system
from .router import Router
from .sessions import SessionStore
from .state import State
from .stt import Transcriber
from .whatsapp import AgentClient


def make_transcriber(defaults, log=None):
    """One shared speech-to-text model, loaded in the background so the first voice note isn't slow.

    Returns None when voice is switched off or faster-whisper isn't installed.
    """
    log = log or (lambda msg: print(msg, file=sys.stderr))
    if not defaults.get("stt", True):
        return None
    if not importlib.util.find_spec("faster_whisper"):
        log("Voice notes are disabled: pip install -e '.[voice]' to enable them.")
        return None
    transcriber = Transcriber(defaults.get("stt_model", "base"), language=defaults.get("stt_language"))

    def preload():
        try:
            transcriber.load()
            log("Voice model ready.")
        except Exception as e:  # noqa: BLE001
            log(f"Voice model failed to load: {e}")

    threading.Thread(target=preload, daemon=True).start()
    return transcriber


def build_bot(agent, defaults, home, transcriber=None, env=os.environ, warn=None, about=None, **bot_options):
    """`bot_options` (log, limiter, stop) are passed straight to Bot."""
    data = agent_dir(home, agent.name)
    os.makedirs(data, exist_ok=True)
    token = resolve_token(agent, env, warn)
    backend = make_backend(agent.backend, build_system(agent.system_prompt), data, model=agent.model,
                           tools=agent.tools, options=agent.options)
    if agent.tools == "none" and not backend.can_restrict_tools and warn:
        warn(f"tools = 'none' cannot be enforced by the {backend.name} backend.")
    workspaces = os.path.join(data, "workspaces")
    gate = None
    if agent.allow_stream:
        if not getattr(backend, "streaming", False) and warn:
            warn(f"allow_stream is set but the {backend.name} backend can't ask for approvals; +stream will be refused.")
        gate = Gatekeeper(Policy(agent.allow, agent.deny), Broker(timeout=agent.approval_timeout),
                          Audit(os.path.join(data, "audit.log")))
    router = Router(SessionStore(os.path.join(data, "sessions.json")), backend, workspaces, about=about,
                    stream_enabled=agent.allow_stream)
    return Bot(AgentClient(token), router, State(os.path.join(data, "state.json")),
               os.path.join(workspaces, "_incoming"), max_age=int(defaults.get("max_age_seconds", 900)),
               transcriber=transcriber if agent.stt else None, gate=gate, **bot_options)
