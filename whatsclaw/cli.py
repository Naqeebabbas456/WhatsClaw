"""Entry point: whatsclaw  (or python -m whatsclaw)"""
import sys

from .config import ConfigError, home_dir, load_config
from .runtime import build_bot, make_transcriber


def main():
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to a legacy code page
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    home = home_dir()
    try:
        cfg = load_config(home)
        if len(cfg.agents) != 1:
            sys.exit("This version can only run one agent. Multi-agent support is coming in the next commit.")
        agent = cfg.agents[0]
        bot = build_bot(agent, cfg.defaults, home, make_transcriber(cfg.defaults),
                        warn=lambda m: print("WARNING:", m, file=sys.stderr))
    except ConfigError as e:
        sys.exit(str(e))
    for w in cfg.warnings:
        print("WARNING:", w, file=sys.stderr)
    backend = bot.router.backend
    if backend.name == "codex-cli":
        print("WARNING: Codex cannot disable its shell tool. It runs read-only but may be able to "
              "read files your user can read. Use only with your own WhatsApp account.", file=sys.stderr)
    print(f"WhatsClaw running with backend: {backend.name} (data in {home}). Ctrl+C to stop.")
    # First ever run: no saved offset = only NEW messages. After that we resume where we
    # stopped, so messages that arrived while the program was down still get answered
    # (messages older than max_age_seconds are skipped).
    bot.run()


if __name__ == "__main__":
    main()
