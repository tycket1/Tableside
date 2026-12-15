"""
Tableside Video: records a screen or one window, and turns it into an MP4 with sound.

While recording
    `ScreenRecorder` (main process) starts `capture()` in its own process, so encoding can
    never hold up the window or the audio callbacks. The picture goes to a *fragmented*
    MP4, which stays playable even if the PC loses power mid-meeting.
Afterwards (in the background worker)
    `sync_video()` adds the sound and makes "meeting video.mp4", and re-cuts it whenever the
    recording is trimmed. It always works from what's on disk, so it can be run again after
    a crash.

Video and audio line up because both are timed from the same `t0` on time.monotonic(),
which is one clock for every process on the PC.

Keep this module free of GUI imports.
"""

from __future__ import annotations

import multiprocessing
import os
import queue
import sys
import time
import traceback
import types
import wave
from fractions import Fraction
from pathlib import Path

import numpy as np

import engine as E

IS_WINDOWS = sys.platform == "win32"
RAW_OPEN = "screen video.recording.mp4"     # being written
RAW_DONE = "screen video.part.mp4"          # picture only, waiting for its sound
QUALITY = {                                 # longest side, shortest side, pictures/second, x264 crf
    "small": (1280, 720, 5, 30),
    "standard": (1920, 1080, 10, 27),
    "high": (2560, 1440, 15, 24),
}
KEYFRAME_SECONDS = 10
AUDIO_RATE = 48000
NO_PICTURE_SECONDS = 15
PREVIEW_SIZE = (640, 360)
PREVIEW_EVERY = 0.5         # seconds


# --------------------------------------------------------------------------- #
# What can be recorded
# --------------------------------------------------------------------------- #
def list_screens() -> list[dict]:
    """Every monitor, in the order Windows (and the capture library) numbers them."""
    if not IS_WINDOWS:
        return []
    import ctypes
    from ctypes import wintypes

    class MonitorInfo(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32)]

    user32 = ctypes.WinDLL("user32")
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                              ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    user32.EnumDisplayMonitors.argtypes = (wintypes.HDC, ctypes.POINTER(wintypes.RECT), proc, wintypes.LPARAM)
    user32.GetMonitorInfoW.argtypes = (wintypes.HMONITOR, ctypes.POINTER(MonitorInfo))
    out = []

    def each(monitor, _dc, _rect, _param):
        info = MonitorInfo()
        info.cbSize = ctypes.sizeof(MonitorInfo)
        if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            r = info.rcMonitor
            out.append({"kind": "screen", "index": len(out) + 1, "main": bool(info.dwFlags & 1),
                        "rect": (r.left, r.top, r.right, r.bottom)})
        return True
    user32.EnumDisplayMonitors(None, None, proc(each), 0)
    for s in out:
        s["label"] = ("Whole screen" if len(out) == 1 else
                      f"Screen {s['index']}" + (" (main)" if s["main"] else ""))
    return out


def list_windows() -> list[dict]:
    """Ordinary open windows (not Tableside's own), front to back."""
    if not IS_WINDOWS:
        return []
    import ctypes
    from ctypes import wintypes
    user32, dwm = ctypes.WinDLL("user32"), ctypes.WinDLL("dwmapi")
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = (proc, wintypes.LPARAM)
    user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.GetWindow.argtypes, user32.GetWindow.restype = (wintypes.HWND, wintypes.UINT), wintypes.HWND
    user32.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    dwm.DwmGetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    out = []

    def each(hwnd, _param):
        if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):      # 4: it has an owner
            return True
        if user32.GetWindowLongW(hwnd, -20) & 0x80:                           # tool window
            return True
        cloaked = wintypes.DWORD(0)                                           # e.g. suspended Store apps
        dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if cloaked.value or pid.value == os.getpid():
            return True
        text = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, text, 256)
        title = text.value.strip()
        if title and title != "Program Manager":
            # Windows Tk can't draw characters above U+FFFF (emoji in browser tab names)
            title = "".join(c for c in title if ord(c) <= 0xFFFF)
            out.append({"kind": "window", "hwnd": int(hwnd), "title": title,
                        "label": "Window: " + (title if len(title) <= 60 else title[:59] + "…")})
        return True
    user32.EnumWindows(proc(each), 0)
    return out


def list_sources() -> list[dict]:
    """Main screen first, then other screens, then windows. Labels are unique."""
    screens = sorted(list_screens(), key=lambda s: (not s["main"], s["index"]))
    out, seen = [], set()
    for s in screens + list_windows():
        label, n = s["label"], 2
        while s["label"] in seen:
            s["label"] = f"{label} ({n})"
            n += 1
        seen.add(s["label"])
        out.append(s)
    return out


def source_exists(source: dict) -> bool:
    if source["kind"] == "screen":
        return any(s["index"] == source["index"] for s in list_screens())
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    user32.IsWindow.argtypes = (wintypes.HWND,)
    return bool(user32.IsWindow(source["hwnd"]))


# --------------------------------------------------------------------------- #
# Main-process side
# --------------------------------------------------------------------------- #
class Picture:
    """The newest small picture, in memory shared by two processes. Neither side ever waits."""

    def __init__(self, ctx):
        self.data = ctx.RawArray("B", PREVIEW_SIZE[0] * PREVIEW_SIZE[1] * 3)
        self.info = ctx.RawArray("i", 3)        # how many so far, width, height

    def publish(self, bgra: np.ndarray) -> None:
        import av
        h, w = bgra.shape[:2]
        w, h = fit(w, h, *PREVIEW_SIZE)
        rgb = av.VideoFrame.from_ndarray(np.ascontiguousarray(bgra), format="bgra").reformat(
            width=w, height=h, format="rgb24", interpolation="AREA").to_ndarray()
        np.frombuffer(self.data, dtype=np.uint8)[:rgb.size] = rgb.ravel()
        self.info[1], self.info[2] = w, h
        self.info[0] += 1

    def read(self, seen: int):
        """(number, width, height, RGB bytes), or None if there's nothing newer than `seen`."""
        n, w, h = self.info
        return None if n == seen else (n, w, h, bytes(memoryview(self.data).cast("B")[:w * h * 3]))


class LivePreview:
    """Shows what would be recorded, before recording. Saves nothing."""

    def __init__(self, source: dict):
        ctx = multiprocessing.get_context("spawn")
        self.source = source
        self.picture = Picture(ctx)
        self.stop_now = ctx.Value("b", 0)
        self.proc = ctx.Process(target=watch, name="TablesidePreview", daemon=True,
                                args=(source, self.picture, self.stop_now))
        self.proc.start()

    def stop(self) -> None:
        self.stop_now.value = 1


class ScreenRecorder:
    """Records the picture in its own process. Audio never waits for it."""

    def __init__(self, source: dict, folder, quality: str, t0: float):
        ctx = multiprocessing.get_context("spawn")
        self.out = ctx.Queue()
        self.stop_at = ctx.Value("d", 0.0)      # 0 = keep going
        self.source = source
        self.picture = Picture(ctx)             # for the preview on the recording page
        self.proc = ctx.Process(target=capture, name="TablesideScreen", daemon=True,
                                args=(source, str(folder), quality, t0, self.stop_at, self.out, self.picture))
        self.proc.start()
        self.state = "starting"                 # starting | recording | failed
        self.text = ""

    def poll(self) -> bool:
        """Collect news from the recorder. True if something changed."""
        changed = False
        try:
            while True:
                self.state, self.text = self.out.get_nowait()
                changed = True
        except queue.Empty:
            pass
        if not changed and self.state != "failed" and not self.proc.is_alive() and not self.stop_at.value:
            self.state, self.text = "failed", "The screen recorder stopped unexpectedly."
            changed = True
        return changed

    def stop(self, stop_time: float, wait: float = 0.0) -> None:
        """Finish the file. Returns at once unless `wait` is given; sync_video() waits for it."""
        self.stop_at.value = stop_time
        if wait:
            self.proc.join(wait)


# --------------------------------------------------------------------------- #
# Recorder process
# --------------------------------------------------------------------------- #
class _WindowsSource:
    """Newest picture of a screen or window from Windows Graphics Capture (sees covered windows)."""

    def __init__(self, source: dict):
        # the library only needs OpenCV to save screenshots, so it isn't shipped
        sys.modules.setdefault("cv2", types.ModuleType("cv2"))
        from windows_capture import WindowsCapture
        target = ({"window_hwnd": source["hwnd"]} if source["kind"] == "window"
                  else {"monitor_index": source["index"]})
        error = None
        self.frame = None
        self.closed = False
        for border in (False, None):       # older Windows 10 can't hide the yellow border
            try:
                cap = WindowsCapture(cursor_capture=True, draw_border=border, **target)
                cap.frame_handler = self._arrived
                cap.closed_handler = self._closed
                self.control = cap.start_free_threaded()
                return
            except Exception as e:
                error = e
        raise error

    def _arrived(self, frame, _control):
        self.frame = frame.frame_buffer    # a view of memory this frame owns; no copy needed

    def _closed(self):
        self.closed = True

    def latest(self):
        if not self.closed and self.control.is_finished():
            self.closed = True
        return self.frame

    def close(self):
        try:
            self.control.stop()
        except Exception:
            pass


class _GrabSource:
    """Plain screenshots, for screens on PCs where the method above isn't available."""
    closed = False

    def __init__(self, source: dict):
        from PIL import ImageGrab
        self.grab = ImageGrab.grab
        self.rect = next(s["rect"] for s in list_screens() if s["index"] == source["index"])
        self.latest()

    def latest(self):
        rgb = np.asarray(self.grab(bbox=self.rect, all_screens=True).convert("RGB"))
        out = np.full((*rgb.shape[:2], 4), 255, dtype=np.uint8)
        out[..., :3] = rgb[..., ::-1]
        return out

    def close(self):
        pass


def open_source(source: dict):
    try:
        return _WindowsSource(source)
    except Exception:
        if source["kind"] != "screen":
            raise
        traceback.print_exc()
        return _GrabSource(source)


def fit(w: int, h: int, box_w: int, box_h: int) -> tuple[int, int]:
    """Largest even size with the same shape that fits the box. Never enlarges."""
    k = min(1.0, box_w / w, box_h / h)
    return max(2, int(w * k) // 2 * 2), max(2, int(h * k) // 2 * 2)


class Canvas:
    """Turns pictures of any size into video frames of one size (black bars if the shape differs)."""

    def __init__(self, source: dict, first: np.ndarray, long_side: int, short_side: int):
        h, w = first.shape[:2]
        if source["kind"] == "window":     # a window can be resized later, so use its screen's shape
            rect = next((s["rect"] for s in list_screens() if s["main"]), (0, 0, w, h))
            w, h = max(w, rect[2] - rect[0]), max(h, rect[3] - rect[1])
        box = (long_side, short_side) if w >= h else (short_side, long_side)
        self.w, self.h = fit(w, h, *box)

    def frame(self, bgra: np.ndarray):
        import av
        src = av.VideoFrame.from_ndarray(np.ascontiguousarray(bgra), format="bgra")
        h, w = bgra.shape[:2]
        fw, fh = fit(w, h, self.w, self.h)
        if (fw, fh) != (self.w, self.h):
            small = src.reformat(width=fw, height=fh, format="bgra", interpolation="AREA").to_ndarray()
            full = np.zeros((self.h, self.w, 4), dtype=np.uint8)
            x, y = (self.w - fw) // 2, (self.h - fh) // 2
            full[y:y + fh, x:x + fw] = small
            src = av.VideoFrame.from_ndarray(full, format="bgra")
        return src.reformat(width=self.w, height=self.h, format="yuv420p", interpolation="AREA",
                            dst_colorspace="ITU709")


def add_picture_stream(container, w: int, h: int, fps: int, crf: int):
    s = container.add_stream("libx264", rate=fps,
                             options={"preset": "veryfast", "crf": str(crf), "threads": "4"})
    s.width, s.height, s.pix_fmt = w, h, "yuv420p"
    c = s.codec_context
    c.time_base = Fraction(1, fps)
    c.gop_size = fps * KEYFRAME_SECONDS
    c.max_b_frames = 0
    c.colorspace = c.color_primaries = c.color_trc = 1       # BT.709, what players expect
    return s


def _real_pixels():
    if IS_WINDOWS:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)     # real pixels on every monitor
        except Exception:
            pass


def watch(source, picture, stop_now):
    """Body of the preview process."""
    import worker
    worker._setup_log()
    _real_pixels()
    parent = multiprocessing.parent_process()
    src = shown = None
    while not stop_now.value and (parent is None or parent.is_alive()):
        try:
            if src is None and source_exists(source):
                src = open_source(source)
            if src is not None:
                new = src.latest()
                if new is not None and new is not shown:
                    picture.publish(new)
                    shown = new
                if src.closed:
                    src.close()
                    src = None
        except Exception:
            traceback.print_exc()
            src = None
            time.sleep(2)
        time.sleep(0.1 if shown is None else PREVIEW_EVERY)
    if src is not None:
        src.close()


def capture(source, folder, quality, t0, stop_at, out, picture=None):
    """Body of the recorder process."""
    import worker
    worker._setup_log()
    _real_pixels()
    if IS_WINDOWS:
        import ctypes
        # don't let the screen turn off while it's being recorded (undone when this process ends)
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x1 | 0x2)
    folder = Path(folder)
    try:
        _capture(source, folder, quality, t0, stop_at, out, picture)
    except Exception as e:
        traceback.print_exc()
        out.put(("failed", f"{type(e).__name__}: {e}"))
    finally:
        raw = folder / RAW_OPEN
        if raw.exists():
            os.replace(raw, folder / RAW_DONE)


def _capture(source, folder, quality, t0, stop_at, out, preview=None):
    import av
    long_side, short_side, fps, crf = QUALITY.get(quality, QUALITY["standard"])
    parent = multiprocessing.parent_process()
    src = open_source(source)
    container = stream = canvas = shown = frame = None
    last = -1                       # number of the last video frame written
    reopen_at = parent_check = preview_at = 0.0
    previewed = None
    told_closed = False
    try:
        while True:
            now = time.monotonic()
            stop = stop_at.value
            if now > parent_check:  # if Tableside is gone, finish the file properly and leave
                parent_check = now + 1
                if parent is not None and not parent.is_alive():
                    stop = now
            if stop and (now >= stop):
                now = stop
            if src is not None and src.closed:
                src.close()
                src, reopen_at = None, now + 1
            if src is None and now >= reopen_at and not stop:
                # screens drop out when monitors change or a remote session reconnects
                reopen_at = now + 2
                if source_exists(source):
                    try:
                        src = open_source(source)
                        if told_closed:
                            out.put(("recording", ""))
                            told_closed = False
                    except Exception:
                        traceback.print_exc()
                elif not told_closed:
                    told_closed = True
                    out.put(("recording", "The window you were recording has closed, so the video shows its "
                                          "last picture. Audio is still recording."
                             if source["kind"] == "window" else
                             "That screen is disconnected, so the video is paused. Audio is still recording."))
            picture = src.latest() if src is not None else None
            if preview is not None and picture is not None and picture is not previewed and now >= preview_at:
                preview_at, previewed = now + PREVIEW_EVERY, picture
                try:
                    preview.publish(picture)
                except Exception:       # never let the preview end a recording
                    traceback.print_exc()
                    preview = None
            if picture is not None and picture is not shown:
                if container is None:
                    canvas = Canvas(source, picture, long_side, short_side)
                    container = av.open(str(folder / RAW_OPEN), "w", format="mp4", options={
                        "movflags": "+frag_keyframe+empty_moov+default_base_moof",
                        "frag_duration": "2000000", "flush_packets": "1"})
                    stream = add_picture_stream(container, canvas.w, canvas.h, fps, crf)
                    out.put(("recording", ""))
                frame, shown = canvas.frame(picture), picture
            if frame is not None:
                # the first picture also covers the moment before it, so the video starts at 0
                n = 0 if last < 0 else int((now - t0) * fps)
                if n > last:
                    frame.pts, frame.time_base = n, Fraction(1, fps)
                    container.mux(stream.encode(frame))
                    last = n
            elif now - t0 > NO_PICTURE_SECONDS:
                raise RuntimeError("Windows didn't provide a picture of it")
            if stop:
                break
            time.sleep(max(0.005, t0 + (max(last, int((now - t0) * fps)) + 1) / fps - time.monotonic()))
    finally:
        if src is not None:
            src.close()
        if container is not None:
            container.mux(stream.encode(None))
            container.close()


# --------------------------------------------------------------------------- #
# After the recording (background worker)
# --------------------------------------------------------------------------- #
def raw_file(folder) -> Path | None:
    # Look for the open name first. The recorder may rename open -> done at any moment, and checking
    # in the other order could miss both.
    being_written, done = Path(folder) / RAW_OPEN, Path(folder) / RAW_DONE
    was_open = being_written.exists()
    if done.exists():
        return done
    return being_written if was_open else None


def needs_work(meeting: dict) -> bool:
    """True if the video still has to be put together, or doesn't match the trimmed audio."""
    if raw_file(meeting["folder"]):
        return True
    v = meeting.get("video") or {}
    return bool(v.get("file")) and v.get("cut") != meeting.get("kept")


def video_file(meeting: dict) -> Path | None:
    name = (meeting.get("video") or {}).get("file")
    p = Path(meeting["folder"]) / name if name else None
    return p if p and p.exists() else None


class _Mix:
    """Reads the recorded tracks (16 kHz mono WAV) mixed together, a bit at a time."""

    def __init__(self, paths):
        self.files = [wave.open(str(p), "rb") for p in paths]
        for p, f in zip(paths, self.files):
            if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (E.SR, 1, 2):
                raise RuntimeError(f"unexpected audio format in {Path(p).name}")
        self.pos = 0
        self.total = max((f.getnframes() for f in self.files), default=0)

    def read(self, n: int) -> np.ndarray:
        n = min(n, self.total - self.pos)
        mix = np.zeros(max(0, n), dtype=np.int32)
        for f in self.files:
            x = np.frombuffer(f.readframes(n), dtype=np.int16)
            mix[:x.size] += x
        self.pos += n
        return np.clip(mix, -32768, 32767).astype(np.int16)

    def close(self):
        for f in self.files:
            f.close()


class _Sound:
    """Adds the mixed audio to an MP4, kept in step with the picture."""

    def __init__(self, container, wavs):
        import av
        self.av, self.container = av, container
        self.mix = _Mix(wavs)
        self.stream = container.add_stream("aac", rate=AUDIO_RATE, layout="mono") if self.mix.total else None
        if self.stream is not None:
            self.stream.bit_rate = 80_000
            self.resampler = av.AudioResampler(format="fltp", layout="mono", rate=AUDIO_RATE)
            self.fifo = av.AudioFifo()
            self.sent = 0

    def _encode(self, last=False):
        while True:
            f = self.fifo.read(1024, partial=last)
            if f is None:
                return
            f.pts, f.time_base = self.sent, Fraction(1, AUDIO_RATE)
            self.sent += f.samples
            self.container.mux(self.stream.encode(f))
            if last and not self.fifo.samples:
                return

    def up_to(self, seconds: float):
        """Write the sound up to this time."""
        if self.stream is None:
            return
        while self.mix.pos < min(self.mix.total, int(seconds * E.SR)):
            x = self.mix.read(E.SR)
            f = self.av.AudioFrame.from_ndarray(x.reshape(1, -1), format="s16", layout="mono")
            f.sample_rate = E.SR
            f.pts, f.time_base = self.mix.pos - x.size, Fraction(1, E.SR)
            for r in self.resampler.resample(f):
                r.pts = None
                self.fifo.write(r)
            self._encode()

    def finish(self):
        if self.stream is not None:
            self.up_to(self.mix.total / E.SR + 1)
            for r in self.resampler.resample(None):
                r.pts = None
                self.fifo.write(r)
            if self.fifo.samples:
                self._encode(last=True)
            self.container.mux(self.stream.encode(None))
        self.mix.close()


def build(src: Path, wavs, dest: Path, start: float = 0.0, end: float | None = None, progress=None) -> None:
    """Write `dest`: the picture of `src` from start to end, with `wavs` (already cut to match) as sound."""
    import av
    tmp = dest.with_name(dest.stem + ".tmp.mp4")
    try:
        with av.open(str(src)) as inp, av.open(str(tmp), "w", format="mp4",
                                               options={"movflags": "+faststart"}) as out:
            ivs = inp.streams.video[0]
            total = (end if end is not None else
                     max((E.wav_seconds(p) for p in wavs), default=0.0)) or 1.0
            recut = start > 0
            if recut:       # cutting the start exactly means re-encoding the picture
                fps = max(1, round(float(ivs.average_rate or 10)))
                ovs = add_picture_stream(out, ivs.codec_context.width, ivs.codec_context.height, fps, 25)
                ivs.thread_type = "AUTO"
            else:
                ovs = out.add_stream_from_template(ivs)
            sound = _Sound(out, wavs)

            def step(t):
                sound.up_to(t + 0.5)
                if progress:
                    progress(min(1.0, t / max(0.1, total - start)))

            if recut:
                inp.seek(int(start / ivs.time_base), stream=ivs, backward=True)
                held, n_last = None, -1

                def write(frame, n):
                    nonlocal n_last
                    if n > n_last:
                        # the decoder's frame type would force a keyframe where the source had one
                        frame.pict_type = 0
                        frame.pts, frame.time_base = n, Fraction(1, fps)
                        out.mux(ovs.encode(frame))
                        n_last = n
                        step(n / fps)
                for frame in _readable(inp.decode(ivs)):
                    if end is not None and frame.time >= end:
                        break
                    if frame.time <= start:
                        held = frame              # what was on screen at the cut
                        continue
                    if held is not None:
                        write(held, 0)
                        held = None
                    write(frame, int(round((frame.time - start) * fps)))
                if held is not None:
                    write(held, 0)
                out.mux(ovs.encode(None))
            else:
                for packet in _readable(inp.demux(ivs)):
                    if packet.dts is None:
                        continue
                    t = float(packet.pts * packet.time_base)
                    if end is not None and t >= end:
                        break
                    packet.stream = ovs
                    out.mux(packet)
                    step(t)
            sound.finish()
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _readable(items):
    """Everything up to a damaged end (a recording cut off by a crash or power loss)."""
    import av
    items = iter(items)
    while True:
        try:
            item = next(items)
        except StopIteration:
            return
        except av.error.FFmpegError:
            traceback.print_exc()
            return
        yield item


def sync_video(meeting: dict, progress=lambda frac, text: None, wait: float = 30.0) -> None:
    """Make "meeting video.mp4" match the meeting: add the sound, then follow any trimming.
    Does only what's missing. Updates and saves `meeting`."""
    folder = Path(meeting["folder"])
    backup = folder / E.ORIGINAL_DIR
    final, full = folder / E.VIDEO_FILE, backup / E.VIDEO_FILE
    deadline = time.monotonic() + wait
    while (folder / RAW_OPEN).exists() and time.monotonic() < deadline:
        time.sleep(0.2)                 # the recorder is still closing its file
    raw = raw_file(folder)
    if raw:
        wavs = [backup / p.name if (backup / p.name).exists() else p for p in E.recorded_tracks(meeting)]
        build(raw, wavs, final, progress=lambda f: progress(f, "Putting the video together…"))
        meeting["video"] = dict(meeting.get("video") or {}, file=E.VIDEO_FILE, cut=None)
        meeting["video"].pop("error", None)
        if full.exists():
            full.unlink()
        E.write_meeting(meeting)
        raw.unlink()
    v, kept = meeting.get("video") or {}, meeting.get("kept")
    if v.get("file") and v.get("cut") != kept:
        if kept is None:
            if full.exists():
                os.replace(full, final)
        else:
            whole = full if full.exists() else final
            cut = folder / "meeting video.cut.mp4"
            build(whole, E.recorded_tracks(meeting), cut, kept[0], kept[1],
                  progress=lambda f: progress(f, "Cutting the video to match…"))
            if whole is final:
                backup.mkdir(exist_ok=True)
                os.replace(final, full)
            os.replace(cut, final)
        v["cut"] = kept
        v.pop("error", None)
        meeting["video"] = v
        E.write_meeting(meeting)
