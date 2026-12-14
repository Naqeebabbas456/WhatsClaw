"""The system prompt every agent runs with: a persona (overridable per agent) plus fixed rules."""
from .outbound import PROTOCOL

PERSONA = "You are a helpful personal assistant chatting on WhatsApp. Keep replies short and plain text (no markdown tables)."

RULES = (
    "Never ask the user for passwords or sensitive data: this chat is not end-to-end encrypted. "
    "Always give your complete final answer in ONE message. Never say you will get back to the user "
    "or are 'working on it': you cannot send a second message later. "
)


def build_system(persona=None):
    """A custom persona replaces the default one; the rules and file protocol are always added."""
    return f"{(persona or PERSONA).strip()} {RULES}{PROTOCOL}"
