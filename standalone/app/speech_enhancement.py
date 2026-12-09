"""Optional offline speech denoising using the pinned Hush native runtime."""
import array
import ctypes
import math
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import wave

MODEL_VERSION = "hush-v1.0.0"
CACHE_VERSION = f"{MODEL_VERSION}-aligned"
# The pinned 16 kHz model uses a 320-sample FFT and a 160-sample hop.
# Its streaming output trails the input by one hop (10 ms).
_MODEL_HOP = 160
_ORIGINAL_MIX = 0.10


class EnhancementCancelled(Exception):
    """Raised when the user cancels local enhancement."""


def _check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise EnhancementCancelled("Speech enhancement was cancelled.")


def _report(progress, value):
    if progress:
        progress(max(0, min(100, int(value))))


def _is_supported_wav(path):
    try:
        with wave.open(str(path), "rb") as source:
            return (source.getcomptype() == "NONE" and source.getnchannels() == 1
                    and source.getsampwidth() == 2 and source.getframerate() == 16000)
    except (wave.Error, OSError):
        return False


def _convert_to_mono_16k(source, output, app_dir, cancel, progress):
    """Decode/transcode with VLC's file-output pipeline instead of realtime audio callbacks.

    Audio-memory callbacks run on VLC's playback clock, so a 90-minute recording
    could spend at least 90 minutes just converting before denoising even begins.
    The sout pipeline writes 16 kHz mono PCM directly and disables audio-clock sync.
    """
    from engine import VLC
    decoder = None
    duration_seconds = 0.0
    try:
        _check_cancel(cancel)
        decoder = VLC(options=('--aout=dummy',))
        destination = pathlib.Path(output).resolve().as_posix()
        sout = f':sout=#transcode{{acodec=s16l,channels=1,samplerate=16000}}:std{{access=file,mux=wav,dst="{destination}"}}'
        decoder.load(source, media_options=(sout, ':sout-transcode-audio-sync=0', ':no-sout-video'))
        if decoder.lib.libvlc_media_player_play(decoder.player) < 0:
            raise RuntimeError("VLC could not start audio conversion.")
        started = time.monotonic()
        while True:
            _check_cancel(cancel)
            state = decoder.state()
            if state["status"] == "ended":
                break
            if state["status"] == "error":
                raise RuntimeError("VLC could not decode this recording for speech enhancement.")
            if state["status"] == "stopped" and time.monotonic() - started > 2:
                raise RuntimeError("VLC stopped before audio conversion finished.")
            duration = state.get("duration", 0)
            duration_seconds = max(duration_seconds, float(duration or 0))
            position = state.get("position", 0)
            if duration > 0 and progress:
                _report(progress, min(9, round(9 * position / duration)))
            time.sleep(.03)
    finally:
        if decoder:
            decoder.close()
            if getattr(decoder, 'dll_directory', None):
                decoder.dll_directory.close();decoder.dll_directory=None
    if not output.is_file() or output.stat().st_size <= 44:
        raise RuntimeError("VLC could not create the converted WAV for speech enhancement.")
    if not _is_supported_wav(output):
        raise RuntimeError("VLC conversion did not produce the expected 16 kHz mono WAV.")
    # Some VLC muxers close a few milliseconds before the source duration.
    # Pad a short tail with silence rather than silently trimming the shiur.
    target_frames = round(duration_seconds * 16000)
    if target_frames > 0:
        with wave.open(str(output), "rb") as converted:
            params = converted.getparams()
            actual_frames = params.nframes
        missing = target_frames - actual_frames
        if 0 < missing <= 16000:
            padded = output.with_name(output.name + ".padded")
            with wave.open(str(output), "rb") as source_wav, wave.open(str(padded), "wb") as target_wav:
                target_wav.setnchannels(source_wav.getnchannels())
                target_wav.setsampwidth(source_wav.getsampwidth())
                target_wav.setframerate(source_wav.getframerate())
                remaining = actual_frames
                while remaining:
                    _check_cancel(cancel)
                    chunk = min(32768, remaining)
                    target_wav.writeframesraw(source_wav.readframes(chunk))
                    remaining -= chunk
                target_wav.writeframesraw(b"\x00" * missing * params.nchannels * params.sampwidth)
            os.replace(padded, output)
    _report(progress, 10)

def _bind(lib, name, result, args):
    function = getattr(lib, name)
    function.restype = result
    function.argtypes = args
    return function


def _blend_sample(original, enhanced):
    """Keep a little original speech and fall back to it for invalid model output."""
    if not math.isfinite(enhanced):
        return original
    wet = max(-1.0, min(1.0, enhanced)) * 32768
    mixed = round(wet * (1 - _ORIGINAL_MIX) + original * _ORIGINAL_MIX)
    return max(-32768, min(32767, mixed))


def _process_wav(source_path, output_path, library_path, model_path, cancel, progress, strength_db=20.0, timings=None):
    if not _is_supported_wav(source_path):
        raise ValueError("Speech engine input must be uncompressed 16-bit mono 16 kHz WAV.")
    dll_directory = None
    model = None
    session = None
    lib = None
    try:
        if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
            dll_directory = os.add_dll_directory(str(pathlib.Path(library_path).resolve().parent))
        lib = ctypes.CDLL(str(library_path))
        _bind(lib, "weya_nc_model_load_from_path", ctypes.c_void_p, [ctypes.c_char_p])
        _bind(lib, "weya_nc_model_free", None, [ctypes.c_void_p])
        _bind(lib, "weya_nc_session_create", ctypes.c_void_p,
              [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_float])
        _bind(lib, "weya_nc_session_free", None, [ctypes.c_void_p])
        _bind(lib, "weya_nc_get_frame_length", ctypes.c_size_t, [ctypes.c_void_p])
        _bind(lib, "weya_nc_process_frame", ctypes.c_float,
              [ctypes.c_void_p, ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_float)])
        model = lib.weya_nc_model_load_from_path(os.fsencode(model_path))
        if not model:
            raise RuntimeError("The offline speech model could not be loaded.")
        session = lib.weya_nc_session_create(model, 16000, ctypes.c_float(max(10.0, min(60.0, float(strength_db)))))
        if not session:
            raise RuntimeError("The offline speech processor could not start.")
        frame_length = int(lib.weya_nc_get_frame_length(session))
        if frame_length != _MODEL_HOP:
            raise RuntimeError("The speech processor returned an unsupported frame size.")
        input_buffer = (ctypes.c_float * frame_length)()
        output_buffer = (ctypes.c_float * frame_length)()
        last_progress = -1
        def report(value):
            nonlocal last_progress
            value = max(0, min(100, int(value)))
            if value != last_progress:
                last_progress = value
                _report(progress, value)
        with wave.open(str(source_path), "rb") as src:
            total = src.getnframes()
            if total <= 0:
                raise ValueError("This recording contains no audio.")
            with wave.open(str(output_path), "wb") as dst:
                dst.setnchannels(1)
                dst.setsampwidth(2)
                dst.setframerate(16000)
                frame_bytes = frame_length * 2
                done = 0
                previous_samples = array.array("h")
                # The final silent input frame drains the last real samples.
                # Keep a single input frame so the original and cleaned audio
                # are mixed at the same position without buffering the file.
                for offset in range(0, total + frame_length, frame_length):
                    _check_cancel(cancel)
                    valid = min(frame_length, max(0, total - offset))
                    raw = src.readframes(valid) if valid else b""
                    if len(raw) != valid * 2:
                        raise ValueError("This recording ends before the WAV header's declared duration.")
                    samples = array.array("h")
                    samples.frombytes(raw.ljust(frame_bytes, b"\x00"))
                    if sys.byteorder != "little":
                        samples.byteswap()
                    frame_started = time.perf_counter()
                    floats = array.array("f", (sample / 32768.0 for sample in samples))
                    if floats.itemsize != ctypes.sizeof(ctypes.c_float):
                        raise RuntimeError("This system does not support the expected 32-bit float audio buffer.")
                    ctypes.memmove(input_buffer, floats.buffer_info()[0], frame_length * ctypes.sizeof(ctypes.c_float))
                    lib.weya_nc_process_frame(session, input_buffer, output_buffer)

                    cleaned = array.array("h", (
                        _blend_sample(original, enhanced)
                        for original, enhanced in zip(previous_samples, output_buffer)
                    ))
                    previous_samples = samples[:valid]
                    if timings is not None:
                        timings["denoising_frame_seconds"] = timings.get("denoising_frame_seconds", 0.0) + time.perf_counter() - frame_started
                    if not cleaned:
                        continue
                    if sys.byteorder != "little":
                        cleaned.byteswap()
                    write_started = time.perf_counter()
                    dst.writeframesraw(cleaned.tobytes())
                    if timings is not None:
                        timings["output_write_seconds"] = timings.get("output_write_seconds", 0.0) + time.perf_counter() - write_started
                    done += len(cleaned)
                    report(10 + round(85 * done / total))
        report(98)
    finally:
        if session and lib:
            lib.weya_nc_session_free(session)
        if model and lib:
            lib.weya_nc_model_free(model)
        if dll_directory:
            dll_directory.close()


def enhance_file(source, output, app_dir, cancel=None, progress=None, strength_db=20.0):
    """Create a new enhanced WAV; never write to or replace the source recording."""
    source = pathlib.Path(source).resolve()
    output = pathlib.Path(output).resolve()
    app_dir = pathlib.Path(app_dir).resolve()
    if not source.is_file():
        raise FileNotFoundError("The source recording is no longer available.")
    if source == output:
        raise ValueError("Enhanced output must be separate from the original recording.")
    library = app_dir / "runtime" / "speech" / "weya_nc.dll"
    model = app_dir / "runtime" / "speech" / "advanced_dfnet16k_model_best_onnx.tar.gz"
    if not library.is_file() or not model.is_file():
        raise RuntimeError("The offline speech engine is missing. Repair or reinstall Shiur Player.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="shiur-speech-", dir=str(output.parent)) as temporary:
        temporary = pathlib.Path(temporary)
        converted = source if _is_supported_wav(source) else temporary / "input.wav"
        if converted != source:
            _convert_to_mono_16k(source, converted, app_dir, cancel, progress)
        _check_cancel(cancel)
        processed = temporary / "enhanced.wav"
        _process_wav(converted, processed, library, model, cancel, progress, strength_db)
        _check_cancel(cancel)
        with wave.open(str(processed), "rb") as result:
            if result.getnframes() <= 0 or result.getframerate() != 16000 or result.getnchannels() != 1:
                raise RuntimeError("The speech processor produced an invalid audio file.")
        os.replace(processed, output)
    _report(progress, 100)
    return output
