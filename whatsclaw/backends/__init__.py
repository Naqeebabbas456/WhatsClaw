"""Backend registry: built-in backends plus any installed as plugins.

A third-party package can add a backend without touching WhatsClaw by declaring an entry point::

    [project.entry-points."whatsclaw.backends"]
    mybackend = "my_package.module:MyBackend"

The target is a Backend subclass (or a callable with the same constructor signature).
"""
import importlib

from .base import Backend, BackendError

GROUP = "whatsclaw.backends"
BUILTIN = {
    "claude-cli": "whatsclaw.backends.claude_cli:ClaudeCLIBackend",
    "anthropic-api": "whatsclaw.backends.anthropic_api:AnthropicAPIBackend",
    "codex-cli": "whatsclaw.backends.codex_cli:CodexCLIBackend",
    "command": "whatsclaw.backends.command:CommandBackend",
}
NAMES = tuple(BUILTIN)


def _plugins():
    from importlib import metadata

    eps = metadata.entry_points()
    found = eps.select(group=GROUP) if hasattr(eps, "select") else eps.get(GROUP, [])
    return {ep.name: ep for ep in found}


def available():
    """Names of all backends: built-in first, then installed plugins."""
    return list(BUILTIN) + sorted(n for n in _plugins() if n not in BUILTIN)


def load_class(name):
    if name in BUILTIN:
        module, _, attr = BUILTIN[name].partition(":")
        return getattr(importlib.import_module(module), attr)
    plugins = _plugins()
    if name in plugins:
        return plugins[name].load()
    raise ValueError(f"unknown backend {name!r}; choose one of: {', '.join(available())}")


def make_backend(name, system, workdir, model=None, tools="read", options=None):
    cls = load_class(name)
    try:
        backend = cls(system=system, cwd=workdir, model=model, tools=tools, **(options or {}))
    except TypeError as e:  # an unknown or misspelled setting in the agent's config
        raise ValueError(f"backend {name!r} rejected its settings: {e}") from None
    if not getattr(backend, "name", None) or backend.name == "base":
        backend.name = name
    return backend


__all__ = ["Backend", "BackendError", "make_backend", "available", "load_class", "NAMES", "BUILTIN"]
