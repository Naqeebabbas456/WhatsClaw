"""Save files the user sends and describe them for the model."""
import os
import re
import time
from dataclasses import dataclass

from .compat import safe_component
from .docs import extract_text

AUDIO_MIMES = {"audio/ogg": ".ogg", "audio/opus": ".ogg", "audio/mpeg": ".mp3", "audio/mp4": ".m4a",
               "audio/aac": ".aac", "audio/amr": ".amr"}
IMAGE_MIMES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}
SUPPORTED_KINDS = ("image", "document", "audio")
UNSUPPORTED_HELP = ("I can read text, voice notes, images (JPG/PNG/WebP) and documents "
                    "(PDF, DOCX, TXT, MD, CSV...). Video and stickers aren't supported yet.")


@dataclass
class Attachment:
    path: str
    name: str
    mime: str
    kind: str  # "image" | "document" | "audio"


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
    return Attachment(path=path, name=name, mime=mime, kind=kind)


def caption_of(msg):
    return (msg.get(msg["type"]) or {}).get("caption", "") if msg["type"] != "text" else msg["text"]["body"]


def compose_prompt(text, attachments):
    """User text plus a description of each attachment (documents are inlined as text)."""
    if not attachments:
        return text
    parts = [text or "(The user sent only the attachment(s) below.)", "", "[Attachments]"]
    for i, a in enumerate(attachments, 1):
        if a.kind == "image":
            parts.append(f'{i}. Image "{a.name}" ({a.mime}) is attached.')
            continue
        body, note = extract_text(a.path)
        head = f'{i}. Document "{a.name}"' + (f" ({note})" if note else "")
        if body:
            parts += [head + ":", "<<<", body, ">>>"]
        else:
            parts.append(head + ": no text could be extracted.")
    return "\n".join(parts)
