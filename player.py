"""
Multithreaded Macro Playback Engine, Timer Logic & Global Hotkey Manager.

Executes humanized mouse trajectories using low-latency Win32 `ctypes` (`SetCursorPos` & `SendInput`)
with zero artificial pause overhead, Per-Monitor DPI awareness, pause/resume support, and
instantaneous fail-safe interruption (`ESC` or top-left corner `0,0`).
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import random
import threading
import time
from dataclasses import dataclass
from typing import Callable, Literal, Sequence

from pynput import keyboard

from humanizer import Humanizer, HumanizerConfig, enable_dpi_awareness

# Enforce DPI awareness immediately
enable_dpi_awareness()

# -----------------------------------------------------------------------------
# Win32 SendInput Structures (64-bit & 32-bit Windows ABI compliant)
# -----------------------------------------------------------------------------
INPUT_MOUSE = 0
WHEEL_DELTA = 120

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x01000

ULONG_PTR = ctypes.c_size_t


class POINT(ctypes.Structure):
    _fields_ = [
        ("x", wintypes.LONG),
        ("y", wintypes.LONG),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


_BUTTON_FLAGS: dict[tuple[str, bool], int] = {
    ("left", True): MOUSEEVENTF_LEFTDOWN,
    ("left", False): MOUSEEVENTF_LEFTUP,
    ("right", True): MOUSEEVENTF_RIGHTDOWN,
    ("right", False): MOUSEEVENTF_RIGHTUP,
    ("middle", True): MOUSEEVENTF_MIDDLEDOWN,
    ("middle", False): MOUSEEVENTF_MIDDLEUP,
}


def get_cursor_pos() -> tuple[int, int]:
    """Read physical cursor coordinates via Win32 GetCursorPos."""
    pt = POINT()
    if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
        return (int(pt.x), int(pt.y))
    return (0, 0)


def set_cursor_pos(x: int, y: int) -> None:
    """Move physical cursor directly via Win32 SetCursorPos with zero delay."""
    ctypes.windll.user32.SetCursorPos(int(x), int(y))


def send_mouse_button(button: str, pressed: bool) -> None:
    """Inject mouse button press or release via Win32 SendInput."""
    flag = _BUTTON_FLAGS.get((button.lower(), bool(pressed)))
    if flag is None:
        return
    inp = INPUT(
        type=INPUT_MOUSE,
        union=_INPUT_UNION(
            mi=MOUSEINPUT(
                dx=0,
                dy=0,
                mouseData=0,
                dwFlags=flag,
                time=0,
                dwExtraInfo=0,
            )
        ),
    )
    ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def send_mouse_scroll(dx: int, dy: int) -> None:
    """Inject vertical and/or horizontal mouse wheel steps via Win32 SendInput."""
    if dy != 0:
        signed_data = ctypes.c_ulong(ctypes.c_long(int(dy) * WHEEL_DELTA).value).value
        inp_v = INPUT(
            type=INPUT_MOUSE,
            union=_INPUT_UNION(
                mi=MOUSEINPUT(
                    dx=0,
                    dy=0,
                    mouseData=signed_data,
                    dwFlags=MOUSEEVENTF_WHEEL,
                    time=0,
                    dwExtraInfo=0,
                )
            ),
        )
        ctypes.windll.user32.SendInput(1, ctypes.byref(inp_v), ctypes.sizeof(INPUT))

    if dx != 0:
        signed_h = ctypes.c_ulong(ctypes.c_long(int(dx) * WHEEL_DELTA).value).value
        inp_h = INPUT(
            type=INPUT_MOUSE,
            union=_INPUT_UNION(
                mi=MOUSEINPUT(
                    dx=0,
                    dy=0,
                    mouseData=signed_h,
                    dwFlags=MOUSEEVENTF_HWHEEL,
                    time=0,
                    dwExtraInfo=0,
                )
            ),
        )
        ctypes.windll.user32.SendInput(1, ctypes.byref(inp_h), ctypes.sizeof(INPUT))


# -----------------------------------------------------------------------------
# Playback Configuration & Telemetry Structures
# -----------------------------------------------------------------------------
LoopMode = Literal["duration", "count", "infinite"]
PlayerState = Literal["ready", "playing", "paused", "aborted"]


def parse_mm_ss(text: str, default_seconds: float = 60.0) -> float:
    """Parse 'MM:SS' (or raw seconds 'SS') into total seconds >= 1.0."""
    cleaned = text.strip()
    if not cleaned:
        return default_seconds
    try:
        if ":" in cleaned:
            parts = cleaned.split(":")
            if len(parts) == 2:
                mins = max(0, int(parts[0].strip() or "0"))
                secs = max(0, float(parts[1].strip() or "0"))
                return max(1.0, mins * 60.0 + secs)
            if len(parts) == 3:
                hrs = max(0, int(parts[0].strip() or "0"))
                mins = max(0, int(parts[1].strip() or "0"))
                secs = max(0, float(parts[2].strip() or "0"))
                return max(1.0, hrs * 3600.0 + mins * 60.0 + secs)
        return max(1.0, float(cleaned))
    except ValueError:
        return default_seconds


def format_mm_ss(seconds: float | None) -> str:
    """Format seconds into 'MM:SS' display string."""
    if seconds is None:
        return "--:--"
    clamped = max(0, int(round(seconds)))
    mins, secs = divmod(clamped, 60)
    if mins >= 100:
        hrs, rem_mins = divmod(mins, 60)
        return f"{hrs:02d}:{rem_mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


@dataclass
class PlaybackConfig:
    """Loop mode, duration/count targets, and random inter-loop delay bounds."""

    mode: LoopMode = "infinite"
    duration_seconds: float = 120.0
    loop_count: int = 10
    interval_min: float = 0.5
    interval_max: float = 2.0
    corner_failsafe: bool = True

    def sanitized(self) -> "PlaybackConfig":
        low = max(0.0, float(self.interval_min))
        high = max(low, float(self.interval_max))
        mode_val: LoopMode = (
            self.mode if self.mode in ("duration", "count", "infinite") else "infinite"
        )
        return PlaybackConfig(
            mode=mode_val,
            duration_seconds=max(1.0, float(self.duration_seconds)),
            loop_count=max(1, int(self.loop_count)),
            interval_min=low,
            interval_max=high,
            corner_failsafe=bool(self.corner_failsafe),
        )


@dataclass
class PlayerTelemetry:
    """Immutable telemetry snapshot emitted to the UI thread."""

    state: PlayerState
    current_loop: int
    target_loops: int | None  # None represents Infinite (∞) or Duration mode
    remaining_seconds: float | None
    elapsed_seconds: float
    message: str = ""


class MacroPlayer:
    """
    Daemon-threaded macro playback controller supporting dynamic per-loop humanization,
    Pause/Resume, Duration/LoopCount/Infinite execution, and top-left (0,0) fail-safe.
    """

    FAILSAFE_CORNER_TOLERANCE = 2  # Top-left (0..2, 0..2) triggers emergency hard stop

    def __init__(
        self,
        humanizer: Humanizer | None = None,
        telemetry_callback: Callable[[PlayerTelemetry], None] | None = None,
    ) -> None:
        self.humanizer = humanizer or Humanizer()
        self.telemetry_callback = telemetry_callback

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._resume_event = threading.Event()
        self._resume_event.set()

        self._thread: threading.Thread | None = None
        self._state: PlayerState = "ready"
        self._emergency_triggered = False
        self._last_scripted_pos: tuple[int, int] | None = None

        self._playback_config = PlaybackConfig()
        self._active_elapsed = 0.0
        self._current_loop = 0

    @property
    def state(self) -> PlayerState:
        with self._lock:
            return self._state

    @property
    def is_playing(self) -> bool:
        with self._lock:
            return self._state == "playing"

    @property
    def is_paused(self) -> bool:
        with self._lock:
            return self._state == "paused"

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._state in ("playing", "paused")

    def update_configs(
        self,
        playback_config: PlaybackConfig | None = None,
        humanizer_config: HumanizerConfig | None = None,
    ) -> None:
        """Live-update loop settings and humanizer sliders (applied immediately on next cycle/step)."""
        with self._lock:
            if playback_config is not None:
                self._playback_config = playback_config.sanitized()
            if humanizer_config is not None:
                self.humanizer.update_config(humanizer_config)

    def start(
        self,
        events: Sequence[dict],
        playback_config: PlaybackConfig | None = None,
        humanizer_config: HumanizerConfig | None = None,
    ) -> bool:
        """Launch humanized macro playback on a fresh daemon thread."""
        if not events:
            return False

        self.update_configs(playback_config, humanizer_config)

        with self._lock:
            if self._state in ("playing", "paused"):
                return False
            self._stop_event.clear()
            self._resume_event.set()
            self._emergency_triggered = False
            self._state = "playing"
            self._active_elapsed = 0.0
            self._current_loop = 0
            events_copy = [dict(e) for e in events]

            worker = threading.Thread(
                target=self._run_loop,
                args=(events_copy,),
                name="MouseHumanizer-PlaybackThread",
                daemon=True,
            )
            self._thread = worker

        worker.start()
        return True

    def toggle_play_pause(
        self,
        events: Sequence[dict],
        playback_config: PlaybackConfig | None = None,
        humanizer_config: HumanizerConfig | None = None,
    ) -> PlayerState:
        """F10 handler: Start if idle, Pause if playing, Resume if paused."""
        with self._lock:
            current = self._state

        if current in ("ready", "aborted"):
            started = self.start(events, playback_config, humanizer_config)
            return "playing" if started else "ready"
        if current == "playing":
            self.pause()
            return "paused"
        if current == "paused":
            self.resume()
            return "playing"
        return self.state

    def pause(self) -> None:
        """Pause active playback without losing loop progress or countdown remaining time."""
        with self._lock:
            if self._state != "playing":
                return
            self._state = "paused"
            self._resume_event.clear()
            cfg = self._playback_config
            loop_idx = self._current_loop
            elapsed = self._active_elapsed

        rem = max(0.0, cfg.duration_seconds - elapsed) if cfg.mode == "duration" else None
        target = cfg.loop_count if cfg.mode == "count" else None
        self._emit_telemetry(
            PlayerTelemetry(
                state="paused",
                current_loop=loop_idx,
                target_loops=target,
                remaining_seconds=rem,
                elapsed_seconds=elapsed,
                message="Paused (Press F10 to resume)",
            )
        )

    def resume(self) -> None:
        """Resume paused playback."""
        with self._lock:
            if self._state != "paused":
                return
            self._state = "playing"
            self._last_scripted_pos = get_cursor_pos()
            self._resume_event.set()

    def stop(self, emergency: bool = False, reason: str = "") -> None:
        """Stop playback immediately (non-blocking for UI/hotkey responsiveness)."""
        with self._lock:
            was_running = self._state in ("playing", "paused")
            if emergency:
                self._emergency_triggered = True
            self._stop_event.set()
            self._resume_event.set()  # Unblock thread if currently paused

        if not was_running and emergency:
            self._emit_telemetry(
                PlayerTelemetry(
                    state="aborted",
                    current_loop=0,
                    target_loops=None,
                    remaining_seconds=None,
                    elapsed_seconds=0.0,
                    message=reason or "Emergency Stop (ESC)",
                )
            )

    def _emit_telemetry(self, snapshot: PlayerTelemetry) -> None:
        if self.telemetry_callback is not None:
            try:
                self.telemetry_callback(snapshot)
            except Exception:
                pass

    def _check_corner_failsafe(self, cfg: PlaybackConfig) -> bool:
        """
        Detect if user slammed mouse into top-left corner (0, 0).
        Ignores corner if a macro intentionally scripted that exact coordinate.
        """
        if not cfg.corner_failsafe:
            return False
        cx, cy = get_cursor_pos()
        tol = self.FAILSAFE_CORNER_TOLERANCE
        if 0 <= cx <= tol and 0 <= cy <= tol:
            if self._last_scripted_pos is not None:
                sx, sy = self._last_scripted_pos
                if 0 <= sx <= tol + 2 and 0 <= sy <= tol + 2:
                    return False
            return True
        return False

    def _wait_slice_or_pause(
        self,
        duration: float,
        run_clock_ref: list[float],
        cfg: PlaybackConfig,
    ) -> bool:
        """
        High-precision interruptible sleep supporting instant ESC stop, F10 pause/resume,
        duration-mode expiration, and top-left (0,0) fail-safe polling.

        Returns True to continue playback, False if stopped/expired/aborted.
        `run_clock_ref[0]` tracks last timestamp for accumulating active (unpaused) elapsed time.
        """
        remaining_wait = max(0.0, duration)
        deadline = time.perf_counter() + remaining_wait

        while True:
            if self._stop_event.is_set():
                return False

            # Handle pause state without advancing active duration timer
            if not self._resume_event.is_set():
                now_before_pause = time.perf_counter()
                self._active_elapsed += max(0.0, now_before_pause - run_clock_ref[0])
                leftover = max(0.0, deadline - now_before_pause)

                while not self._resume_event.wait(timeout=0.05):
                    if self._stop_event.is_set():
                        return False

                resumed_at = time.perf_counter()
                run_clock_ref[0] = resumed_at
                deadline = resumed_at + leftover

            now = time.perf_counter()
            self._active_elapsed += max(0.0, now - run_clock_ref[0])
            run_clock_ref[0] = now

            if self._check_corner_failsafe(cfg):
                self._emergency_triggered = True
                self._stop_event.set()
                return False

            if cfg.mode == "duration" and self._active_elapsed >= cfg.duration_seconds:
                return False

            to_sleep = deadline - now
            if to_sleep <= 0.0:
                return True

            if to_sleep > 0.020:
                self._stop_event.wait(timeout=0.015)
            elif to_sleep > 0.002:
                time.sleep(to_sleep * 0.85)
            else:
                # Final sub-2ms spin-yield for smooth 144Hz Bezier pacing
                time.sleep(0)

    def _run_loop(self, raw_events: list[dict]) -> None:
        held_buttons: set[str] = set()
        run_clock = [time.perf_counter()]
        last_ui_tick = 0.0
        finish_message = "Ready"

        try:
            # Move cursor out of (0,0) awareness baseline
            self._last_scripted_pos = get_cursor_pos()

            while not self._stop_event.is_set():
                with self._lock:
                    cfg = self._playback_config
                    self._current_loop += 1
                    loop_num = self._current_loop

                if cfg.mode == "count" and loop_num > cfg.loop_count:
                    loop_num -= 1
                    finish_message = f"Completed {cfg.loop_count} loops"
                    break

                if cfg.mode == "duration" and self._active_elapsed >= cfg.duration_seconds:
                    finish_message = "Timer completed"
                    break

                # Emit telemetry at start of loop
                self._emit_live_status(loop_num, cfg)

                # Generate a brand-new humanized trajectory for THIS loop iteration
                current_cursor = get_cursor_pos()
                humanized_steps = self.humanizer.humanize_events(
                    raw_events,
                    start_cursor=current_cursor,
                )

                aborted_mid_loop = False
                for step in humanized_steps:
                    if self._stop_event.is_set():
                        aborted_mid_loop = True
                        break

                    with self._lock:
                        cfg = self._playback_config

                    step_dt = max(0.0, float(step.get("dt", 0.0)))
                    if step_dt > 0.0 or not self._resume_event.is_set():
                        if not self._wait_slice_or_pause(step_dt, run_clock, cfg):
                            aborted_mid_loop = True
                            break
                    else:
                        now = time.perf_counter()
                        self._active_elapsed += max(0.0, now - run_clock[0])
                        run_clock[0] = now
                        if self._check_corner_failsafe(cfg):
                            self._emergency_triggered = True
                            self._stop_event.set()
                            aborted_mid_loop = True
                            break

                    stype = step.get("type", "move")
                    sx = int(step.get("x", 0))
                    sy = int(step.get("y", 0))

                    if stype == "move":
                        self._last_scripted_pos = (sx, sy)
                        set_cursor_pos(sx, sy)
                    elif stype == "click":
                        self._last_scripted_pos = (sx, sy)
                        set_cursor_pos(sx, sy)
                        btn = str(step.get("button", "left"))
                        pressed = bool(step.get("pressed", True))
                        if pressed:
                            held_buttons.add(btn)
                        else:
                            held_buttons.discard(btn)
                        send_mouse_button(btn, pressed)
                    elif stype == "scroll":
                        self._last_scripted_pos = (sx, sy)
                        set_cursor_pos(sx, sy)
                        send_mouse_scroll(int(step.get("dx", 0)), int(step.get("dy", 0)))

                    # Periodic UI countdown refresh (~8 Hz) during long macros
                    now_tick = time.perf_counter()
                    if now_tick - last_ui_tick >= 0.12:
                        last_ui_tick = now_tick
                        self._emit_live_status(loop_num, cfg)

                if aborted_mid_loop:
                    if cfg.mode == "duration" and self._active_elapsed >= cfg.duration_seconds and not self._emergency_triggered:
                        finish_message = "Timer completed"
                    break

                # Check if final target count reached before sleeping inter-loop interval
                with self._lock:
                    cfg = self._playback_config
                if cfg.mode == "count" and loop_num >= cfg.loop_count:
                    finish_message = f"Completed {cfg.loop_count} loops"
                    break
                if cfg.mode == "duration" and self._active_elapsed >= cfg.duration_seconds:
                    finish_message = "Timer completed"
                    break

                # Randomized Rest Delay between loops (Min .. Max seconds)
                rest_delay = random.uniform(cfg.interval_min, cfg.interval_max)
                if rest_delay > 0.0:
                    rest_end = time.perf_counter() + rest_delay
                    while time.perf_counter() < rest_end:
                        slice_dt = min(0.10, max(0.0, rest_end - time.perf_counter()))
                        if not self._wait_slice_or_pause(slice_dt, run_clock, cfg):
                            if cfg.mode == "duration" and self._active_elapsed >= cfg.duration_seconds and not self._emergency_triggered:
                                finish_message = "Timer completed"
                            break
                        self._emit_live_status(loop_num, cfg, resting=True)
                    if self._stop_event.is_set() or (cfg.mode == "duration" and self._active_elapsed >= cfg.duration_seconds):
                        if cfg.mode == "duration" and self._active_elapsed >= cfg.duration_seconds and not self._emergency_triggered:
                            finish_message = "Timer completed"
                        break

        finally:
            # Fail-safe guarantee: always release any mouse buttons still held down
            for btn in list(held_buttons):
                try:
                    send_mouse_button(btn, False)
                except Exception:
                    pass
            held_buttons.clear()

            with self._lock:
                was_emergency = self._emergency_triggered
                final_state: PlayerState = "aborted" if was_emergency else "ready"
                self._state = final_state
                final_loop = self._current_loop
                final_elapsed = self._active_elapsed
                cfg = self._playback_config

            if was_emergency:
                finish_message = "Emergency Hard Stop triggered!"

            target = cfg.loop_count if cfg.mode == "count" else None
            self._emit_telemetry(
                PlayerTelemetry(
                    state=final_state,
                    current_loop=final_loop,
                    target_loops=target,
                    remaining_seconds=0.0 if cfg.mode == "duration" and not was_emergency else None,
                    elapsed_seconds=final_elapsed,
                    message=finish_message,
                )
            )

    def _emit_live_status(self, loop_num: int, cfg: PlaybackConfig, resting: bool = False) -> None:
        if self._state != "playing":
            return
        rem = (
            max(0.0, cfg.duration_seconds - self._active_elapsed)
            if cfg.mode == "duration"
            else None
        )
        target = cfg.loop_count if cfg.mode == "count" else None
        msg = "Resting between loops..." if resting else "Press ESC to abort"
        self._emit_telemetry(
            PlayerTelemetry(
                state="playing",
                current_loop=loop_num,
                target_loops=target,
                remaining_seconds=rem,
                elapsed_seconds=self._active_elapsed,
                message=msg,
            )
        )


class GlobalHotkeyManager:
    """
    Daemon-threaded global hotkey listener for:
      - F9:  Start / Stop Recording
      - F10: Start / Pause Playback
      - ESC: Emergency Hard Stop
    Includes key-repeat deduplication so holding a key does not rapid-toggle state.
    """

    def __init__(
        self,
        on_f9: Callable[[], None],
        on_f10: Callable[[], None],
        on_esc: Callable[[], None],
    ) -> None:
        self.on_f9 = on_f9
        self.on_f10 = on_f10
        self.on_esc = on_esc

        self._listener: keyboard.Listener | None = None
        self._pressed_keys: set[keyboard.Key] = set()
        self._lock = threading.Lock()

    def start(self) -> None:
        with self._lock:
            if self._listener is not None:
                return
            listener = keyboard.Listener(
                on_press=self._handle_press,
                on_release=self._handle_release,
            )
            listener.daemon = True
            self._listener = listener
        listener.start()

    def stop(self) -> None:
        with self._lock:
            listener = self._listener
            self._listener = None
            self._pressed_keys.clear()
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                pass

    def _handle_press(self, key: keyboard.Key | keyboard.KeyCode | None) -> None:
        if key not in (keyboard.Key.f9, keyboard.Key.f10, keyboard.Key.esc):
            return

        with self._lock:
            if key in self._pressed_keys:
                return  # Ignore OS key-repeat while held
            self._pressed_keys.add(key)

        try:
            if key == keyboard.Key.f9:
                self.on_f9()
            elif key == keyboard.Key.f10:
                self.on_f10()
            elif key == keyboard.Key.esc:
                self.on_esc()
        except Exception:
            pass

    def _handle_release(self, key: keyboard.Key | keyboard.KeyCode | None) -> None:
        if key in (keyboard.Key.f9, keyboard.Key.f10, keyboard.Key.esc):
            with self._lock:
                self._pressed_keys.discard(key)
