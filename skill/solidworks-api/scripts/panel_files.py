"""Files that reach the Claude tab: dropped on the page (sent by the page in pieces) and pasted from the clipboard.
The page runs in the IE11 engine inside SolidWorks, which hides a dropped file's path, so its bytes are sent.

    Upload(folder).feed(chunk)     a piece from the page -> the finished file's path, or None while it goes on
    clipboard_files(folder, ...)   copied files, or a copied picture saved as PNG -> [paths]
    save_copy(path, folder)        a picked file -> its copy in the folder
"""
import base64
import filecmp
import os
import re
import shutil
import struct
import time
import zlib
from urllib.parse import unquote

IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp")
RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", re.I)


def safe_name(name):
    """The last part of the name, with nothing that Windows refuses or that leaves the folder."""
    n = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", re.split(r"[\\/]", str(name or ""))[-1]).strip(" .")
    if RESERVED.match(n):
        n = "_" + n
    stem, ext = os.path.splitext(n)
    return (stem[:120] + ext[:12]) or "file"


def free_path(folder, name):
    """A path in the folder no file has yet: an earlier attachment of the same name is not overwritten."""
    os.makedirs(folder, exist_ok=True)
    stem, ext = os.path.splitext(safe_name(name))
    p, n = os.path.join(folder, stem + ext), 2
    while os.path.exists(p):
        p, n = os.path.join(folder, f"{stem} ({n}){ext}"), n + 1
    return p


def save_copy(path, folder):
    if os.path.normcase(os.path.dirname(os.path.abspath(path))) == os.path.normcase(os.path.abspath(folder)):
        return path
    same = os.path.join(folder, safe_name(os.path.basename(path)))
    if os.path.isfile(same) and filecmp.cmp(path, same, shallow=False):
        return same                     # attached before, unchanged
    dst = free_path(folder, os.path.basename(path))
    shutil.copy2(path, dst)
    return dst


class Upload:
    """Pieces "id|name (percent-encoded)|offset|size|base64" in order. A file is written as .part and renamed when it
    is whole, so a broken transfer never looks like an attachment."""
    def __init__(self, folder):
        self.folder, self.id, self.f, self.tmp, self.name = folder, None, None, None, None

    def drop(self):
        if self.f:
            self.f.close()
            self.f = None
        if self.tmp and os.path.exists(self.tmp):
            os.remove(self.tmp)
        self.tmp = self.id = None

    def feed(self, chunk):
        fid, name, off, size, data = chunk.split("|", 4)
        off, size = int(off), int(size)
        if off == 0:
            self.drop()
            os.makedirs(self.folder, exist_ok=True)
            self.id, self.name = fid, unquote(name)
            self.tmp = os.path.join(self.folder, f".upload-{os.getpid()}-{time.time_ns()}.part")
            self.f = open(self.tmp, "wb")
        if fid != self.id or self.f is None or self.f.tell() != off:
            self.drop()
            raise ValueError("a piece of the file is missing")
        self.f.write(base64.b64decode(data))
        if self.f.tell() < size:
            return None
        self.f.close()
        self.f = None
        dst = free_path(self.folder, self.name)
        os.replace(self.tmp, dst)
        self.tmp = self.id = None
        return dst


def dib_to_png(dib):
    """A clipboard picture (CF_DIB: 24 or 32 bits, not compressed) as PNG bytes. No Pillow needed."""
    head, w, h, _planes, bits, comp = struct.unpack_from("<IiiHHI", dib, 0)
    colours = struct.unpack_from("<I", dib, 32)[0] if head >= 40 else 0
    if bits not in (24, 32) or comp not in (0, 3) or w <= 0 or h == 0:
        raise ValueError(f"clipboard picture of {bits} bits / compression {comp}")
    if comp == 3 and struct.unpack_from("<III", dib, 40) != (0xFF0000, 0xFF00, 0xFF):
        raise ValueError("clipboard picture with an unusual colour order")
    start = head + (12 if comp == 3 and head == 40 else 0) + colours * 4
    n, stride, rows = bits // 8, (w * bits + 31) // 32 * 4, abs(h)
    if len(dib) < start + stride * rows:
        raise ValueError("clipboard picture cut short")
    out = bytearray()
    for y in range(rows):
        src = start + stride * (rows - 1 - y if h > 0 else y)      # bottom row first unless the height is negative
        line = dib[src:src + w * n]
        rgb = bytearray(w * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = line[2::n], line[1::n], line[0::n]
        out += b"\0" + rgb

    def part(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", w, rows, 8, 2, 0, 0, 0))
            + part(b"IDAT", zlib.compress(bytes(out), 6)) + part(b"IEND", b""))


def clipboard_files(folder, over_text=False):
    """Copied files (Explorer) or a copied picture -> paths in the folder; [] when the clipboard holds neither.
    Text wins (cells copied from Excel come with a picture of themselves) unless over_text: then the page has
    pasted the text already."""
    import win32clipboard as cb
    import win32con
    for i in range(10):                     # another program may hold the clipboard for a moment
        try:
            cb.OpenClipboard()
            break
        except Exception:
            if i == 9:
                raise
            time.sleep(0.05)
    try:
        files, png, dib = [], None, None
        fmt = cb.RegisterClipboardFormat("PNG")
        if cb.IsClipboardFormatAvailable(win32con.CF_HDROP):
            files = [p for p in cb.GetClipboardData(win32con.CF_HDROP) if os.path.isfile(p)]
        elif cb.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT) and not over_text:
            return []
        elif cb.IsClipboardFormatAvailable(fmt):
            png = bytes(cb.GetClipboardData(fmt))
        elif cb.IsClipboardFormatAvailable(win32con.CF_DIB):
            dib = bytes(cb.GetClipboardData(win32con.CF_DIB))
    finally:
        cb.CloseClipboard()
    if files:
        return [save_copy(p, folder) for p in files]
    if png is None and dib is None:
        return []
    dst = free_path(folder, time.strftime("picture %Y-%m-%d %H%M%S.png"))
    data = png if png and png.startswith(b"\x89PNG") else dib_to_png(dib)
    with open(dst, "wb") as f:
        f.write(data)
    return [dst]
