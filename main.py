"""
MouseHumanizer — Windows 11 Fluent Design Desktop Application & Compact Mini-HUD.

Entry point combining:
- Custom Windows 11 Fluent Dark Mode UI (`#202020` base, `#2B2B2B` elevated cards, `#60CDFF` accent)
- Native DWM rounded corners, dark border, Always-on-Top pin & 260x60 px Mini-HUD collapse pill
- Live Path Preview Canvas (360x120 px) rendering recorded grey paths + live blue Bezier simulations
- Thread-safe orchestration of MacroRecorder, Humanizer, MacroPlayer, and GlobalHotkeyManager
"""

from __future__ import annotations

import ctypes
import math
import os
import queue
import sys
import tkinter as tk
from pathlib import Path
from typing import Any

from humanizer import Humanizer, HumanizerConfig, enable_dpi_awareness

# Enforce Windows 11 Per-Monitor DPI awareness BEFORE importing/initializing CustomTkinter
enable_dpi_awareness()

import customtkinter as ctk  # noqa: E402
from PIL import Image  # noqa: E402

from player import (  # noqa: E402
    GlobalHotkeyManager,
    LoopMode,
    MacroPlayer,
    PlaybackConfig,
    PlayerTelemetry,
    format_mm_ss,
    parse_mm_ss,
)
from recorder import MacroRecorder, get_macros_directory, sanitize_macro_name  # noqa: E402

# -----------------------------------------------------------------------------
# Windows 11 Fluent Dark Theme Palette
# -----------------------------------------------------------------------------
COLOR_BG_BASE = "#202020"
COLOR_BG_TITLEBAR = "#1A1A1A"
COLOR_CARD_BG = "#2B2B2B"
COLOR_CARD_BORDER = "#383838"
COLOR_SURFACE_INPUT = "#1C1C1C"
COLOR_CANVAS_BG = "#161616"
COLOR_CANVAS_GRID = "#232323"
COLOR_TELEMETRY_BG = "#181818"

COLOR_ACCENT_BLUE = "#60CDFF"
COLOR_ACCENT_HOVER = "#47B8ED"
COLOR_ACCENT_TEXT_DARK = "#081621"
COLOR_BADGE_BG = "#1E2E38"

COLOR_REC_RED = "#FF4D4D"
COLOR_REC_RED_DIM = "#7A2222"
COLOR_REC_HOVER = "#E03E3E"
COLOR_READY_GREEN = "#4CC38A"
COLOR_PAUSE_AMBER = "#F7C948"

COLOR_TEXT_PRIMARY = "#F3F3F3"
COLOR_TEXT_SECONDARY = "#9E9E9E"
COLOR_TEXT_MUTED = "#727272"
COLOR_BTN_NEUTRAL = "#353535"
COLOR_BTN_NEUTRAL_HOVER = "#424242"
COLOR_CLOSE_HOVER = "#C42B1C"

FULL_WIDTH = 400
FULL_HEIGHT = 680
HUD_WIDTH = 260
HUD_HEIGHT = 60


def resource_path(relative_path: str) -> Path:
    """Resolve bundled asset path for both source execution and PyInstaller `--onedir` bundle."""
    base_candidates: list[Path] = []
    if hasattr(sys, "_MEIPASS"):
        base_candidates.append(Path(getattr(sys, "_MEIPASS")))
    base_candidates.append(Path(sys.executable).resolve().parent)
    base_candidates.append(Path(__file__).resolve().parent)

    for base in base_candidates:
        candidate = base / relative_path
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parent / relative_path


def apply_win11_dwm_styling(hwnd: int) -> None:
    """
    Apply native Windows 11 DWM rounded corners (DWMWCP_ROUND), dark mode immersion,
    subtle #383838 border, and taskbar visibility to a custom-titlebar window.
    """
    if sys.platform != "win32" or not hwnd:
        return
    try:
        dwmapi = ctypes.windll.dwmapi
        user32 = ctypes.windll.user32

        # Ensure top-level HWND
        parent = user32.GetParent(hwnd)
        target_hwnd = parent if parent else hwnd

        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        dark_mode = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(
            target_hwnd, 20, ctypes.byref(dark_mode), ctypes.sizeof(dark_mode)
        )

        # DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2
        corner_pref = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(
            target_hwnd, 33, ctypes.byref(corner_pref), ctypes.sizeof(corner_pref)
        )

        # DWMWA_BORDER_COLOR = 34 (COLORREF 0x00BBGGRR -> 0x00383838)
        border_color = ctypes.c_int(0x00383838)
        dwmapi.DwmSetWindowAttribute(
            target_hwnd, 34, ctypes.byref(border_color), ctypes.sizeof(border_color)
        )

        # Keep window visible on Windows 11 Taskbar even with overrideredirect(True)
        GWL_EXSTYLE = -20
        WS_EX_APPWINDOW = 0x00040000
        WS_EX_TOOLWINDOW = 0x00000080
        ex_style = user32.GetWindowLongW(target_hwnd, GWL_EXSTYLE)
        new_style = (ex_style | WS_EX_APPWINDOW) & ~WS_EX_TOOLWINDOW
        if new_style != ex_style:
            user32.SetWindowLongW(target_hwnd, GWL_EXSTYLE, new_style)
    except Exception:
        pass


class MouseHumanizerApp(ctk.CTk):
    """Main Windows 11 Fluent Desktop Window & Collapsible Mini-HUD Controller."""

    def __init__(self) -> None:
        super().__init__(fg_color=COLOR_BG_BASE)

        ctk.set_appearance_mode("dark")
        self.title("MouseHumanizer")
        self.geometry(f"{FULL_WIDTH}x{FULL_HEIGHT}+120+90")
        self.resizable(False, False)

        # Window icon setup
        self._icon_path = resource_path("assets/app_icon.ico")
        self._title_icon_ctk: ctk.CTkImage | None = None
        if self._icon_path.is_file():
            try:
                self.iconbitmap(str(self._icon_path))
            except Exception:
                pass
            try:
                pil_icon = Image.open(self._icon_path)
                self._title_icon_ctk = ctk.CTkImage(
                    light_image=pil_icon,
                    dark_image=pil_icon,
                    size=(16, 16),
                )
            except Exception:
                self._title_icon_ctk = None

        # Enable borderless custom title bar with native Windows 11 DWM rounded corners
        self._use_custom_chrome = sys.platform == "win32"
        if self._use_custom_chrome:
            self.overrideredirect(True)

        # Application state
        self._always_on_top = False
        self._mini_hud_active = False
        self._minimizing_to_taskbar = False
        self._drag_offset_x = 0
        self._drag_offset_y = 0
        self._pulse_phase = 0.0
        self._window_rect_physical: tuple[int, int, int, int] = (0, 0, 0, 0)
        self._active_status: str = "ready"  # ready | recording | playing | paused | aborted
        self._ui_queue: queue.Queue[tuple[str, Any]] = queue.Queue()

        # Typography (Windows 11 Segoe UI Variable / Segoe UI fallback)
        font_family = "Segoe UI Variable Display" if sys.platform == "win32" else "Segoe UI"
        self.font_title = ctk.CTkFont(family=font_family, size=12, weight="bold")
        self.font_card_title = ctk.CTkFont(family=font_family, size=13, weight="bold")
        self.font_subtitle = ctk.CTkFont(family="Segoe UI", size=11)
        self.font_body = ctk.CTkFont(family="Segoe UI", size=12)
        self.font_badge = ctk.CTkFont(family="Consolas", size=11, weight="bold")
        self.font_mono = ctk.CTkFont(family="Consolas", size=12, weight="bold")
        self.font_small = ctk.CTkFont(family="Segoe UI", size=10)

        # Core Engines
        self.humanizer = Humanizer(
            HumanizerConfig(
                curve_deviation=35.0,
                jitter_radius=5.0,
                speed_variance=15.0,
                micro_overshoot=True,
            )
        )
        self.recorder = MacroRecorder(
            ignore_region_callback=self._is_point_inside_app_window,
            on_event_callback=self._on_recorder_telemetry_bg,
        )
        self.player = MacroPlayer(
            humanizer=self.humanizer,
            telemetry_callback=self._on_player_telemetry_bg,
        )
        self.hotkeys = GlobalHotkeyManager(
            on_f9=lambda: self._ui_queue.put(("hotkey_f9", None)),
            on_f10=lambda: self._ui_queue.put(("hotkey_f10", None)),
            on_esc=self._on_esc_hotkey_bg,
        )

        # Build both UI shells (Full Fluent View & Compact 260x60 Mini-HUD Pill)
        self._build_full_ui()
        self._build_mini_hud_ui()

        self.bind("<Configure>", self._on_window_configure)
        self.bind("<Map>", self._on_window_map)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        # Initial population & background threads startup
        self._refresh_macro_dropdown()
        self._sync_humanizer_from_sliders(redraw=True)
        self.hotkeys.start()

        # Apply Win11 DWM rounded corners after HWND realization & start 40ms UI heartbeat
        self.after(30, self._post_init_dwm)
        self.after(40, self._heartbeat_tick)

    # -------------------------------------------------------------------------
    # Window Chrome, DWM Styling, Dragging & Geometry Bounds
    # -------------------------------------------------------------------------
    def _post_init_dwm(self) -> None:
        if self._use_custom_chrome:
            apply_win11_dwm_styling(self.winfo_id())
        self._update_cached_window_rect()

    def _on_window_configure(self, _event: tk.Event | None = None) -> None:
        self._update_cached_window_rect()

    def _on_window_map(self, _event: tk.Event | None = None) -> None:
        if self._minimizing_to_taskbar and self.state() == "normal":
            self._minimizing_to_taskbar = False
            if self._use_custom_chrome:
                self.overrideredirect(True)
                self.after(20, self._post_init_dwm)

    def _update_cached_window_rect(self) -> None:
        try:
            rx = int(self.winfo_rootx())
            ry = int(self.winfo_rooty())
            rw = int(self.winfo_width())
            rh = int(self.winfo_height())
            self._window_rect_physical = (rx, ry, rx + rw, ry + rh)
        except Exception:
            pass

    def _is_point_inside_app_window(self, x: int, y: int) -> bool:
        """Thread-safe check used by MacroRecorder to ignore clicks on our own control UI."""
        x1, y1, x2, y2 = self._window_rect_physical
        return x1 <= x <= x2 and y1 <= y <= y2

    def _start_window_drag(self, event: tk.Event) -> None:
        self._drag_offset_x = event.x_root - self.winfo_x()
        self._drag_offset_y = event.y_root - self.winfo_y()

    def _do_window_drag(self, event: tk.Event) -> None:
        nx = event.x_root - self._drag_offset_x
        ny = event.y_root - self._drag_offset_y
        self.geometry(f"+{nx}+{ny}")

    def _bind_draggable(self, widget: tk.Widget) -> None:
        widget.bind("<ButtonPress-1>", self._start_window_drag, add="+")
        widget.bind("<B1-Motion>", self._do_window_drag, add="+")

    def _minimize_window(self) -> None:
        if self._use_custom_chrome:
            self._minimizing_to_taskbar = True
            self.overrideredirect(False)
        self.iconify()

    def _toggle_always_on_top(self) -> None:
        self._always_on_top = not self._always_on_top
        effective_top = self._always_on_top or self._mini_hud_active
        self.attributes("-topmost", effective_top)
        if self._always_on_top:
            self.pin_btn.configure(
                fg_color=COLOR_ACCENT_BLUE,
                text_color=COLOR_ACCENT_TEXT_DARK,
                hover_color=COLOR_ACCENT_HOVER,
            )
        else:
            self.pin_btn.configure(
                fg_color="transparent",
                text_color=COLOR_TEXT_SECONDARY,
                hover_color=COLOR_BTN_NEUTRAL,
            )

    def toggle_mini_hud(self) -> None:
        """Switch seamlessly between Full Fluent Window (400x680) and Mini-HUD Pill (260x60)."""
        cur_x = self.winfo_x()
        cur_y = self.winfo_y()

        if not self._mini_hud_active:
            self._mini_hud_active = True
            self.full_root.pack_forget()
            self.geometry(f"{HUD_WIDTH}x{HUD_HEIGHT}+{cur_x}+{cur_y}")
            self.hud_root.pack(fill="both", expand=True)
            self.attributes("-topmost", True)
        else:
            self._mini_hud_active = False
            self.hud_root.pack_forget()
            self.geometry(f"{FULL_WIDTH}x{FULL_HEIGHT}+{cur_x}+{cur_y}")
            self.full_root.pack(fill="both", expand=True)
            self.attributes("-topmost", self._always_on_top)
            self.after(30, self._redraw_preview_canvas)

        if self._use_custom_chrome:
            self.after(20, self._post_init_dwm)

    # -------------------------------------------------------------------------
    # UI Construction: Full Fluent View (400x680 px)
    # -------------------------------------------------------------------------
    def _build_full_ui(self) -> None:
        self.full_root = ctk.CTkFrame(
            self,
            fg_color=COLOR_BG_BASE,
            corner_radius=0,
        )
        self.full_root.pack(fill="both", expand=True)

        # 0. Custom Fluent Title Bar
        self.title_bar = ctk.CTkFrame(
            self.full_root,
            height=34,
            fg_color=COLOR_BG_TITLEBAR,
            corner_radius=0,
        )
        self.title_bar.pack(fill="x", padx=0, pady=(0, 6))
        self.title_bar.pack_propagate(False)
        self._bind_draggable(self.title_bar)

        self.title_label = ctk.CTkLabel(
            self.title_bar,
            text="  MouseHumanizer" if self._title_icon_ctk else "MouseHumanizer",
            image=self._title_icon_ctk,
            compound="left",
            font=self.font_title,
            text_color=COLOR_TEXT_PRIMARY,
        )
        self.title_label.pack(side="left", padx=(12, 6))
        self._bind_draggable(self.title_label)

        # Custom Title Bar Controls (Right to Left: Close, Minimize, Mini-HUD, Pin)
        self.close_btn = ctk.CTkButton(
            self.title_bar,
            text="✕",
            width=34,
            height=26,
            corner_radius=6,
            fg_color="transparent",
            hover_color=COLOR_CLOSE_HOVER,
            text_color=COLOR_TEXT_SECONDARY,
            font=self.font_body,
            command=self.on_close,
        )
        self.close_btn.pack(side="right", padx=(2, 4), pady=4)

        self.min_btn = ctk.CTkButton(
            self.title_bar,
            text="─",
            width=30,
            height=26,
            corner_radius=6,
            fg_color="transparent",
            hover_color=COLOR_BTN_NEUTRAL,
            text_color=COLOR_TEXT_SECONDARY,
            font=self.font_body,
            command=self._minimize_window,
        )
        self.min_btn.pack(side="right", padx=1, pady=4)

        self.hud_toggle_btn = ctk.CTkButton(
            self.title_bar,
            text="❐ HUD",
            width=54,
            height=24,
            corner_radius=6,
            fg_color=COLOR_BTN_NEUTRAL,
            hover_color=COLOR_BTN_NEUTRAL_HOVER,
            text_color=COLOR_TEXT_PRIMARY,
            font=self.font_small,
            command=self.toggle_mini_hud,
        )
        self.hud_toggle_btn.pack(side="right", padx=(2, 4), pady=4)

        self.pin_btn = ctk.CTkButton(
            self.title_bar,
            text="📌",
            width=30,
            height=24,
            corner_radius=6,
            fg_color="transparent",
            hover_color=COLOR_BTN_NEUTRAL,
            text_color=COLOR_TEXT_SECONDARY,
            font=self.font_body,
            command=self._toggle_always_on_top,
        )
        self.pin_btn.pack(side="right", padx=2, pady=4)

        # 1. Floating Action Header Card
        self.action_card = self._create_fluent_card(self.full_root)
        self.action_card.pack(fill="x", padx=12, pady=(0, 6))

        top_action_row = ctk.CTkFrame(self.action_card, fg_color="transparent")
        top_action_row.pack(fill="x", padx=10, pady=(8, 5))

        # Glowing Status Indicator Dot + Label
        status_box = ctk.CTkFrame(top_action_row, fg_color="transparent")
        status_box.pack(side="left")

        self.status_dot_canvas = tk.Canvas(
            status_box,
            width=18,
            height=18,
            bg=COLOR_CARD_BG,
            highlightthickness=0,
            bd=0,
        )
        self.status_dot_canvas.pack(side="left", padx=(0, 5))
        self._dot_halo_id = self.status_dot_canvas.create_oval(1, 1, 17, 17, fill="#264D3B", outline="")
        self._dot_core_id = self.status_dot_canvas.create_oval(5, 5, 13, 13, fill=COLOR_READY_GREEN, outline="")

        self.status_text_lbl = ctk.CTkLabel(
            status_box,
            text="Ready",
            font=self.font_card_title,
            text_color=COLOR_TEXT_PRIMARY,
        )
        self.status_text_lbl.pack(side="left")

        # Play (F10) & Record (F9) Primary Action Buttons
        self.play_btn = ctk.CTkButton(
            top_action_row,
            text="▶ Play (F10)",
            width=114,
            height=30,
            corner_radius=7,
            fg_color=COLOR_ACCENT_BLUE,
            hover_color=COLOR_ACCENT_HOVER,
            text_color=COLOR_ACCENT_TEXT_DARK,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self.handle_play_pause_click,
        )
        self.play_btn.pack(side="right", padx=(6, 0))

        self.record_btn = ctk.CTkButton(
            top_action_row,
            text="● Record (F9)",
            width=114,
            height=30,
            corner_radius=7,
            fg_color=COLOR_BTN_NEUTRAL,
            hover_color=COLOR_BTN_NEUTRAL_HOVER,
            text_color=COLOR_TEXT_PRIMARY,
            border_width=1,
            border_color="#484848",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self.handle_record_click_ui,
        )
        self.record_btn.pack(side="right")

        # Quick Save/Load Macro Profile Row
        profile_row = ctk.CTkFrame(self.action_card, fg_color="transparent")
        profile_row.pack(fill="x", padx=10, pady=(0, 8))

        self.profile_combo = ctk.CTkComboBox(
            profile_row,
            values=["Default_Profile"],
            height=28,
            corner_radius=6,
            fg_color=COLOR_SURFACE_INPUT,
            border_color=COLOR_CARD_BORDER,
            border_width=1,
            button_color=COLOR_BTN_NEUTRAL,
            button_hover_color=COLOR_BTN_NEUTRAL_HOVER,
            dropdown_fg_color="#252525",
            dropdown_hover_color="#353535",
            text_color=COLOR_TEXT_PRIMARY,
            font=self.font_subtitle,
            command=self._on_profile_selected,
        )
        self.profile_combo.set("Macro_Profile_1")
        self.profile_combo.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.save_btn = ctk.CTkButton(
            profile_row,
            text="Save",
            width=52,
            height=28,
            corner_radius=6,
            fg_color=COLOR_BTN_NEUTRAL,
            hover_color=COLOR_BTN_NEUTRAL_HOVER,
            text_color=COLOR_TEXT_PRIMARY,
            font=self.font_subtitle,
            command=self._save_current_profile,
        )
        self.save_btn.pack(side="left", padx=(0, 4))

        self.load_btn = ctk.CTkButton(
            profile_row,
            text="Load",
            width=52,
            height=28,
            corner_radius=6,
            fg_color=COLOR_BTN_NEUTRAL,
            hover_color=COLOR_BTN_NEUTRAL_HOVER,
            text_color=COLOR_TEXT_PRIMARY,
            font=self.font_subtitle,
            command=self._load_selected_profile,
        )
        self.load_btn.pack(side="left", padx=(0, 4))

        self.folder_btn = ctk.CTkButton(
            profile_row,
            text="📁",
            width=30,
            height=28,
            corner_radius=6,
            fg_color=COLOR_BTN_NEUTRAL,
            hover_color=COLOR_BTN_NEUTRAL_HOVER,
            text_color=COLOR_TEXT_SECONDARY,
            font=self.font_subtitle,
            command=self._open_macros_folder,
        )
        self.folder_btn.pack(side="left")

        # 2. Live Path Preview Canvas Card (360x120 px Mini Visualizer)
        self.preview_card = self._create_fluent_card(self.full_root)
        self.preview_card.pack(fill="x", padx=12, pady=(0, 6))

        preview_hdr = ctk.CTkFrame(self.preview_card, fg_color="transparent")
        preview_hdr.pack(fill="x", padx=10, pady=(6, 4))

        ctk.CTkLabel(
            preview_hdr,
            text="◈  Live Path Preview",
            font=self.font_subtitle,
            text_color=COLOR_TEXT_PRIMARY,
        ).pack(side="left")

        self.reroll_btn = ctk.CTkButton(
            preview_hdr,
            text="↻ Simulate",
            width=66,
            height=20,
            corner_radius=5,
            fg_color=COLOR_BADGE_BG,
            hover_color="#283F4D",
            text_color=COLOR_ACCENT_BLUE,
            font=self.font_small,
            command=self._redraw_preview_canvas,
        )
        self.reroll_btn.pack(side="right")

        self.event_badge_lbl = ctk.CTkLabel(
            preview_hdr,
            text="Demo Path",
            font=self.font_small,
            text_color=COLOR_TEXT_MUTED,
        )
        self.event_badge_lbl.pack(side="right", padx=(0, 8))

        canvas_wrap = ctk.CTkFrame(
            self.preview_card,
            fg_color=COLOR_CANVAS_BG,
            corner_radius=6,
            border_width=1,
            border_color="#323232",
            width=360,
            height=120,
        )
        canvas_wrap.pack(padx=8, pady=(0, 8))
        canvas_wrap.pack_propagate(False)

        self.preview_canvas = tk.Canvas(
            canvas_wrap,
            width=360,
            height=120,
            bg=COLOR_CANVAS_BG,
            highlightthickness=0,
            bd=0,
        )
        self.preview_canvas.pack(fill="both", expand=True, padx=1, pady=1)
        self.preview_canvas.bind("<Configure>", lambda _e: self._redraw_preview_canvas())

        # 3A. Fluent Settings Card: Loop & Duration
        self.loop_card = self._create_fluent_card(self.full_root)
        self.loop_card.pack(fill="x", padx=12, pady=(0, 6))

        loop_hdr = ctk.CTkFrame(self.loop_card, fg_color="transparent")
        loop_hdr.pack(fill="x", padx=12, pady=(7, 4))

        ctk.CTkLabel(
            loop_hdr,
            text="⟳  Loop & Duration",
            font=self.font_card_title,
            text_color=COLOR_TEXT_PRIMARY,
        ).pack(side="left")

        ctk.CTkLabel(
            loop_hdr,
            text="Cycle & Rest Timing",
            font=self.font_small,
            text_color=COLOR_TEXT_MUTED,
        ).pack(side="right")

        self.loop_mode_seg = ctk.CTkSegmentedButton(
            self.loop_card,
            values=["Infinite", "Loop Count", "Run Time (MM:SS)"],
            height=27,
            corner_radius=6,
            fg_color=COLOR_SURFACE_INPUT,
            selected_color=COLOR_ACCENT_BLUE,
            selected_hover_color=COLOR_ACCENT_HOVER,
            unselected_color=COLOR_SURFACE_INPUT,
            unselected_hover_color=COLOR_BTN_NEUTRAL,
            text_color=COLOR_TEXT_PRIMARY,
            font=self.font_small,
            command=self._on_loop_mode_changed,
        )
        self.loop_mode_seg.set("Infinite")
        self.loop_mode_seg.pack(fill="x", padx=12, pady=(2, 6))

        # Mode Parameter + Min-Max Random Rest Delay Row
        timing_row = ctk.CTkFrame(self.loop_card, fg_color="transparent")
        timing_row.pack(fill="x", padx=12, pady=(0, 8))

        self.mode_target_lbl = ctk.CTkLabel(
            timing_row,
            text="Target:",
            font=self.font_subtitle,
            text_color=COLOR_TEXT_SECONDARY,
        )
        self.mode_target_lbl.pack(side="left")

        self.mode_target_entry = ctk.CTkEntry(
            timing_row,
            width=62,
            height=26,
            corner_radius=6,
            fg_color=COLOR_SURFACE_INPUT,
            border_color=COLOR_CARD_BORDER,
            text_color=COLOR_TEXT_MUTED,
            font=self.font_badge,
            justify="center",
        )
        self.mode_target_entry.insert(0, "∞")
        self.mode_target_entry.configure(state="disabled")
        self.mode_target_entry.pack(side="left", padx=(5, 10))

        ctk.CTkLabel(
            timing_row,
            text="Rest (s):",
            font=self.font_subtitle,
            text_color=COLOR_TEXT_SECONDARY,
        ).pack(side="left")

        self.min_delay_entry = ctk.CTkEntry(
            timing_row,
            width=48,
            height=26,
            corner_radius=6,
            fg_color=COLOR_SURFACE_INPUT,
            border_color=COLOR_CARD_BORDER,
            text_color=COLOR_TEXT_PRIMARY,
            font=self.font_badge,
            justify="center",
        )
        self.min_delay_entry.insert(0, "0.5")
        self.min_delay_entry.pack(side="left", padx=(5, 3))

        ctk.CTkLabel(
            timing_row,
            text="–",
            font=self.font_subtitle,
            text_color=COLOR_TEXT_MUTED,
        ).pack(side="left")

        self.max_delay_entry = ctk.CTkEntry(
            timing_row,
            width=48,
            height=26,
            corner_radius=6,
            fg_color=COLOR_SURFACE_INPUT,
            border_color=COLOR_CARD_BORDER,
            text_color=COLOR_TEXT_PRIMARY,
            font=self.font_badge,
            justify="center",
        )
        self.max_delay_entry.insert(0, "2.0")
        self.max_delay_entry.pack(side="left", padx=(3, 0))

        # 3B. Fluent Settings Card: Humanization Engine
        self.human_card = self._create_fluent_card(self.full_root)
        self.human_card.pack(fill="x", padx=12, pady=(0, 6))

        human_hdr = ctk.CTkFrame(self.human_card, fg_color="transparent")
        human_hdr.pack(fill="x", padx=12, pady=(7, 3))

        ctk.CTkLabel(
            human_hdr,
            text="〰  Humanization Engine",
            font=self.font_card_title,
            text_color=COLOR_TEXT_PRIMARY,
        ).pack(side="left")

        ctk.CTkLabel(
            human_hdr,
            text="Dynamic Organic Noise",
            font=self.font_small,
            text_color=COLOR_TEXT_MUTED,
        ).pack(side="right")

        # Slider 1: Curve Deviation (Bezier) 0-100%
        self.curve_slider, self.curve_badge = self._create_slider_row(
            parent=self.human_card,
            label_text="Curve Deviation (Bezier)",
            from_val=0.0,
            to_val=100.0,
            initial=35.0,
            steps=100,
            badge_fmt="{:.0f}%",
        )

        # Slider 2: Click Radius Jitter (0-20 px)
        self.jitter_slider, self.jitter_badge = self._create_slider_row(
            parent=self.human_card,
            label_text="Click Radius Jitter",
            from_val=0.0,
            to_val=20.0,
            initial=5.0,
            steps=20,
            badge_fmt="{:.0f} px",
        )

        # Slider 3: Human Speed Variance (0-40%)
        self.speed_slider, self.speed_badge = self._create_slider_row(
            parent=self.human_card,
            label_text="Human Speed Variance",
            from_val=0.0,
            to_val=40.0,
            initial=15.0,
            steps=40,
            badge_fmt="{:.0f}%",
        )

        # Natural Micro-Overshoot Toggle Row
        overshoot_row = ctk.CTkFrame(self.human_card, fg_color="transparent")
        overshoot_row.pack(fill="x", padx=12, pady=(3, 8))

        ctk.CTkLabel(
            overshoot_row,
            text="Natural Micro-Overshoot",
            font=self.font_subtitle,
            text_color=COLOR_TEXT_SECONDARY,
        ).pack(side="left")

        self.overshoot_var = ctk.BooleanVar(value=True)
        self.overshoot_switch = ctk.CTkSwitch(
            overshoot_row,
            text="",
            width=42,
            height=20,
            switch_width=38,
            switch_height=18,
            variable=self.overshoot_var,
            progress_color=COLOR_ACCENT_BLUE,
            button_color="#FFFFFF",
            button_hover_color="#E5F6FF",
            fg_color="#484848",
            command=lambda: self._sync_humanizer_from_sliders(redraw=True),
        )
        self.overshoot_switch.pack(side="right")

        # 4. Telemetry Status Bar (Bottom Bar)
        self.telemetry_bar = ctk.CTkFrame(
            self.full_root,
            height=38,
            fg_color=COLOR_TELEMETRY_BG,
            corner_radius=0,
            border_width=1,
            border_color="#2C2C2C",
        )
        self.telemetry_bar.pack(side="bottom", fill="x")
        self.telemetry_bar.pack_propagate(False)

        self.loop_telemetry_lbl = ctk.CTkLabel(
            self.telemetry_bar,
            text="Loop 0 / ∞",
            font=self.font_mono,
            text_color=COLOR_ACCENT_BLUE,
        )
        self.loop_telemetry_lbl.pack(side="left", padx=(12, 8))

        self.timer_telemetry_lbl = ctk.CTkLabel(
            self.telemetry_bar,
            text="⏱ --:--",
            font=self.font_mono,
            text_color=COLOR_TEXT_PRIMARY,
        )
        self.timer_telemetry_lbl.pack(side="left", padx=6)

        self.hint_telemetry_lbl = ctk.CTkLabel(
            self.telemetry_bar,
            text="Press ESC to abort",
            font=self.font_small,
            text_color=COLOR_TEXT_SECONDARY,
        )
        self.hint_telemetry_lbl.pack(side="right", padx=(6, 12))

    def _create_fluent_card(self, parent: ctk.CTkBaseClass) -> ctk.CTkFrame:
        """Create an elevated Windows 11 Fluent Settings Card (#2B2B2B with 1px #383838 border)."""
        return ctk.CTkFrame(
            parent,
            fg_color=COLOR_CARD_BG,
            corner_radius=10,
            border_width=1,
            border_color=COLOR_CARD_BORDER,
        )

    def _create_slider_row(
        self,
        parent: ctk.CTkFrame,
        label_text: str,
        from_val: float,
        to_val: float,
        initial: float,
        steps: int,
        badge_fmt: str,
    ) -> tuple[ctk.CTkSlider, ctk.CTkLabel]:
        """Build a compact Fluent slider block with live accent badge."""
        block = ctk.CTkFrame(parent, fg_color="transparent")
        block.pack(fill="x", padx=12, pady=(2, 3))

        top = ctk.CTkFrame(block, fg_color="transparent")
        top.pack(fill="x")

        ctk.CTkLabel(
            top,
            text=label_text,
            font=self.font_subtitle,
            text_color=COLOR_TEXT_SECONDARY,
        ).pack(side="left")

        badge = ctk.CTkLabel(
            top,
            text=badge_fmt.format(initial),
            width=48,
            height=19,
            corner_radius=5,
            fg_color=COLOR_BADGE_BG,
            text_color=COLOR_ACCENT_BLUE,
            font=self.font_badge,
        )
        badge.pack(side="right")

        def _on_slide(val: float) -> None:
            badge.configure(text=badge_fmt.format(float(val)))
            self._sync_humanizer_from_sliders(redraw=True)

        slider = ctk.CTkSlider(
            block,
            from_=from_val,
            to=to_val,
            number_of_steps=steps,
            height=15,
            button_length=12,
            fg_color="#1A1A1A",
            progress_color=COLOR_ACCENT_BLUE,
            button_color="#FFFFFF",
            button_hover_color=COLOR_ACCENT_BLUE,
            command=_on_slide,
        )
        slider.set(initial)
        slider.pack(fill="x", pady=(2, 1))
        return slider, badge

    # -------------------------------------------------------------------------
    # UI Construction: Compact Mini-HUD Pill (260x60 px)
    # -------------------------------------------------------------------------
    def _build_mini_hud_ui(self) -> None:
        """Tiny floating pill (260x60 px) showing only [Record] [Play/Pause] [Timer] + Expand."""
        self.hud_root = ctk.CTkFrame(
            self,
            fg_color=COLOR_CARD_BG,
            corner_radius=12,
            border_width=1,
            border_color=COLOR_CARD_BORDER,
        )
        self._bind_draggable(self.hud_root)

        hud_row = ctk.CTkFrame(self.hud_root, fg_color="transparent")
        hud_row.pack(fill="both", expand=True, padx=8, pady=10)
        self._bind_draggable(hud_row)

        self.hud_dot_canvas = tk.Canvas(
            hud_row,
            width=12,
            height=12,
            bg=COLOR_CARD_BG,
            highlightthickness=0,
            bd=0,
        )
        self.hud_dot_canvas.pack(side="left", padx=(0, 5))
        self._hud_dot_id = self.hud_dot_canvas.create_oval(2, 2, 10, 10, fill=COLOR_READY_GREEN, outline="")
        self._bind_draggable(self.hud_dot_canvas)

        self.hud_rec_btn = ctk.CTkButton(
            hud_row,
            text="● Rec",
            width=54,
            height=32,
            corner_radius=8,
            fg_color=COLOR_BTN_NEUTRAL,
            hover_color=COLOR_BTN_NEUTRAL_HOVER,
            text_color=COLOR_TEXT_PRIMARY,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            command=self.handle_record_click_ui,
        )
        self.hud_rec_btn.pack(side="left", padx=(0, 5))

        self.hud_play_btn = ctk.CTkButton(
            hud_row,
            text="▶ Play",
            width=64,
            height=32,
            corner_radius=8,
            fg_color=COLOR_ACCENT_BLUE,
            hover_color=COLOR_ACCENT_HOVER,
            text_color=COLOR_ACCENT_TEXT_DARK,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            command=self.handle_play_pause_click,
        )
        self.hud_play_btn.pack(side="left", padx=(0, 6))

        self.hud_timer_lbl = ctk.CTkLabel(
            hud_row,
            text="00:00",
            width=58,
            font=self.font_mono,
            text_color=COLOR_TEXT_PRIMARY,
        )
        self.hud_timer_lbl.pack(side="left", padx=(0, 4))
        self._bind_draggable(self.hud_timer_lbl)

        self.hud_expand_btn = ctk.CTkButton(
            hud_row,
            text="⤢",
            width=28,
            height=28,
            corner_radius=7,
            fg_color="transparent",
            hover_color=COLOR_BTN_NEUTRAL,
            text_color=COLOR_TEXT_SECONDARY,
            font=self.font_body,
            command=self.toggle_mini_hud,
        )
        self.hud_expand_btn.pack(side="right")

    # -------------------------------------------------------------------------
    # Live Path Preview Canvas Rendering (360x120 px)
    # -------------------------------------------------------------------------
    def _sync_humanizer_from_sliders(self, redraw: bool = True) -> HumanizerConfig:
        cfg = HumanizerConfig(
            curve_deviation=float(self.curve_slider.get()),
            jitter_radius=float(self.jitter_slider.get()),
            speed_variance=float(self.speed_slider.get()),
            micro_overshoot=bool(self.overshoot_var.get()),
        ).sanitized()
        self.humanizer.update_config(cfg)
        self.player.update_configs(humanizer_config=cfg)
        if redraw and not self._mini_hud_active:
            self._redraw_preview_canvas()
        return cfg

    def _redraw_preview_canvas(self) -> None:
        canvas = self.preview_canvas
        cw = max(240, int(canvas.winfo_width() or 360))
        ch = max(80, int(canvas.winfo_height() or 120))
        canvas.delete("all")

        # Draw dark telemetry grid
        grid_step = 24
        for gx in range(grid_step, cw, grid_step):
            canvas.create_line(gx, 0, gx, ch, fill=COLOR_CANVAS_GRID, width=1)
        for gy in range(grid_step, ch, grid_step):
            canvas.create_line(0, gy, cw, gy, fill=COLOR_CANVAS_GRID, width=1)

        events = self.recorder.events
        preview = self.humanizer.build_preview_paths(events)
        is_demo = bool(preview["is_demo"])
        raw_pts: list[tuple[int, int]] = list(preview["raw_points"])  # type: ignore[arg-type]
        raw_clicks: list[tuple[int, int]] = list(preview["raw_clicks"])  # type: ignore[arg-type]
        human_pts: list[tuple[int, int]] = list(preview["human_points"])  # type: ignore[arg-type]
        human_clicks: list[tuple[int, int]] = list(preview["human_clicks"])  # type: ignore[arg-type]

        if is_demo:
            self.event_badge_lbl.configure(text="Demo Preview", text_color=COLOR_TEXT_MUTED)
        else:
            dur = sum(float(e.get("dt", 0.0)) for e in events)
            self.event_badge_lbl.configure(
                text=f"{len(events)} ev • {dur:.1f}s",
                text_color=COLOR_ACCENT_BLUE,
            )

        all_pts = raw_pts + human_pts
        if not all_pts:
            return

        xs = [p[0] for p in all_pts]
        ys = [p[1] for p in all_pts]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)

        span_x = max(1.0, float(max_x - min_x))
        span_y = max(1.0, float(max_y - min_y))
        pad_x = 20.0
        pad_y = 16.0
        usable_w = max(40.0, cw - 2.0 * pad_x)
        usable_h = max(30.0, ch - 2.0 * pad_y)

        # Aspect-preserving projection centered inside canvas
        scale = min(usable_w / span_x, usable_h / span_y)
        proj_w = span_x * scale
        proj_h = span_y * scale
        off_x = (cw - proj_w) * 0.5
        off_y = (ch - proj_h) * 0.5

        def project(pt: tuple[int, int]) -> tuple[float, float]:
            if max_x == min_x and max_y == min_y:
                return (cw * 0.5, ch * 0.5)
            px = off_x + (pt[0] - min_x) * scale
            py = off_y + (pt[1] - min_y) * scale
            return (px, py)

        # 1. Draw Recorded Raw Mouse Path in Grey
        if len(raw_pts) >= 2:
            flat_raw: list[float] = []
            for p in raw_pts:
                 flat_raw.extend(project(p))
            canvas.create_line(
                *flat_raw,
                fill="#6E6E6E",
                width=1.5,
                dash=(3, 3),
            )
        for rc in raw_clicks:
            rx, ry = project(rc)
            canvas.create_oval(rx - 4, ry - 4, rx + 4, ry + 4, outline="#808080", width=1)

        # 2. Draw Simulated Randomized Bezier Curve in Fluent Accent Blue (#60CDFF)
        if len(human_pts) >= 2:
            flat_human: list[float] = []
            for p in human_pts:
                flat_human.extend(project(p))
            # Subtle dark-blue under-glow
            canvas.create_line(
                *flat_human,
                fill="#1D4F66",
                width=4,
                capstyle=tk.ROUND,
                joinstyle=tk.ROUND,
            )
            canvas.create_line(
                *flat_human,
                fill=COLOR_ACCENT_BLUE,
                width=2,
                capstyle=tk.ROUND,
                joinstyle=tk.ROUND,
            )

        # Draw Start Node & Humanized Jittered Click Targets
        if human_pts:
            sx, sy = project(human_pts[0])
            canvas.create_oval(
                sx - 3.5,
                sy - 3.5,
                sx + 3.5,
                sy + 3.5,
                fill=COLOR_CANVAS_BG,
                outline=COLOR_READY_GREEN,
                width=1.5,
            )

        jitter_px = float(self.jitter_slider.get())
        halo_r = max(4.5, min(14.0, 3.5 + jitter_px * 0.45))
        for hc in human_clicks:
            hx, hy = project(hc)
            if jitter_px > 0:
                canvas.create_oval(
                    hx - halo_r,
                    hy - halo_r,
                    hx + halo_r,
                    hy + halo_r,
                    outline="#295970",
                    dash=(2, 2),
                    width=1,
                )
            canvas.create_oval(
                hx - 3,
                hy - 3,
                hx + 3,
                hy + 3,
                fill=COLOR_ACCENT_BLUE,
                outline="#FFFFFF",
                width=1,
            )

        # Subtle bottom-left legend overlay
        canvas.create_text(
            8,
            ch - 7,
            anchor="sw",
            text="Grey: Recorded   Blue: Humanized Bezier",
            fill="#666666",
            font=("Segoe UI", 8),
        )

    # -------------------------------------------------------------------------
    # Loop Mode & Playback Config Parsing
    # -------------------------------------------------------------------------
    def _on_loop_mode_changed(self, selected: str) -> None:
        self.mode_target_entry.configure(state="normal")
        self.mode_target_entry.delete(0, "end")

        if selected == "Infinite":
            self.mode_target_lbl.configure(text="Target:")
            self.mode_target_entry.insert(0, "∞")
            self.mode_target_entry.configure(state="disabled", text_color=COLOR_TEXT_MUTED)
            self.loop_telemetry_lbl.configure(text="Loop 0 / ∞")
            self.timer_telemetry_lbl.configure(text="⏱ --:--")
        elif selected == "Loop Count":
            self.mode_target_lbl.configure(text="Loops:")
            self.mode_target_entry.insert(0, "10")
            self.mode_target_entry.configure(text_color=COLOR_TEXT_PRIMARY)
            self.loop_telemetry_lbl.configure(text="Loop 0 / 10")
            self.timer_telemetry_lbl.configure(text="⏱ --:--")
        else:
            self.mode_target_lbl.configure(text="MM:SS:")
            self.mode_target_entry.insert(0, "02:00")
            self.mode_target_entry.configure(text_color=COLOR_TEXT_PRIMARY)
            self.loop_telemetry_lbl.configure(text="Loop 0 / ⏱")
            self.timer_telemetry_lbl.configure(text="⏱ 02:00")

    def _read_playback_config(self) -> PlaybackConfig:
        sel = self.loop_mode_seg.get()
        raw_target = self.mode_target_entry.get().strip()

        if sel == "Loop Count":
            mode: LoopMode = "count"
            try:
                loops = max(1, int(raw_target))
            except ValueError:
                loops = 10
            dur_sec = 120.0
        elif sel == "Run Time (MM:SS)":
            mode = "duration"
            dur_sec = parse_mm_ss(raw_target, default_seconds=120.0)
            loops = 10
        else:
            mode = "infinite"
            dur_sec = 120.0
            loops = 10

        try:
            min_d = max(0.0, float(self.min_delay_entry.get().strip().replace(",", ".")))
        except ValueError:
            min_d = 0.5
        try:
            max_d = max(min_d, float(self.max_delay_entry.get().strip().replace(",", ".")))
        except ValueError:
            max_d = max(min_d, 2.0)

        return PlaybackConfig(
            mode=mode,
            duration_seconds=dur_sec,
            loop_count=loops,
            interval_min=min_d,
            interval_max=max_d,
            corner_failsafe=True,
        ).sanitized()

    # -------------------------------------------------------------------------
    # Macro Save / Load Profiles (%LOCALAPPDATA%\MouseHumanizer\macros)
    # -------------------------------------------------------------------------
    def _refresh_macro_dropdown(self, select_name: str | None = None) -> None:
        saved = self.recorder.list_saved_macros()
        values = saved if saved else ["Macro_Profile_1"]
        self.profile_combo.configure(values=values)
        if select_name:
            self.profile_combo.set(select_name)
        elif saved and self.profile_combo.get() not in saved:
            self.profile_combo.set(saved[0])

    def _on_profile_selected(self, choice: str) -> None:
        if choice in self.recorder.list_saved_macros():
            self._load_selected_profile(choice)

    def _save_current_profile(self) -> None:
        events = self.recorder.events
        if not events:
            self.hint_telemetry_lbl.configure(
                text="Record a macro (F9) first!",
                text_color=COLOR_PAUSE_AMBER,
            )
            return
        name = sanitize_macro_name(self.profile_combo.get())
        path = self.recorder.save_macro(name, events)
        self._refresh_macro_dropdown(select_name=path.stem)
        self.hint_telemetry_lbl.configure(
            text=f"Saved: {path.name}",
            text_color=COLOR_READY_GREEN,
        )

    def _load_selected_profile(self, explicit_name: str | None = None) -> None:
        if self.recorder.is_recording or self.player.is_running:
            return
        name = explicit_name or self.profile_combo.get().strip()
        if not name:
            return
        try:
            loaded = self.recorder.load_macro(name)
            self._redraw_preview_canvas()
            self.hint_telemetry_lbl.configure(
                text=f"Loaded {len(loaded)} events",
                text_color=COLOR_ACCENT_BLUE,
            )
        except FileNotFoundError:
            self.hint_telemetry_lbl.configure(
                text=f"Profile '{name}' not saved yet",
                text_color=COLOR_PAUSE_AMBER,
            )
        except Exception as exc:
            self.hint_telemetry_lbl.configure(
                text=f"Load error: {exc}",
                text_color=COLOR_REC_RED,
            )

    def _open_macros_folder(self) -> None:
        folder = get_macros_directory()
        try:
            if sys.platform == "win32":
                os.startfile(str(folder))  # type: ignore[attr-defined]
        except Exception:
            pass

    # -------------------------------------------------------------------------
    # Recording, Playback & Fail-Safe Actions
    # -------------------------------------------------------------------------
    def handle_record_click_ui(self) -> None:
        self._toggle_recording(from_ui_button=True)

    def _toggle_recording(self, from_ui_button: bool = False) -> None:
        # Stop playback first if currently playing
        if self.player.is_running:
            self.player.stop(emergency=False)

        if not self.recorder.is_recording:
            self._update_cached_window_rect()
            if self.recorder.start():
                self._set_visual_state("recording")
                self.hint_telemetry_lbl.configure(
                    text="Recording... Press F9 to finish",
                    text_color=COLOR_REC_RED,
                )
        else:
            captured = self.recorder.stop(trim_ui_tail=from_ui_button)
            self._set_visual_state("ready")
            self._redraw_preview_canvas()
            self.hint_telemetry_lbl.configure(
                text=f"Captured {len(captured)} events (Press ESC to abort)",
                text_color=COLOR_READY_GREEN if captured else COLOR_TEXT_SECONDARY,
            )

    def handle_play_pause_click(self) -> None:
        if self.recorder.is_recording:
            # Stop recording automatically before starting playback
            self.recorder.stop(trim_ui_tail=False)
            self._redraw_preview_canvas()

        events = self.recorder.events
        if not events:
            # Try loading currently selected saved profile if buffer empty
            selected = self.profile_combo.get().strip()
            if selected in self.recorder.list_saved_macros():
                events = self.recorder.load_macro(selected)
                self._redraw_preview_canvas()

        if not events:
            self.hint_telemetry_lbl.configure(
                text="No macro recorded! Press F9 first.",
                text_color=COLOR_PAUSE_AMBER,
            )
            return

        play_cfg = self._read_playback_config()
        human_cfg = self._sync_humanizer_from_sliders(redraw=False)
        new_state = self.player.toggle_play_pause(events, play_cfg, human_cfg)
        self._set_visual_state(new_state)

    def _on_esc_hotkey_bg(self) -> None:
        """Immediate fail-safe hard stop executed right on hotkey thread + queued UI refresh."""
        was_active = self.player.is_running or self.recorder.is_recording
        if self.player.is_running:
            self.player.stop(emergency=True, reason="Emergency Hard Stop (ESC)")
        if self.recorder.is_recording:
            self.recorder.stop(trim_ui_tail=False)
        if was_active:
            self._ui_queue.put(("emergency_esc", None))

    def _on_recorder_telemetry_bg(self, count: int, elapsed: float) -> None:
        self._ui_queue.put(("rec_tick", (count, elapsed)))

    def _on_player_telemetry_bg(self, snapshot: PlayerTelemetry) -> None:
        self._ui_queue.put(("play_tick", snapshot))

    # -------------------------------------------------------------------------
    # Visual State & 40ms Main-Thread Heartbeat Loop
    # -------------------------------------------------------------------------
    def _set_visual_state(self, state: str) -> None:
        self._active_status = state

        if state == "recording":
            self.status_text_lbl.configure(text="Recording", text_color=COLOR_REC_RED)
            self.record_btn.configure(
                text="■ Stop (F9)",
                fg_color=COLOR_REC_RED,
                hover_color=COLOR_REC_HOVER,
                text_color="#FFFFFF",
                border_color=COLOR_REC_RED,
            )
            self.hud_rec_btn.configure(
                text="■ Stop",
                fg_color=COLOR_REC_RED,
                hover_color=COLOR_REC_HOVER,
                text_color="#FFFFFF",
            )
            self.play_btn.configure(
                text="▶ Play (F10)",
                fg_color=COLOR_BTN_NEUTRAL,
                text_color=COLOR_TEXT_SECONDARY,
            )
            self.hud_play_btn.configure(
                text="▶ Play",
                fg_color=COLOR_BTN_NEUTRAL,
                text_color=COLOR_TEXT_SECONDARY,
            )

        elif state == "playing":
            self.status_text_lbl.configure(text="Playing", text_color=COLOR_ACCENT_BLUE)
            self.status_dot_canvas.itemconfig(self._dot_halo_id, fill="#1B465C")
            self.status_dot_canvas.itemconfig(self._dot_core_id, fill=COLOR_ACCENT_BLUE)
            self.hud_dot_canvas.itemconfig(self._hud_dot_id, fill=COLOR_ACCENT_BLUE)

            self.record_btn.configure(
                text="● Record (F9)",
                fg_color=COLOR_BTN_NEUTRAL,
                hover_color=COLOR_BTN_NEUTRAL_HOVER,
                text_color=COLOR_TEXT_PRIMARY,
                border_color="#484848",
            )
            self.hud_rec_btn.configure(
                text="● Rec",
                fg_color=COLOR_BTN_NEUTRAL,
                hover_color=COLOR_BTN_NEUTRAL_HOVER,
                text_color=COLOR_TEXT_PRIMARY,
            )
            self.play_btn.configure(
                text="⏸ Pause (F10)",
                fg_color=COLOR_ACCENT_BLUE,
                hover_color=COLOR_ACCENT_HOVER,
                text_color=COLOR_ACCENT_TEXT_DARK,
            )
            self.hud_play_btn.configure(
                text="⏸ Pause",
                fg_color=COLOR_ACCENT_BLUE,
                hover_color=COLOR_ACCENT_HOVER,
                text_color=COLOR_ACCENT_TEXT_DARK,
            )

        elif state == "paused":
            self.status_text_lbl.configure(text="Paused", text_color=COLOR_PAUSE_AMBER)
            self.status_dot_canvas.itemconfig(self._dot_halo_id, fill="#4D3E16")
            self.status_dot_canvas.itemconfig(self._dot_core_id, fill=COLOR_PAUSE_AMBER)
            self.hud_dot_canvas.itemconfig(self._hud_dot_id, fill=COLOR_PAUSE_AMBER)

            self.play_btn.configure(
                text="▶ Resume (F10)",
                fg_color=COLOR_PAUSE_AMBER,
                hover_color="#E0B43A",
                text_color=COLOR_ACCENT_TEXT_DARK,
            )
            self.hud_play_btn.configure(
                text="▶ Play",
                fg_color=COLOR_PAUSE_AMBER,
                hover_color="#E0B43A",
                text_color=COLOR_ACCENT_TEXT_DARK,
            )

        else:
            # "ready" or "aborted"
            is_abort = state == "aborted"
            self.status_text_lbl.configure(
                text="Aborted" if is_abort else "Ready",
                text_color=COLOR_REC_RED if is_abort else COLOR_TEXT_PRIMARY,
            )
            self.status_dot_canvas.itemconfig(
                self._dot_halo_id,
                fill="#4F1E1E" if is_abort else "#1F4735",
            )
            self.status_dot_canvas.itemconfig(
                self._dot_core_id,
                fill=COLOR_REC_RED if is_abort else COLOR_READY_GREEN,
            )
            self.hud_dot_canvas.itemconfig(
                self._hud_dot_id,
                fill=COLOR_REC_RED if is_abort else COLOR_READY_GREEN,
            )

            self.record_btn.configure(
                text="● Record (F9)",
                fg_color=COLOR_BTN_NEUTRAL,
                hover_color=COLOR_BTN_NEUTRAL_HOVER,
                text_color=COLOR_TEXT_PRIMARY,
                border_color="#484848",
            )
            self.hud_rec_btn.configure(
                text="● Rec",
                fg_color=COLOR_BTN_NEUTRAL,
                hover_color=COLOR_BTN_NEUTRAL_HOVER,
                text_color=COLOR_TEXT_PRIMARY,
            )
            self.play_btn.configure(
                text="▶ Play (F10)",
                fg_color=COLOR_ACCENT_BLUE,
                hover_color=COLOR_ACCENT_HOVER,
                text_color=COLOR_ACCENT_TEXT_DARK,
            )
            self.hud_play_btn.configure(
                text="▶ Play",
                fg_color=COLOR_ACCENT_BLUE,
                hover_color=COLOR_ACCENT_HOVER,
                text_color=COLOR_ACCENT_TEXT_DARK,
            )

    def _heartbeat_tick(self) -> None:
        """Drain background telemetry queue on the Tk main thread and animate status indicators."""
        try:
            while True:
                kind, payload = self._ui_queue.get_nowait()
                if kind == "hotkey_f9":
                    self._toggle_recording(from_ui_button=False)
                elif kind == "hotkey_f10":
                    self.handle_play_pause_click()
                elif kind == "emergency_esc":
                    self._set_visual_state("aborted")
                    self._redraw_preview_canvas()
                    self.hint_telemetry_lbl.configure(
                        text="Aborted via ESC!",
                        text_color=COLOR_REC_RED,
                    )
                elif kind == "rec_tick":
                    count, elapsed = payload
                    time_str = format_mm_ss(elapsed)
                    self.timer_telemetry_lbl.configure(text=f"⏺ {time_str}")
                    self.loop_telemetry_lbl.configure(text=f"{count} events")
                    self.hud_timer_lbl.configure(text=time_str)
                elif kind == "play_tick":
                    snap: PlayerTelemetry = payload
                    self._apply_player_telemetry(snap)
        except queue.Empty:
            pass

        # Animate pulsing red recording indicator dot
        if self._active_status == "recording":
            self._pulse_phase = (self._pulse_phase + 0.24) % (2.0 * math.pi)
            pulse_on = math.sin(self._pulse_phase) >= 0.0
            core_col = COLOR_REC_RED if pulse_on else COLOR_REC_RED_DIM
            halo_col = "#591B1B" if pulse_on else "#2B1818"
            self.status_dot_canvas.itemconfig(self._dot_core_id, fill=core_col)
            self.status_dot_canvas.itemconfig(self._dot_halo_id, fill=halo_col)
            self.hud_dot_canvas.itemconfig(self._hud_dot_id, fill=core_col)

        self.after(40, self._heartbeat_tick)

    def _apply_player_telemetry(self, snap: PlayerTelemetry) -> None:
        self._set_visual_state(snap.state)

        target_str = str(snap.target_loops) if snap.target_loops is not None else "∞"
        self.loop_telemetry_lbl.configure(text=f"Loop {snap.current_loop} / {target_str}")

        if snap.remaining_seconds is not None:
            t_str = format_mm_ss(snap.remaining_seconds)
            self.timer_telemetry_lbl.configure(text=f"⏱ {t_str}")
            self.hud_timer_lbl.configure(text=t_str)
        else:
            e_str = format_mm_ss(snap.elapsed_seconds)
            self.timer_telemetry_lbl.configure(text=f"⏱ {e_str}")
            self.hud_timer_lbl.configure(text=f"L{snap.current_loop}•{e_str}")

        if snap.message:
            color = (
                COLOR_REC_RED
                if snap.state == "aborted"
                else (COLOR_PAUSE_AMBER if snap.state == "paused" else COLOR_TEXT_SECONDARY)
            )
            self.hint_telemetry_lbl.configure(text=snap.message, text_color=color)

    def on_close(self) -> None:
        """Gracefully stop threads and listeners before exiting."""
        try:
            self.hotkeys.stop()
        except Exception:
            pass
        try:
            self.player.stop(emergency=False)
        except Exception:
            pass
        try:
            if self.recorder.is_recording:
                self.recorder.stop(trim_ui_tail=False)
        except Exception:
            pass
        self.destroy()


def main() -> None:
    enable_dpi_awareness()
    app = MouseHumanizerApp()
    app.mainloop()


if __name__ == "__main__":
    main()
