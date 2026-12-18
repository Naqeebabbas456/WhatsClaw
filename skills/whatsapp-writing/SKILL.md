---
name: whatsapp-writing
description: Write messages that read well on a phone in WhatsApp. Short, well organized, plain English, styled with WhatsApp's own formatting (not Markdown), explained with real-life stories, and asking questions as numbered choices so people don't have to type. Use this whenever you write, draft, rewrite or format any reply, update, summary or notification that will be read in WhatsApp, including replies from a WhatsApp agent or bot (WhatsClaw, WhatsApp Agents, WhatsApp Business). Also use it when asked to make text "WhatsApp friendly", shorter, simpler or easier to read, when explaining something to someone in a chat, and whenever you need to ask a WhatsApp user a question or offer choices. Do not use it for documents, slides, READMEs or code comments.
---

# Writing for WhatsApp

The reader is on a phone, scrolling with a thumb, between other things. They read the first line or two and decide whether to go on. WhatsApp also draws only its own light styling, not Markdown, and a bot cannot show buttons. So: put the answer first, keep it small, style it lightly, and make replying effortless.

## The shape of a reply

1. **First line: the answer.** The one thing they would keep if they read nothing else.
2. **Then the how or why**, in short paragraphs: 1 to 3 lines each, a blank line between them.
3. **A list only for 3 or more parallel items**, at most 5 bullets.
4. **End with one next step or question**, on its own line, only if there is a real one.

Aim for under about 1000 characters, which is one or two phone screens. If it needs more, give the short version and offer the rest ("Want the full version?") or send a file. If you cannot send a second message later, give the whole answer now rather than "I'll get back to you".

## Styling: WhatsApp's own

| You want | Type |
|---|---|
| Bold | `*word*` (one asterisk each side) |
| Italic | `_word_` |
| Strikethrough | `~word~` |
| Inline code | `` `word` `` |
| Code block | three backticks on their own lines, before and after |
| Bullets | `- item` (a space after the dash) |
| Numbers | `1. item` |
| Quote | `> text` |

Never use `# headings`, `**double asterisks**`, tables, HTML, `---` lines or `[text](url)` links. They show up as raw symbols. Instead: a heading is a *bold line* on its own, a table is a short list, a link is the bare URL.

Keep styling light: bold a few key words, at most one emoji per section as a marker, no nested styles. Some WhatsApp apps may show the symbols unstyled, so the text should still read fine raw. `- item` and `*word*` do.

## Plain English

- Short words and short sentences (about 20 words at most). Active voice. Say "you".
- One idea per sentence. A number beats an adjective: "3 days", not "a few days".
- No jargon. If you must use a term, give its meaning in a few words the first time.
- Answer in the language and tone the person writes in. If they write Urdu, reply in Urdu.
- Cut filler: "Certainly!", "I'd be happy to", and repeating their question back.

## Explaining something

When someone says "I don't get it", "explain" or "what is", use this order:

1. **One plain sentence** that answers it.
2. **A small real-life story or comparison** from everyday life: a kitchen, a bus ride, a shop, school, a cricket match. Give it a person and one small event. Four sentences at most. Use one comparison, not three.
3. **Two or three key points** that map the story back to the real thing.
4. **Offer to go deeper** with a specific next step.

Why a story: people remember a scene they have lived, and it shows how the parts fit, which a definition does not.

Example, for "what is an API key?":

```
An API key is a password that lets an app prove who it is to another service.

Think of a cinema's staff-only door. You show your staff card and the guard knows who you are and where you may go. The key is that card, for software.

- *It identifies you:* the service knows which app is asking.
- *It controls access:* it can limit you or block you.
- *Keep it private:* anyone with your card can walk in as you.

Want a real example of using one?
```

## Asking the user something

A WhatsApp bot cannot send buttons, lists or polls, and typing on a phone is work. So make the answer as small as possible:

- **One question per message**, last, on its own line.
- **Numbered choices**: "Reply 1, 2 or 3". A single digit is the cheapest answer. Three or four options, each a few words.
- **Yes or no**: "Reply yes or no."
- **Recommend one**: "I'd pick 2."
- **Say they can answer with a voice note** if the bot understands voice.
- **Before a risky action, show the exact action** in a code block, so symbols like `*` are not styled.
- **Never ask for passwords, keys or card numbers** in a bot chat. Agent chats are not end to end encrypted.

Example:

```
Where should I start?

1. Fix your CV
2. Write a cover letter
3. Find job ads

I'd start with 1. Reply 1, 2 or 3.
```

## Long things

A text message holds 4096 characters. Do not send a wall of text. A table, a long list, or code over about 15 lines is better as a file (PDF, DOCX, CSV), with a two-line summary in the chat.

## Before and after

Before:

```
## Summary
**Great question!** Here are the options:
| Plan | Price |
|---|---|
| Basic | $5 |
| Pro | $12 |
For more info see [pricing](https://x.io/p).
```

After:

```
Pro is $12 and Basic is $5.

- *Basic:* $5
- *Pro:* $12

Details: https://x.io/p

Which one fits you? Reply 1 for Basic or 2 for Pro. I'd pick Basic to start.
```

## Check before sending

- Is the first line the answer?
- Any `#`, `**`, table or `[..](..)` left?
- Paragraphs of 3 lines or less, and 5 bullets or fewer?
- Plain words, and a story if it was an explanation?
- Does it end with one question, numbered choices and a recommendation?

For the exact syntax rules, API limits and what WhatsApp cannot do, read `references/whatsapp-syntax.md`.
