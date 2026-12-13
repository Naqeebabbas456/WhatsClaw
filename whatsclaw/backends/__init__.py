from .base import Backend, BackendError

NAMES = ("claude-cli", "anthropic-api", "codex-cli")


def make_backend(name, system, workdir, model=None):
    """`model` is the model id for the API/Codex backends; claude-cli ignores it."""
    if name == "claude-cli":
        from .claude_cli import ClaudeCLIBackend
        return ClaudeCLIBackend(system, cwd=workdir)
    if name == "anthropic-api":
        from .anthropic_api import AnthropicAPIBackend
        return AnthropicAPIBackend(system, model=model or "claude-sonnet-5-5")
    if name == "codex-cli":
        from .codex_cli import CodexCLIBackend
        return CodexCLIBackend(system, cwd=workdir, model=model)
    raise ValueError(f"unknown backend {name!r}; choose one of: {', '.join(NAMES)}")


__all__ = ["Backend", "BackendError", "make_backend", "NAMES"]
