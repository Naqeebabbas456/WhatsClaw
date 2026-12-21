"""Save files the user sends and describe them for the model."""
import os
import re
import time
from dataclasses import dataclass

from .compat import safe_component
from .docs import MAX_CHARS, extract_full

AUDIO_MIMES = {"audio/ogg": ".ogg", "audio/opus": ".ogg", "audio/mpeg": ".mp3", "audio/mp4": ".m4a",
               "audio/aac": ".aac", "audio/amr": ".amr"}
IMAGE_MIMES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}
SUPPORTED_KINDS = ("image", "document", "audio")
UNSUPPORTED_HELP = ("I can read text, voice notes, images (JPG/PNG/WebP) and files: PDF, Word, Excel, PowerPoint, "
                    "OpenDocument, RTF, HTML, EPUB, ZIP, text and code. Video, stickers and locations aren't supported yet.")


@dataclass
class Attachment:
    path: str
    name: str
    mime: str
    kind: str  # "image" | "document" | "audio"
    media_id: str = ""  # WhatsApp's id for the file, so a session delete can remove it there too


def safe_name(name, fallback):
    name = re.split(r"[\\/]", name or "")[-1] or fallback  # both separators: senders may use either
    return safe_component(re.sub(r"[^A-Za-z0-9._ -]", "_", name)[:80], fallback)


def save_inbound(client, msg, folder):
    """Download the media of an image/document message into `folder`. Returns an Attachment."""
    kind = msg["type"]
    payload = msg[kind]
    data, mime = client.download_media(payload["id"])
    mime = payload.get("mime_type") or mime or "application/octet-stream"
    fallback = f"{kind}-{int(time.time())}" + {**IMAGE_MIMES, **AUDIO_MIMES}.get(mime, "")
    name = safe_name(payload.get("filename"), fallback)
    if kind == "image" and not os.path.splitext(name)[1]:
        name += IMAGE_MIMES.get(mime, ".jpg")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{int(time.time())}-{name}")
    with open(path, "wb") as f:
        f.write(data)
    return Attachment(path=path, name=name, mime=mime, kind=kind, media_id=str(payload.get("id") or ""))


def caption_of(msg):
    return (msg.get(msg["type"]) or {}).get("caption", "") if msg["type"] != "text" else msg["text"]["body"]


def session_path(a):
    """The file's path as the agent sees it, relative to its session folder (e.g. inbox/123-cv.pdf)."""
    return f"{os.path.basename(os.path.dirname(a.path))}/{os.path.basename(a.path)}"


def compose_prompt(text, attachments):
    """User text plus a description of each attachment (documents are inlined as text).

    A document longer than MAX_CHARS is cut in the prompt but its full text is saved next to it, so an
    agent that can read files still gets all of it. A file nothing could read is described, never dropped.
    """
    if not attachments:
        return text
    parts = [text or "(The user sent only the attachment(s) below.)", "", "[Attachments]"]
    for i, a in enumerate(attachments, 1):
        if a.kind == "image":
            parts.append(f'{i}. Image "{a.name}" ({a.mime}) is attached.')
            continue
        body, note = extract_full(a.path, a.name, a.mime)
        notes = [note] if note else []
        if len(body) > MAX_CHARS:
            side = a.path + ".txt"
            try:
                with open(side, "w", encoding="utf-8") as f:
                    f.write(body)
                notes.append(f"only the first {MAX_CHARS} of {len(body)} characters are shown; the full text "
                             f"is saved at {session_path(a)}.txt, which you can open with your file-reading tool")
            except OSError:
                notes.append(f"truncated to the first {MAX_CHARS} of {len(body)} characters")
            body = body[:MAX_CHARS]
        head = f'{i}. Document "{a.name}"' + (f" ({'; '.join(notes)})" if notes and body else "")
        if body:
            parts += [head + ":", "<<<", body, ">>>"]
        else:
            why = note or "no text could be extracted"
            parts.append(f'{head}: could not be read as text: {why}. The original file is saved at '
                         f"{session_path(a)}; if you can open files, look at it there, otherwise tell the user "
                         "plainly that you could not read it.")
    return "\n".join(parts)
