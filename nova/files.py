# Copyright 2026 Chajns777
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Turns anything you drop on Nova into something she can read.

text/code/markdown/json/log/html -> text          pdf (+scanned via PyMuPDF)  -> text / page images
docx, xlsx, csv                  -> text          images                     -> resized for the vision model
audio (optional faster-whisper)  -> transcript    video (optional opencv)    -> a few key frames
zip                              -> file listing
"""

import csv
import os
import re
import time
import uuid
import zipfile

from .config import UPLOAD_DIR
from .memory import tokens

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac", ".wma"}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
TEXT_EXT = {".txt", ".md", ".markdown", ".log", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".cfg",
            ".xml", ".html", ".htm", ".css", ".scss", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".vue", ".py",
            ".pyw", ".java", ".c", ".h", ".cpp", ".hpp", ".cs", ".go", ".rs", ".rb", ".php", ".sh", ".bat",
            ".ps1", ".sql", ".lua", ".kt", ".swift", ".r", ".tex", ".rtf", ".env", ".gitignore", ".srt", ".vtt"}
KNOWN_EXT = (
    IMAGE_EXT
    | AUDIO_EXT
    | VIDEO_EXT
    | TEXT_EXT
    | {".pdf", ".docx", ".xlsx", ".xlsm", ".csv", ".tsv", ".zip"}
)
_CANONICAL_EXT = {ext: ext for ext in KNOWN_EXT}

MAX_STORE_CHARS = 2_000_000
MAX_UPLOAD_BYTES = 2048 * 1024 * 1024
MAX_PDF_OBJECTS = 10_000
MAX_PDF_PAGE_CHARS = 100_000
MAX_ZIP_ENTRIES = 1000
MAX_UNCOMPRESSED_BYTES = 250 * 1024 * 1024
MAX_COMPRESSION_RATIO = 100


def kind_of(name: str) -> str:
    ext = os.path.splitext(name.lower())[1]
    if ext in IMAGE_EXT:
        return "image"
    if ext in AUDIO_EXT:
        return "audio"
    if ext in VIDEO_EXT:
        return "video"
    if ext == ".pdf":
        return "pdf"
    if ext == ".docx":
        return "docx"
    if ext in (".xlsx", ".xlsm"):
        return "spreadsheet"
    if ext in (".csv", ".tsv"):
        return "table"
    if ext in (".zip",):
        return "archive"
    if ext in TEXT_EXT or ext == "":
        return "text"
    return "other"


def safe_name(name: str) -> str:
    name = os.path.basename(name or "file").strip() or "file"
    return re.sub(r"[^\w.\- ()]", "_", name)[:120]


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def _upload_root_prefix() -> tuple[str, str]:
    root = os.path.realpath(UPLOAD_DIR)
    prefix = root if root.endswith(os.sep) else root + os.sep
    return root, prefix


def _assert_within_upload_dir(path: str) -> str:
    if os.path.islink(path):
        raise ValueError("Symbolic links are not permitted.")
    root, root_prefix = _upload_root_prefix()
    candidate = os.path.realpath(path)
    if not candidate.startswith(root_prefix):
        raise ValueError("File path is outside the uploads directory.")
    try:
        if os.path.commonpath((root, candidate)) != root:
            raise ValueError("File path is outside the uploads directory.")
    except ValueError:
        raise ValueError("File path is outside the uploads directory.")
    return candidate


def _restrict_file_perms(path: str) -> None:
    if os.path.islink(path):
        raise ValueError("Symbolic links are not permitted.")
    root, root_prefix = _upload_root_prefix()
    safe_path = os.path.realpath(path)
    if not safe_path.startswith(root_prefix):
        raise ValueError("File path is outside the uploads directory.")
    if os.path.commonpath((root, safe_path)) != root:
        raise ValueError("File path is outside the uploads directory.")
    try:
        os.chmod(safe_path, 0o600)
    except OSError:
        pass


def _write_private_bytes(path: str, payload: bytes) -> None:
    if os.path.islink(path):
        raise ValueError("Symbolic links are not permitted.")
    root, root_prefix = _upload_root_prefix()
    safe_path = os.path.realpath(path)
    if not safe_path.startswith(root_prefix):
        raise ValueError("File path is outside the uploads directory.")
    if os.path.commonpath((root, safe_path)) != root:
        raise ValueError("File path is outside the uploads directory.")

    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(safe_path, flags, 0o600)
    with os.fdopen(fd, "wb") as f:
        if hasattr(os, "fchmod"):
            try:
                os.fchmod(f.fileno(), 0o600)
            except OSError:
                pass
        f.write(payload)
    if not hasattr(os, "fchmod"):
        _restrict_file_perms(safe_path)


def _read_text(path: str) -> str:
    filename = os.path.basename(os.fspath(path))
    if not re.fullmatch(r"[0-9a-f]{32}[\w.\- ()]{0,40}", filename):
        raise ValueError("Invalid upload filename.")
    root, root_prefix = _upload_root_prefix()
    safe_path = os.path.join(root, filename)
    if os.path.islink(safe_path):
        raise ValueError("Symbolic links are not permitted.")
    resolved = os.path.realpath(safe_path)
    if not resolved.startswith(root_prefix):
        raise ValueError("File is outside the uploads directory.")
    if os.path.commonpath((root, resolved)) != root:
        raise ValueError("File is outside the uploads directory.")
    if not os.path.isfile(resolved):
        raise ValueError("Upload is not a regular file.")
    with open(resolved, "rb") as f:
        raw = f.read(MAX_STORE_CHARS * 2)
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return raw.decode(enc)[:MAX_STORE_CHARS]
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")[:MAX_STORE_CHARS]


def _read_html(path: str) -> str:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(_read_text(path), "html.parser")
    for t in soup(["script", "style"]):
        t.decompose()
    return re.sub(r"\n{3,}", "\n\n", soup.get_text("\n", strip=True))


def _check_pdf_bomb(reader) -> None:
    xref = getattr(reader, "xref", {}) or {}
    xref_count = sum(len(table) for table in xref.values())
    if xref_count > MAX_PDF_OBJECTS:
        raise ValueError("PDF contains too many internal objects.")
    checked = 0
    for table in xref.values():
        for objnum in table.keys():
            checked += 1
            if checked > MAX_PDF_OBJECTS:
                raise ValueError("PDF contains too many internal objects.")
            try:
                obj = reader.get_object(objnum)
            except Exception:
                continue
            if isinstance(obj, dict) and "/Filter" in obj:
                flt = obj["/Filter"]
                if isinstance(flt, list) and len(flt) > 2:
                    raise ValueError("PDF uses deeply nested compression filters.")


def _read_pdf(path: str, out_stem: str):
    if os.path.islink(path):
        raise ValueError("Symbolic links are not permitted.")
    root, root_prefix = _upload_root_prefix()
    safe_path = os.path.realpath(path)
    if not safe_path.startswith(root_prefix):
        raise ValueError("File path is outside the uploads directory.")
    if os.path.commonpath((root, safe_path)) != root:
        raise ValueError("File path is outside the uploads directory.")
    if not os.path.isfile(safe_path):
        raise ValueError("Upload is not a regular file.")

    text, pages, images, note = "", 0, [], ""
    try:
        from pypdf import PdfReader
        file_size = os.path.getsize(safe_path)
        reader = PdfReader(safe_path)
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:
                return "", [], "This PDF is password-protected."
        _check_pdf_bomb(reader)
        pages = len(reader.pages)
        parts, total_chars = [], 0
        max_amplified_chars = max(1_000_000, file_size * MAX_COMPRESSION_RATIO)
        for i, page in enumerate(reader.pages[:250], 1):
            t = (page.extract_text() or "").strip()
            if len(t) > MAX_PDF_PAGE_CHARS:
                raise ValueError("PDF page text exceeds safety limit.")
            total_chars += len(t)
            if total_chars > max_amplified_chars:
                raise ValueError("PDF text expansion ratio exceeds safety limit.")
            if t:
                parts.append(f"--- page {i} ---\n{t}")
            if total_chars >= MAX_STORE_CHARS:
                break
        text = "\n\n".join(parts)[:MAX_STORE_CHARS]
    except ValueError:
        raise
    except Exception as e:
        note = f"Couldn't read the PDF text ({e})."
    if len(text) < 40 * max(1, min(pages, 5)):
        try:
            import fitz
            MAX_PAGE_PX = 2400
            MAX_PAGE_PIXELS = 4_000_000
            doc = fitz.open(safe_path)
            try:
                for i in range(min(3, len(doc))):
                    page = doc[i]
                    w, h = page.rect.width, page.rect.height
                    if w <= 0 or h <= 0:
                        continue
                    scale = 110.0 / 72.0
                    scale = min(scale, MAX_PAGE_PX / w, MAX_PAGE_PX / h, (MAX_PAGE_PIXELS / (w * h)) ** 0.5)
                    if scale <= 0:
                        continue
                    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                    raw_page_path = f"{out_stem}.page{i + 1}.png"
                    if os.path.islink(raw_page_path):
                        raise ValueError("Symbolic links are not permitted.")
                    p = os.path.realpath(raw_page_path)
                    if not p.startswith(root_prefix):
                        raise ValueError("File path is outside the uploads directory.")
                    if os.path.commonpath((root, p)) != root:
                        raise ValueError("File path is outside the uploads directory.")
                    pix.save(p)
                    _restrict_file_perms(p)
                    images.append(p)
            finally:
                doc.close()
            note = (note + " " if note else "") + \
                   f"This PDF looks scanned, so I rendered its first {len(images)} page(s) as images."
        except ImportError:
            note = (note + " " if note else "") + \
                   "This PDF has little or no text (probably scanned). Install PyMuPDF (pip install pymupdf) so I can look at the pages."
        except Exception as e:
            note = f"{note} Couldn't render pages: {e}".strip()
    return text, images, note


def _check_zip_bomb(path: str):
    if os.path.islink(path):
        raise ValueError("Symbolic links are not permitted.")
    root, root_prefix = _upload_root_prefix()
    safe_path = os.path.realpath(path)
    if not safe_path.startswith(root_prefix):
        raise ValueError("File path is outside the uploads directory.")
    if os.path.commonpath((root, safe_path)) != root:
        raise ValueError("File path is outside the uploads directory.")

    if not zipfile.is_zipfile(safe_path):
        raise ValueError("Invalid or corrupted archive.")
    total_uncompressed = 0
    with zipfile.ZipFile(safe_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise ValueError("Archive contains too many entries.")
        for info in infos:
            if info.file_size > MAX_UNCOMPRESSED_BYTES:
                raise ValueError("Archive entry exceeds uncompressed size limit.")
            if info.compress_size > 0 and (info.file_size / info.compress_size) > MAX_COMPRESSION_RATIO:
                raise ValueError("Archive compression ratio exceeds safety limit.")
            with zf.open(info, "r") as stream:
                while True:
                    chunk = stream.read(65536)
                    if not chunk:
                        break
                    total_uncompressed += len(chunk)
                    if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
                        raise ValueError("Decompressed archive exceeds memory limit.")


def _read_docx(path: str) -> str:
    if os.path.islink(path):
        raise ValueError("Symbolic links are not permitted.")
    root, root_prefix = _upload_root_prefix()
    safe_path = os.path.realpath(path)
    if not safe_path.startswith(root_prefix):
        raise ValueError("File path is outside the uploads directory.")
    if os.path.commonpath((root, safe_path)) != root:
        raise ValueError("File path is outside the uploads directory.")

    _check_zip_bomb(safe_path)
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    d = docx.Document(safe_path)
    out, chars = [], 0
    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        line = ""
        if tag == "p":
            p = Paragraph(child, d)
            t = p.text.strip()
            if not t:
                continue
            style = (p.style.name or "") if p.style is not None else ""
            if style.startswith("Heading"):
                level = re.sub(r"\D", "", style) or "1"
                line = "#" * min(int(level), 4) + " " + t
            else:
                line = t
        elif tag == "tbl":
            rows = [" | ".join(c.text.strip().replace("\n", " ") for c in row.cells)
                    for row in Table(child, d).rows]
            line = "\n".join(rows)
        if line:
            out.append(line)
            chars += len(line)
            if chars >= MAX_STORE_CHARS:
                break
    return "\n".join(out)[:MAX_STORE_CHARS]


def _read_xlsx(path: str) -> str:
    if os.path.islink(path):
        raise ValueError("Symbolic links are not permitted.")
    root, root_prefix = _upload_root_prefix()
    safe_path = os.path.realpath(path)
    if not safe_path.startswith(root_prefix):
        raise ValueError("File path is outside the uploads directory.")
    if os.path.commonpath((root, safe_path)) != root:
        raise ValueError("File path is outside the uploads directory.")

    _check_zip_bomb(safe_path)
    from openpyxl import load_workbook
    wb = load_workbook(safe_path, read_only=True, data_only=True)
    try:
        out = []
        for ws in wb.worksheets[:8]:
            rows, count = [], 0
            for row in ws.iter_rows(values_only=True):
                count += 1
                if count <= 60:
                    rows.append("\t".join("" if v is None else str(v) for v in row[:20]))
                if count >= 20000:
                    break
            out.append(f"## Sheet: {ws.title} ({count}{'+' if count >= 20000 else ''} rows)\n" + "\n".join(rows))
        return "\n\n".join(out)[:MAX_STORE_CHARS]
    finally:
        wb.close()


def _read_csv(path: str) -> str:
    text = _read_text(path)
    delim = "\t" if path.lower().endswith(".tsv") else ","
    try:
        delim = csv.Sniffer().sniff(text[:4000], delimiters=",;\t|").delimiter
    except csv.Error:
        pass
    rows = list(csv.reader(text.splitlines(), delimiter=delim))
    if not rows:
        return ""
    head = f"{len(rows) - 1} data rows, {len(rows[0])} columns. Columns: {', '.join(rows[0][:30])}\n"
    return head + "\n".join("\t".join(r[:20]) for r in rows[:60])


def _transcribe(path: str):
    if os.path.islink(path):
        raise ValueError("Symbolic links are not permitted.")
    root, root_prefix = _upload_root_prefix()
    safe_path = os.path.realpath(path)
    if not safe_path.startswith(root_prefix):
        raise ValueError("File path is outside the uploads directory.")
    if os.path.commonpath((root, safe_path)) != root:
        raise ValueError("File path is outside the uploads directory.")

    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return "", "I can't listen to audio yet. Run 'pip install faster-whisper' and I will."
    try:
        model = WhisperModel("base", device="cpu", compute_type="int8")
        segments, info = model.transcribe(safe_path, vad_filter=True)
        text = " ".join(s.text.strip() for s in segments)
        return text, f"Transcribed locally ({info.language}, {info.duration:.0f}s)."
    except Exception as e:
        return "", f"Transcription failed: {e}"


def _video_frames(path: str, out_stem: str):
    if os.path.islink(path):
        raise ValueError("Symbolic links are not permitted.")
    root, root_prefix = _upload_root_prefix()
    safe_path = os.path.realpath(path)
    if not safe_path.startswith(root_prefix):
        raise ValueError("File path is outside the uploads directory.")
    if os.path.commonpath((root, safe_path)) != root:
        raise ValueError("File path is outside the uploads directory.")

    try:
        import cv2
    except ImportError:
        return [], "Install opencv (pip install opencv-python-headless) and I can look at video frames."
    cap = cv2.VideoCapture(safe_path)
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    fps = cap.get(cv2.CAP_PROP_FPS) or 0
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    frames = []
    if w <= 0 or h <= 0 or w * h > 40_000_000:
        cap.release()
        return [], "Video dimensions are invalid or exceed the 40-megapixel safety limit."
    if fps > 0 and total / fps > 2 * 60 * 60:
        cap.release()
        return [], "Video exceeds the 2-hour processing limit."
    for i in range(4):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * (i + 0.5) / 4) if total else 0)
        ok, frame = cap.read()
        if ok:
            if frame.shape[1] * frame.shape[0] > 4_000_000:
                scale = (4_000_000 / (frame.shape[1] * frame.shape[0])) ** 0.5
                frame = cv2.resize(frame, (max(1, int(frame.shape[1] * scale)), max(1, int(frame.shape[0] * scale))))
            raw_frame_path = f"{out_stem}.frame{i + 1}.jpg"
            if os.path.islink(raw_frame_path):
                raise ValueError("Symbolic links are not permitted.")
            p = os.path.realpath(raw_frame_path)
            if not p.startswith(root_prefix):
                raise ValueError("File path is outside the uploads directory.")
            if os.path.commonpath((root, p)) != root:
                raise ValueError("File path is outside the uploads directory.")
            if cv2.imwrite(p, frame):
                _restrict_file_perms(p)
                frames.append(p)
    cap.release()
    dur = f"{total / fps:.0f}s" if fps and total else "unknown length"
    return frames, f"Video {w}x{h}, {dur}. I'm looking at {len(frames)} frames spread across it."


def prepare_image(path: str, out_path: str, max_side: int = 1024) -> str:
    if os.path.islink(path) or os.path.islink(out_path):
        raise ValueError("Symbolic links are not permitted.")
    root, root_prefix = _upload_root_prefix()
    safe_in = os.path.realpath(path)
    safe_out = os.path.realpath(out_path)
    if not safe_in.startswith(root_prefix) or not safe_out.startswith(root_prefix):
        raise ValueError("File path is outside the uploads directory.")
    if os.path.commonpath((root, safe_in)) != root or os.path.commonpath((root, safe_out)) != root:
        raise ValueError("File path is outside the uploads directory.")

    try:
        from PIL import Image, ImageFile
        Image.MAX_IMAGE_PIXELS = 20_000_000
        ImageFile.LOAD_TRUNCATED_IMAGES = False
        im = Image.open(safe_in)
        if im.width * im.height > 20_000_000:
            raise ValueError("Image dimensions exceed the 20-megapixel safety limit.")
        im.seek(0)
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        else:
            im = im.convert("RGB")
        im.thumbnail((max_side, max_side))
        im.save(safe_out, "JPEG", quality=85)
        _restrict_file_perms(safe_out)
        return safe_out
    except Exception as exc:
        raise ValueError(f"Image could not be safely decoded: {type(exc).__name__}") from exc


def ingest(data: bytes, original_name: str) -> dict:
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValueError("Empty upload.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("Upload exceeds the 50 MB limit.")
    name = safe_name(original_name)
    fid = uuid.uuid4().hex
    os.makedirs(UPLOAD_DIR, mode=0o700, exist_ok=True)
    upload_root, root_prefix = _upload_root_prefix()
    try:
        os.chmod(upload_root, 0o700)
    except OSError:
        pass

    raw_ext = os.path.splitext(name)[1].lower()
    ext = _CANONICAL_EXT.get(raw_ext, ".bin" if raw_ext else "")

    stem = os.path.realpath(os.path.join(upload_root, fid))
    path = os.path.realpath(os.path.join(upload_root, f"{fid}{ext}"))
    if not stem.startswith(root_prefix) or not path.startswith(root_prefix):
        raise ValueError("File path is outside the uploads directory.")
    if os.path.commonpath((upload_root, stem)) != upload_root or os.path.commonpath((upload_root, path)) != upload_root:
        raise ValueError("File path is outside the uploads directory.")

    _write_private_bytes(path, bytes(data))

    kind = kind_of(name)
    text, images, note = "", [], ""
    try:
        if kind == "image":
            images = [prepare_image(path, f"{stem}.vis.jpg")]
        elif kind == "pdf":
            text, images, note = _read_pdf(path, stem)
        elif kind == "docx":
            text = _read_docx(path)
        elif kind == "spreadsheet":
            text = _read_xlsx(path)
        elif kind == "table":
            text = _read_csv(path)
        elif kind == "audio":
            text, note = _transcribe(path)
        elif kind == "video":
            images, note = _video_frames(path, stem)
        elif kind == "archive":
            _check_zip_bomb(path)
            with zipfile.ZipFile(path) as z:
                names = [i.filename for i in z.infolist() if not i.is_dir()]
            text = f"Zip with {len(names)} items (contents not extracted):\n" + "\n".join(names[:200])
        elif kind == "text":
            text = _read_html(path) if ext in (".html", ".htm") else _read_text(path)
        else:
            note = "I don't know how to read this file type yet."
    except Exception as e:
        note = f"I couldn't read this file: {e}"

    check = ""
    if kind == "text" and ext in (".py", ".pyw", ".json", ".js", ".mjs"):
        from . import codecheck
        check = codecheck.check(text, ext, name)

    text_path = os.path.realpath(f"{stem}.txt")
    if not text_path.startswith(root_prefix) or os.path.commonpath((upload_root, text_path)) != upload_root:
        raise ValueError("File path is outside the uploads directory.")
    _write_private_bytes(text_path, text.encode("utf-8"))
    return {"id": fid, "name": name, "kind": kind, "size": len(data), "path": path, "text_path": text_path,
            "images": images, "chars": len(text), "note": note, "check": check, "caption": "", "ts": time.time()}


def full_text(rec: dict) -> str:
    raw_path = rec["text_path"]
    if os.path.islink(raw_path):
        raise ValueError("Symbolic links are not permitted.")
    root, root_prefix = _upload_root_prefix()
    safe_path = os.path.realpath(raw_path)
    if not safe_path.startswith(root_prefix):
        raise ValueError("File path is outside the uploads directory.")
    if os.path.commonpath((root, safe_path)) != root:
        raise ValueError("File path is outside the uploads directory.")
    try:
        with open(safe_path, "r", encoding="utf-8") as f:
            return f.read(MAX_STORE_CHARS)
    except OSError:
        return ""


def best_chunks(text: str, query: str, budget: int = 5000, size: int = 900) -> str:
    if len(text) <= budget:
        return text
    paras = re.split(r"\n\s*\n|\n(?=---)", text)
    chunks, cur = [], ""
    for p in paras:
        if len(cur) + len(p) > size and cur:
            chunks.append(cur)
            cur = ""
        cur += p + "\n"
        while len(cur) > size * 2:
            chunks.append(cur[:size * 2])
            cur = cur[size * 2:]
    if cur.strip():
        chunks.append(cur)
    q = set(tokens(query))
    scored = []
    for i, c in enumerate(chunks):
        t = tokens(c)
        score = len(q & set(t)) / (len(t) ** 0.5 + 1) if q else 0
        scored.append((score, i))
    chosen, used = set(), 0
    if chunks:
        chosen.add(0)
        used += len(chunks[0])
    for score, i in sorted(scored, key=lambda x: -x[0]):
        if i in chosen or score <= 0:
            continue
        if used + len(chunks[i]) > budget:
            continue
        chosen.add(i)
        used += len(chunks[i])
    return "\n[...]\n".join(chunks[i].strip() for i in sorted(chosen))
            
