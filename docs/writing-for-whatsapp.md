# Replies that read well on WhatsApp

[← Back to the README](../README.md#documentation)

WhatsApp draws only its own styling (`*bold*`, `_italic_`, `~strike~`, `` `code` ``, `- ` lists, `> ` quotes), not Markdown,
and an agent cannot send buttons, lists or polls. WhatsClaw works around both:

- **Every agent is told how to write for WhatsApp:** the answer in the first line, short paragraphs, plain words in the
  user's own language, a small real-life story when asked to explain something, and, when it needs an answer, one
  question at the end with numbered choices ("Reply 1, 2 or 3") and a recommendation. People can answer with a voice note too.
  A custom `system_prompt` replaces only the voice; the formatting rules always stay.
- **A safety net fixes Markdown that slips through:** headings become bold lines, `**bold**` becomes `*bold*`, tables become
  lists, links become `text (url)`, and code is never touched. Saved files are never changed, only chat text.
- **Long replies are cut between paragraphs,** not in the middle of a word, and a code block that has to be cut is closed and reopened.
- **Approval requests show the command in a code block,** so `ls *.py` is shown exactly as written.

The same rules are written up as a portable skill in [`skills/whatsapp-writing`](../skills/whatsapp-writing/SKILL.md)
(`SKILL.md` plus a reference with the exact syntax and API limits). To use it in Claude Code, copy the folder:

```
mkdir -p ~/.claude/skills && cp -r skills/whatsapp-writing ~/.claude/skills/        # macOS and Linux
xcopy /E /I skills\whatsapp-writing "%USERPROFILE%\.claude\skills\whatsapp-writing"   # Windows (cmd)
```

Chat sessions run with tools off, so they cannot load a skill. That is why the same rules are built into the prompt in `whatsclaw/style.py`.
