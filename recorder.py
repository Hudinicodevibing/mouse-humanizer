"""
Mouse Recording Engine & Safe LocalAppData JSON Serialization.

Records physical DPI-aware mouse movements, clicks (Left/Right/Middle press & release),
and scroll wheel events using `pynput`, storing profiles in `%LOCALAPPDATA%\\MouseHumanizer\\macros`.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from pynput import mouse

from humanizer import enable_dpi_awareness

# Enforce Windows 11 Per-Monitor DPI awareness immediately on import
enable_dpi_awareness()

APP_FOLDER_NAME = "MouseHumanizer"
MACROS_SUBFOLDER = "macros"


def get_macros_directory() -> Path:
    """
    Return `%LOCALAPPDATA%\\MouseHumanizer\\macros`, creating it if missing.
    Guarantees zero UAC permission issues when the app is installed in `Program Files`,
    with a graceful local `macros/` fallback if running inside a restricted OS sandbox.
    """
    override = os.environ.get("MOUSEHUMANIZER_MACROS_DIR")
    if override:
        custom_dir = Path(override)
        custom_dir.mkdir(parents=True, exist_ok=True)
        return custom_dir

    local_app_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_app_data) if local_app_data else (Path.home() / "AppData" / "Local")
    macros_dir = base / APP_FOLDER_NAME / MACROS_SUBFOLDER
    try:
        macros_dir.mkdir(parents=True, exist_ok=True)
        return macros_dir
    except PermissionError:
        fallback_dir = Path(__file__).resolve().parent / MACROS_SUBFOLDER
        fallback_dir.mkdir(parents=True, exist_ok=True)
        return fallback_dir


def sanitize_macro_name(name: str) -> str:
    """Clean a user-provided macro name into a safe Windows filename stem."""
    cleaned = name.strip()
    if cleaned.lower().endswith(".json"):
        cleaned = cleaned[:-5].strip()
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", cleaned)
    cleaned = cleaned.strip(". ")
    if not cleaned:
        cleaned = f"Macro_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    return cleaned


def _normalize_button_name(button: mouse.Button) -> str:
    """Map pynput Button enum to clean string ('left', 'right', 'middle')."""
    if button == mouse.Button.left:
        return "left"
    if button == mouse.Button.right:
        return "right"
    if button == mouse.Button.middle:
        return "middle"
    name = getattr(button, "name", "left").lower()
    return name if name in ("left", "right", "middle") else "left"


class MacroRecorder:
    """
    Thread-safe global mouse recorder with configurable move sampling and JSON profile persistence.
    """

    def __init__(
        self,
        move_min_interval: float = 0.014,
        move_min_distance: float = 3.0,
        ignore_region_callback: Callable[[int, int], bool] | None = None,
        on_event_callback: Callable[[int, float], None] | None = None,
    ) -> None:
        """
        Args:
            move_min_interval: Minimum delta time (s) between consecutive move samples (~70 Hz).
            move_min_distance: Minimum pixel displacement to record a move sample.
            ignore_region_callback: Optional predicate `(x, y) -> bool` returning True if the cursor
                is over the app's own control window (prevents clicking 'Stop' from polluting macros).
            on_event_callback: Optional `(event_count, elapsed_sec)` telemetry hook.
        """
        enable_dpi_awareness()
        self.move_min_interval = move_min_interval
        self.move_min_distance = move_min_distance
        self.ignore_region_callback = ignore_region_callback
        self.on_event_callback = on_event_callback

        self._lock = threading.Lock()
        self._recording = False
        self._listener: mouse.Listener | None = None
        self._events: list[dict] = []
        self._start_perf: float = 0.0
        self._last_event_perf: float = 0.0
        self._last_move_perf: float = 0.0
        self._last_move_xy: tuple[int, int] | None = None
        self._pressed_buttons: set[str] = set()

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._recording

    @property
    def events(self) -> list[dict]:
        with self._lock:
            return [dict(e) for e in self._events]

    @property
    def event_count(self) -> int:
        with self._lock:
            return len(self._events)

    @property
    def elapsed_seconds(self) -> float:
        with self._lock:
            if not self._recording:
                return sum(float(e.get("dt", 0.0)) for e in self._events)
            return max(0.0, time.perf_counter() - self._start_perf)

    def set_events(self, events: list[dict]) -> None:
        """Replace active event buffer (e.g. when loading a saved JSON profile)."""
        with self._lock:
            if self._recording:
                return
            self._events = [dict(e) for e in events]

    def start(self) -> bool:
        """Start capturing global mouse input on a background daemon thread."""
        with self._lock:
            if self._recording:
                return False
            self._events = []
            now = time.perf_counter()
            self._start_perf = now
            self._last_event_perf = now
            self._last_move_perf = 0.0
            self._last_move_xy = None
            self._pressed_buttons.clear()
            self._recording = True

            listener = mouse.Listener(
                on_move=self._on_move,
                on_click=self._on_click,
                on_scroll=self._on_scroll,
            )
            listener.daemon = True
            self._listener = listener

        listener.start()
        return True

    def stop(self, trim_ui_tail: bool = False) -> list[dict]:
        """
        Stop recording and return the captured macro events.
        If `trim_ui_tail=True`, trims trailing move events that entered the app's own UI window.
        """
        listener_to_stop: mouse.Listener | None = None
        with self._lock:
            if not self._recording:
                return [dict(e) for e in self._events]
            self._recording = False
            listener_to_stop = self._listener
            self._listener = None

        if listener_to_stop is not None:
            try:
                listener_to_stop.stop()
            except Exception:
                pass

        with self._lock:
            if trim_ui_tail and self.ignore_region_callback is not None:
                while (
                    self._events
                    and self._events[-1].get("type") == "move"
                    and self._safe_in_ignored_region(
                        int(self._events[-1].get("x", 0)),
                        int(self._events[-1].get("y", 0)),
                    )
                ):
                    self._events.pop()
            result = [dict(e) for e in self._events]
        return result

    def _safe_in_ignored_region(self, x: int, y: int) -> bool:
        if self.ignore_region_callback is None:
            return False
        try:
            return bool(self.ignore_region_callback(x, y))
        except Exception:
            return False

    def _notify_telemetry(self, count: int, elapsed: float) -> None:
        if self.on_event_callback is not None:
            try:
                self.on_event_callback(count, elapsed)
            except Exception:
                pass

    def _on_move(self, x: float, y: float) -> None:
        ix, iy = int(round(x)), int(round(y))
        now = time.perf_counter()
        notify_data: tuple[int, float] | None = None

        with self._lock:
            if not self._recording:
                return
            if self._last_move_xy is not None:
                since_last_move = now - self._last_move_perf
                dist = math.hypot(ix - self._last_move_xy[0], iy - self._last_move_xy[1])
                if since_last_move < self.move_min_interval or dist < self.move_min_distance:
                    return

            dt = 0.0 if not self._events else max(0.0, now - self._last_event_perf)
            self._events.append(
                {
                    "type": "move",
                    "x": ix,
                    "y": iy,
                    "dt": round(dt, 5),
                }
            )
            self._last_event_perf = now
            self._last_move_perf = now
            self._last_move_xy = (ix, iy)
            notify_data = (len(self._events), now - self._start_perf)

        if notify_data is not None:
            self._notify_telemetry(*notify_data)

    def _on_click(self, x: float, y: float, button: mouse.Button, pressed: bool) -> None:
        ix, iy = int(round(x)), int(round(y))
        btn_name = _normalize_button_name(button)

        # Ignore clicks directly on the application's own floating HUD / control bar
        if self._safe_in_ignored_region(ix, iy):
            return

        now = time.perf_counter()
        notify_data: tuple[int, float] | None = None

        with self._lock:
            if not self._recording:
                return

            # Ignore orphaned button-release at very start (e.g. releasing click that started recording)
            if not pressed and btn_name not in self._pressed_buttons:
                return

            if pressed:
                self._pressed_buttons.add(btn_name)
            else:
                self._pressed_buttons.discard(btn_name)

            dt = 0.0 if not self._events else max(0.0, now - self._last_event_perf)
            self._events.append(
                {
                    "type": "click",
                    "x": ix,
                    "y": iy,
                    "button": btn_name,
                    "pressed": bool(pressed),
                    "dt": round(dt, 5),
                }
            )
            self._last_event_perf = now
            self._last_move_xy = (ix, iy)
            notify_data = (len(self._events), now - self._start_perf)

        if notify_data is not None:
            self._notify_telemetry(*notify_data)

    def _on_scroll(self, x: float, y: float, dx: int, dy: int) -> None:
        ix, iy = int(round(x)), int(round(y))
        if self._safe_in_ignored_region(ix, iy):
            return

        now = time.perf_counter()
        notify_data: tuple[int, float] | None = None

        with self._lock:
            if not self._recording:
                return
            dt = 0.0 if not self._events else max(0.0, now - self._last_event_perf)
            self._events.append(
                {
                    "type": "scroll",
                    "x": ix,
                    "y": iy,
                    "dx": int(dx),
                    "dy": int(dy),
                    "dt": round(dt, 5),
                }
            )
            self._last_event_perf = now
            notify_data = (len(self._events), now - self._start_perf)

        if notify_data is not None:
            self._notify_telemetry(*notify_data)

    # -------------------------------------------------------------------------
    # Macro Persistence (%LOCALAPPDATA%\MouseHumanizer\macros\*.json)
    # -------------------------------------------------------------------------
    def list_saved_macros(self) -> list[str]:
        """Return sorted macro profile names (without `.json` suffix)."""
        macros_dir = get_macros_directory()
        return sorted(
            (p.stem for p in macros_dir.glob("*.json") if p.is_file()),
            key=str.lower,
        )

    def save_macro(self, name: str, events: list[dict] | None = None) -> Path:
        """Serialize recorded events to `%LOCALAPPDATA%\\MouseHumanizer\\macros\\<name>.json`."""
        data_events = self.events if events is None else [dict(e) for e in events]
        safe_stem = sanitize_macro_name(name)
        target_path = get_macros_directory() / f"{safe_stem}.json"

        total_duration = round(sum(float(e.get("dt", 0.0)) for e in data_events), 4)
        payload = {
            "version": "1.0",
            "name": safe_stem,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "event_count": len(data_events),
            "duration_sec": total_duration,
            "events": data_events,
        }
        target_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return target_path

    def load_macro(self, name_or_path: str | Path) -> list[dict]:
        """Load macro events from profile name or explicit JSON file path."""
        candidate = Path(name_or_path)
        if not candidate.is_file():
            safe_stem = sanitize_macro_name(str(name_or_path))
            candidate = get_macros_directory() / f"{safe_stem}.json"
        if not candidate.is_file():
            raise FileNotFoundError(f"Macro profile not found: {candidate}")

        raw = json.loads(candidate.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("events"), list):
            loaded = raw["events"]
        elif isinstance(raw, list):
            loaded = raw
        else:
            raise ValueError(f"Invalid macro JSON structure in {candidate.name}")

        validated: list[dict] = []
        for item in loaded:
            if isinstance(item, dict) and "type" in item and "x" in item and "y" in item:
                validated.append(dict(item))

        self.set_events(validated)
        return validated

    def delete_macro(self, name: str) -> bool:
        """Delete a saved macro profile by name."""
        safe_stem = sanitize_macro_name(name)
        target_path = get_macros_directory() / f"{safe_stem}.json"
        if target_path.is_file():
            target_path.unlink()
            return True
        return False
