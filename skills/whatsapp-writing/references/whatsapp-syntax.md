# WhatsApp syntax, limits and what is not possible

Read this when you need the exact rule behind something in `SKILL.md`.

## Text styling (WhatsApp Help Center, "How to format your messages")

| Style | Type | Notes |
|---|---|---|
| Bold | `*text*` | one asterisk each side |
| Italic | `_text_` | |
| Strikethrough | `~text~` | |
| Monospace block | three backticks on each side | |
| Inline code | one backtick on each side | |
| Bulleted list | `- text` or `* text` | a space after the marker, one item per line |
| Numbered list | `1. text` | number, period, space |
| Quote | `> text` | angle bracket and a space |

The page says there is no option to turn formatting off. It does not say whether styles can be nested or combined, how line breaks behave inside a quote, or what happens to headings, tables, links or `**double asterisks**`. It adds one note: "New text formatting is only available on Web and Mac desktop." It does not say which formatting that means. Treat the older styles (bold, italic, strike, monospace) as safe everywhere, and write lists and quotes so they still read well if the symbols show unstyled.

## Markdown that WhatsApp does not draw, and what to write instead

| Markdown | Write instead |
|---|---|
| `# Heading` | `*Heading*` on its own line |
| `**bold**`, `__bold__` | `*bold*` |
| `~~strike~~` | `~strike~` |
| `[text](https://x.io)` | `text (https://x.io)` or just the URL |
| `![alt](url)` | the URL |
| Table | a bullet list, one bullet per row |
| `---` line | a blank line |
| `- [ ]` task | `- ` plus a symbol such as a white square or a check mark |
| Code fence with a language (```` ```python ````) | plain ```` ``` ```` (a language name would show as text) |

WhatsClaw applies these changes automatically in `whatsclaw/style.py` (`to_whatsapp`) as a safety net, but write the right form first.

## What a WhatsApp agent can send (WhatsApp Agent Platform Developer Manual, August 2026)

- Message types an agent can send: text, image, audio, video, document (the manual also describes a sticker object). Nothing else.
- **No buttons, lists, polls or other interactive messages.** Reactions are receive-only: an agent can see a user's reaction but cannot send one.
- Text: 4096 characters at most. Media captions: 1024. A caption works on image, video and document.
- A reply can quote an earlier message by passing its message id.
- Limits per agent: 12 sends per minute, 15 polls per minute.
- Documents, video, audio and other files: 16 MB at most. Images: 5 MB.
- A typing indicator can be shown while you work, and messages can be marked read.

Because there are no buttons, "options" means numbered choices in the text, a yes or no, or a voice note answer.

## Privacy

WhatsApp's help page for third-party agents says these chats are not end to end encrypted, because a Meta service handles the messages for the agent. Your personal chats still are. The agent reads only what is shared with it in its own chat. Do not ask for passwords, API keys or card numbers, and do not repeat them back.

## Sources

- WhatsApp Help Center: How to format your messages (faq.whatsapp.com, article 26000002)
- WhatsApp Agent Platform Developer Manual (whatsapp.com/developer): types, limits, rates
- WhatsApp Help Center: third-party AI agents (faq.whatsapp.com, entry point 3p-agent-learn-more): encryption and what the agent can see
- WhatsApp announcement of lists, quotes and inline code, February 2024 (TechCrunch, MacRumors)
