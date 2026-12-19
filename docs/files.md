# Files: what you can send and what you get back

[← Back to the README](../README.md#documentation)

Send a file in WhatsApp with a caption saying what to do (`@cv rewrite my summary`), or send it first and say it
next. WhatsClaw works out what the file **really is from its content**, so a renamed file or one with no extension
still works. `whatsclaw help files` prints this table in the terminal.

| You send | What happens |
|---|---|
| PDF | Text is read. A **scanned** PDF is read with OCR if `tesseract` and `pdftoppm` are installed (`WHATSCLAW_OCR_LANG`, default `eng`, picks the language); otherwise you are told it looks like a scan. Password-protected PDFs are refused with a clear message. |
| Word (DOCX), OpenDocument text (ODT) | Read. DOCX can be edited and returned with its layout kept. |
| Excel (XLSX), OpenDocument sheet (ODS), CSV, TSV | Read as rows `r1, r2...` with columns `A, B, C...`; hidden sheets are marked; a formula that was never calculated is shown as the formula. XLSX can be edited and returned. |
| PowerPoint (PPTX), OpenDocument slides (ODP) | Read slide by slide, with speaker notes. PPTX can be edited and returned. |
| RTF, HTML, EPUB, e-mail (EML), text, code, JSON, XML | Read as text (scripts and styles in HTML are dropped). |
| ZIP | The file list is shown and the text files inside are read. **Nothing is unpacked to disk or run**; zip bombs, too many entries, unsafe names and password-protected archives are refused. |
| Old DOC, XLS, PPT | Read if [LibreOffice](https://www.libreoffice.org/) is installed (WhatsClaw finds `soffice` on the PATH, in the macOS app, or in Program Files). Otherwise you are asked to send DOCX, XLSX, PPTX or PDF. |
| Images (JPG, PNG, WebP) | Looked at by agents that can see images. |
| Anything else | Saved, and the agent is told the name and where it is, so it never silently disappears. |

A document longer than 60,000 characters is cut in the prompt, but its **full text is saved next to the file** and
the agent is told where, so an agent that can read files still gets all of it.

**Editing and creating.** The agent edits a file you sent by cell, paragraph or slide number and WhatsClaw returns
`name-updated.docx`, `.xlsx` or `.pptx`:
- DOCX: `replace`, `insert_after`, `delete` on `[n]` paragraphs, formatting of the first run is kept.
- XLSX: `set`, `formula`, `append_row`, `add_sheet`, `delete_row`. Saving with openpyxl drops **charts, images, pivot
  tables and macros**; the reply says so when the original had them. `delete_row` does not rewrite formulas that
  pointed at the moved rows.
- PPTX: `replace`, `add_slide`, `delete_slide`; the first run's formatting of each paragraph is kept.
- **You get back the format you sent.** New files are built from Markdown (tables or CSV for sheets, `## Slide title`
  and `- bullets` for slides) in any of these formats:

  | Format | How it is made |
  |---|---|
  | DOCX, XLSX, PPTX, RTF, ODT, **PDF**, MD, TXT, CSV, JSON, XML, HTML | Directly on your computer, no extra software |
  | DOC, XLS, PPT, ODS, ODP | A DOCX, XLSX or PPTX is built first and converted with LibreOffice. Without LibreOffice you get that DOCX, XLSX or PPTX and a note saying why |

  **PDFs are written by WhatsClaw itself** (fpdf2 with bundled Noto fonts, SIL Open Font License), so a PDF reply
  works on any computer. Latin, Greek and Cyrillic text uses Noto Sans, and Arabic, Urdu and Persian use Noto
  Naskh with right-to-left shaping (`uharfbuzz`, installed with WhatsClaw). Not covered by the bundled fonts:
  Chinese, Japanese, Korean, Hebrew, Devanagari and emoji. They appear as empty boxes, so ask for DOCX in that case.
  If the built-in writer ever fails, LibreOffice is tried next, and then you get a DOCX and a note.

  A PDF you send cannot be edited in place. WhatsClaw reads its text, applies your changes and **rebuilds** it as a
  new PDF: the wording is right, but the original layout, fonts and images are not kept. Other files come back in the
  same format. Not supported as output: EPUB, ZIP and other formats (the agent can still send them if it saved them in
  `outbox/`, see below).
- **A file already on your computer.** Two states, per agent:

  | | You type `!send PATH` or `!send NAME` | You ask in plain words ("send me my CV") |
  |---|---|---|
  | **Default** (no switch) | works for files in `send_roots` (default `~/Desktop`, `~/Documents`, `~/Downloads`) | the agent can't send computer files; its reply says how |
  | **`whatsclaw allow-send` on** | works from any folder | **the agent sends the file itself**, so you never type `!send` |

  `PATH` is a full path (a path from your home folder like `Desktop/bd cv/CV.pdf` also works; quotes and `\ ` for
  spaces are fine). `NAME` is just a file name, such as `!send CV.pdf`: it is looked up, any letter case, in the allowed
  folders (and in your home folder when the switch is on), four levels deep and for about three seconds at most.
  One match is sent. Several matches give a numbered list, and `!send 2` picks one (the list lasts 10 minutes). The
  agent can use a name the same way. WhatsClaw uploads the file itself: nothing is copied, and no approval is involved,
  so it works the same in every mode. Change the default folders with `send_roots = [...]` in `config.toml` (an empty
  list turns the default `!send` off until you run `whatsclaw allow-send`). Every send or refusal is written to that
  agent's `audit.log`. Never sent, in any state, whatever is typed: `.ssh`, `.aws`, `.gnupg` and `.kube` folders, `.env`
  files, private keys, `.netrc`, `.git-credentials`, and WhatsClaw's own folder (a best-effort list, not a complete
  one). Up to 16 MB per file. Turn the switch off with `whatsclaw disallow-send`; a bare `!send` tells you the state.

  **Trade-offs.** Anyone who can message the agent (for example someone holding your unlocked phone) can pull files
  from the allowed folders even in the default state, and from anywhere once you run `allow-send`. Agent chats aren't
  end-to-end encrypted. With the switch on, an agent tricked by a document or web page could also send a file, so keep
  it off when you don't need it. Set `send_roots = []` if you don't want any `!send` without the switch.

  **How an agent is kept from switching this on for itself** (the same layers protect dangerous mode):
  1. `whatsclaw allow-send` refuses unless it runs at a real terminal, without the marker every agent process
     carries, and (macOS and Linux) *not as a descendant of the running `whatsclaw run`*, which is where every agent
     command comes from, even one that removed the marker or faked a terminal. Run it in a separate terminal window.
  2. It needs a code typed back, and the unlock is stored with a signature made from `guard.key`, so editing
     `settings.json` or `config.toml` by hand unlocks nothing. A hand-edited flag is ignored, written to the
     agent's `audit.log` once, shown as a warning, and flagged by `whatsclaw doctor`.
  3. Agents can't run the `whatsclaw` program at all, in any spelling, or read or edit `guard.key`, `settings.json`,
     `config.toml` or the audit log (approval mode checks every command; auto and dangerous mode pass Claude deny
     rules). Turning sending on or off is written to the audit log.
  This is a barrier, not a sandbox: an agent in dangerous mode runs as your user, and a determined one with shell
  access could still find a way around pattern checks. If that matters, run the agents under a separate operating
  system user or in a VM, so they can't read `guard.key` at all.
- **Any file the agent saved** in its `outbox/` folder (it needs a mode that can write files) is sent with
  `<send file="outbox/NAME"/>`: up to 16 MB, the file must really be inside `outbox/` (symlinks and `../` are refused).
- Up to 5 files per reply, sent a couple of seconds apart (WhatsApp allows 12 sends a minute).

**Safety.** Files are only read, never run: macros, scripts and links are text. Text that starts with `=`, `+`, `-`
or `@` is stored as text in generated XLSX and CSV files, so a cell cannot become a live formula when somebody opens
it (a formula needs an explicit `formula` edit). A document can still contain text that tries to instruct the agent,
so do not send files from people you do not trust to a `+auto` or `+danger` session.

**Clean-up.** Files you send and files made for you are deleted after `keep_files_days` (default 30; `0` keeps them
forever), checked every few hours. Set it for everyone under `[defaults]` or per agent:
```toml
[defaults]
keep_files_days = 14
```
`whatsclaw doctor` shows which readers and converters this computer has.
