"""Small HTTP service around headless xLights (used by the app's Export screen).

GET  /health            {"ok": true, "xlights": version}
GET  /shows             {"shows": [folders under /shows that hold a layout]}
POST /publish           {show, name, xsq_b64, audio_name, audio_b64}
                        saves the sequence + audio into the show, then renders
POST /render            {show, name}   re-renders a sequence already there

Rendering happens in a temporary copy of the show (layout copied, assets
linked), so xLights never writes to the show folder itself. Only the finished
.fseq is moved in. A sequence or audio file that would be replaced is copied to
<show>/Backup/<time>_AutoSequencer/ first.
"""
import base64
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.sax.saxutils import escape

SHOWS = Path(os.environ.get("SHOWS_DIR", "/shows"))
WIN_ROOT = os.environ.get("SHOWS_WINDOWS_PATH", "").rstrip("\\")   # how the show PC sees SHOWS_DIR
TIMEOUT = int(os.environ.get("RENDER_TIMEOUT", "900"))
LOCK = threading.Lock()
SKIP = {"Backup", "RenderCache", ".xlights"}


class Bad(Exception):
    pass


def shows():
    return sorted(p.name for p in SHOWS.iterdir()
                  if p.is_dir() and p.name[:1] not in "._" and (p / "xlights_rgbeffects.xml").is_file())


def show_dir(name):
    if name not in shows():
        raise Bad(f"unknown show folder {name!r}")
    return SHOWS / name


def clean(name, exts):
    if not name or name != os.path.basename(name) or "\\" in name or name.startswith(".") or Path(name).suffix.lower() not in exts:
        raise Bad(f"bad file name {name!r}")
    return name


def write(path, data):
    tmp = path.with_name("." + path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def media_path(show, audio):
    return f"{WIN_ROOT}\\{show}\\Audio\\{audio}" if WIN_ROOT else audio


def set_media(xsq, value):
    new, n = re.subn(r"<mediaFile>[^<]*</mediaFile>", lambda _: f"<mediaFile>{escape(value)}</mediaFile>", xsq, count=1)
    if not n:
        raise Bad("sequence has no mediaFile entry")
    return new


def set_fseq_media(data, value):
    """Rewrite the .fseq 'mf' header (FPP and xLights read the song from it)."""
    off, = struct.unpack_from("<H", data, 4)
    p, = struct.unpack_from("<H", data, 8)
    start, out = p, []
    while p + 4 <= off:
        n, = struct.unpack_from("<H", data, p)
        if n < 4 or p + n > off:
            break
        out.append([data[p + 2:p + 4], data[p + 4:p + n]])
        p += n
    for h in out:
        if h[0] == b"mf":
            h[1] = value.encode() + b"\0"
    size = sum(4 + len(b) for _, b in out)
    new_off = (start + size + 3) // 4 * 4
    if new_off > 65535:
        return data
    body = b""
    for code, b in out:
        if code == b"ED" and len(b) >= 14:      # extended data: 2-byte code, u64 file offset, u32 length
            at, = struct.unpack_from("<Q", b, 2)
            b = b[:2] + struct.pack("<Q", at + new_off - off) + b[10:]
        body += struct.pack("<H", 4 + len(b)) + code + b
    return data[:4] + struct.pack("<H", new_off) + data[6:start] + body.ljust(new_off - start, b"\0") + data[off:]


def render(show, name):
    src = show_dir(show)
    seq = src / clean(name, {".xsq"})
    if not seq.is_file():
        raise Bad(f"{name} is not in {show}")
    t = time.time()
    with LOCK, tempfile.TemporaryDirectory(prefix="render_") as td:
        work, home = Path(td) / "show", Path(td) / "home"
        work.mkdir()
        home.mkdir()
        for p in src.iterdir():
            if p.name in SKIP or p.suffix.lower() in (".xsq", ".fseq", ".xbkp", ".tmp"):
                continue
            if p.suffix.lower() == ".xml":
                shutil.copyfile(p, work / p.name)
            else:
                (work / p.name).symlink_to(p)
        shutil.copyfile(seq, work / "job.xsq")
        env = dict(os.environ, HOME=str(home), XDG_RUNTIME_DIR=str(home), LIBGL_ALWAYS_SOFTWARE="1")
        cmd = ["xvfb-run", "-a", "-s", "-screen 0 1280x1024x24", "/opt/xlights/AppRun", "-r", "-s", str(work), str(work / "job.xsq")]
        try:
            r = subprocess.run(cmd, env=env, cwd=home, capture_output=True, text=True, errors="replace", timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            subprocess.run(["pkill", "-9", "-f", str(work)])
            raise RuntimeError(f"xLights did not finish within {TIMEOUT}s")
        out = work / "job.fseq"
        if r.returncode or not out.is_file() or out.stat().st_size < 1000:
            tail = [x for x in (r.stdout + r.stderr).splitlines() if x.strip() and "Gtk" not in x][-5:]
            raise RuntimeError(f"xLights exit {r.returncode}: " + " | ".join(tail))
        m = re.search(r"<mediaFile>([^<]*)</mediaFile>", seq.read_text(encoding="utf-8", errors="replace"))
        data = out.read_bytes()
        if data[:4] != b"PSEQ":
            raise RuntimeError("xLights wrote an unexpected file")
        if m and m.group(1):
            from xml.sax.saxutils import unescape
            data = set_fseq_media(data, unescape(m.group(1), {"&apos;": "'", "&quot;": '"'}))
        write(seq.with_suffix(".fseq"), data)
    return {"fseq": seq.with_suffix(".fseq").name, "bytes": len(data), "seconds": round(time.time() - t, 1)}


def publish(d):
    show = d.get("show")
    dst = show_dir(show)
    name = clean(d.get("name"), {".xsq"})
    audio = clean(d.get("audio_name"), {".mp3", ".wav", ".flac", ".m4a", ".ogg"})
    xsq = set_media(base64.b64decode(d["xsq_b64"]).decode("utf-8"), media_path(show, audio)).encode("utf-8")
    snd = base64.b64decode(d["audio_b64"])
    (dst / "Audio").mkdir(exist_ok=True)
    backup = None
    for path, data in ((dst / "Audio" / audio, snd), (dst / name, xsq)):
        if path.exists() and path.read_bytes() != data:
            backup = backup or dst / "Backup" / (time.strftime("%Y-%m-%d-%H%M%S") + "_AutoSequencer")
            backup.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, backup / path.name)
        write(path, data)
    res = {"saved": f"{show}/{name}", "backup": backup.name if backup else None}
    try:
        res.update(render(show, name))
    except Exception as e:       # the sequence is saved either way
        res["render_error"] = str(e)
        (dst / name).with_suffix(".fseq").unlink(missing_ok=True)   # never leave a stale render
    return res


class H(BaseHTTPRequestHandler):
    def reply(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/health":
            return self.reply(200, {"ok": SHOWS.is_dir(), "xlights": os.environ.get("XLIGHTS_VERSION")})
        if self.path == "/shows":
            return self.reply(200, {"shows": shows()})
        self.reply(404, {"error": "not found"})

    def do_POST(self):
        fn = {"/publish": publish, "/render": lambda d: render(d.get("show"), d.get("name"))}.get(self.path)
        if not fn:
            return self.reply(404, {"error": "not found"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if self.headers.get_content_type() != "application/json" or not 0 < n < 300_000_000:
                raise Bad("send JSON under 300 MB")
            self.reply(200, fn(json.loads(self.rfile.read(n))))
        except (Bad, KeyError, ValueError) as e:
            self.reply(400, {"error": str(e)})
        except Exception as e:
            self.reply(500, {"error": str(e)})

    def log_message(self, f, *a):
        if "/health" not in (a[0] if a else ""):
            print(time.strftime("%H:%M:%S"), f % a)


if __name__ == "__main__":
    os.umask(0)
    print("shows:", shows(), "| xLights", os.environ.get("XLIGHTS_VERSION"))
    ThreadingHTTPServer(("0.0.0.0", 5057), H).serve_forever()
