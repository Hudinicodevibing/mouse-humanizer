"""
Humanization & Curve Randomization Engine for Windows 11 Mouse Automation.

Transforms rigid recorded mouse trajectories into natural human movements using:
- Cubic & Quadratic Bezier curve interpolation with convex-hull screen clamping
- Minimum-jerk (quintic) ease-in-out velocity profiles with Fitts's Law asymmetry
- Uniform-disk pixel coordinate jitter (preserving stationary press/release pairs)
- Speed & inter-action timing variance
- Natural micro-overshoot and corrective homing before click targets
"""

from __future__ import annotations

import ctypes
import math
import random
from dataclasses import dataclass
from typing import Iterable, Sequence

# Win32 Virtual Screen System Metrics constants (multi-monitor aware)
SM_CXSCREEN = 0
SM_CYSCREEN = 1
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

_DPI_INITIALIZED = False


def enable_dpi_awareness() -> bool:
    """
    Enforce Windows 11 Per-Monitor DPI awareness (PROCESS_PER_MONITOR_DPI_AWARE = 2)
    so recorded physical coordinates match playback 1:1 across high-DPI & multi-monitor setups.
    """
    global _DPI_INITIALIZED
    if _DPI_INITIALIZED:
        return True
    try:
        # Required by specification: SetProcessDpiAwareness(2)
        hr = ctypes.windll.shcore.SetProcessDpiAwareness(2)
        _DPI_INITIALIZED = True
        return hr in (0, -2147024891)  # S_OK or E_ACCESSDENIED (already set)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
            _DPI_INITIALIZED = True
            return True
        except Exception:
            return False


def get_virtual_screen_bounds() -> tuple[int, int, int, int]:
    """
    Return (min_x, min_y, max_x, max_y) inclusive pixel bounds across all active monitors.
    Supports negative coordinates on secondary monitors positioned left/above primary.
    """
    enable_dpi_awareness()
    try:
        user32 = ctypes.windll.user32
        vx = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
        vy = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
        vw = int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
        vh = int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
        if vw > 0 and vh > 0:
            return (vx, vy, vx + vw - 1, vy + vh - 1)
        pw = int(user32.GetSystemMetrics(SM_CXSCREEN))
        ph = int(user32.GetSystemMetrics(SM_CYSCREEN))
        if pw > 0 and ph > 0:
            return (0, 0, pw - 1, ph - 1)
    except Exception:
        pass
    return (0, 0, 1919, 1079)


def clamp_point(
    x: float,
    y: float,
    bounds: tuple[int, int, int, int],
) -> tuple[int, int]:
    """Clamp floating-point (x, y) coordinates strictly inside inclusive screen bounds."""
    min_x, min_y, max_x, max_y = bounds
    if max_x < min_x:
        min_x, max_x = max_x, min_x
    if max_y < min_y:
        min_y, max_y = max_y, min_y
    cx = int(round(max(min_x, min(max_x, x))))
    cy = int(round(max(min_y, min(max_y, y))))
    return (cx, cy)


def clamp_float_point(
    x: float,
    y: float,
    bounds: tuple[int, int, int, int],
) -> tuple[float, float]:
    """Clamp floating-point control point coordinates inside inclusive screen bounds."""
    min_x, min_y, max_x, max_y = bounds
    return (
        float(max(min_x, min(max_x, x))),
        float(max(min_y, min(max_y, y))),
    )


def minimum_jerk_ease(t: float, asymmetry: float = 1.0) -> float:
    """
    Biomechanical minimum-jerk ease-in-out trajectory: 10t^3 - 15t^4 + 6t^5.
    Optional asymmetry (< 1.0 gives slightly brisker initial impulse and gentler target homing).
    """
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    tw = t**asymmetry if asymmetry != 1.0 else t
    return tw * tw * tw * (10.0 + tw * (-15.0 + 6.0 * tw))


def quadratic_bezier(
    p0: tuple[float, float],
    c1: tuple[float, float],
    p2: tuple[float, float],
    t: float,
) -> tuple[float, float]:
    """Evaluate a 2D quadratic Bezier curve at parameter t in [0, 1]."""
    u = 1.0 - t
    x = (u * u) * p0[0] + 2.0 * u * t * c1[0] + (t * t) * p2[0]
    y = (u * u) * p0[1] + 2.0 * u * t * c1[1] + (t * t) * p2[1]
    return (x, y)


def cubic_bezier(
    p0: tuple[float, float],
    c1: tuple[float, float],
    c2: tuple[float, float],
    p3: tuple[float, float],
    t: float,
) -> tuple[float, float]:
    """Evaluate a 2D cubic Bezier curve at parameter t in [0, 1]."""
    u = 1.0 - t
    u2 = u * u
    t2 = t * t
    b0 = u2 * u
    b1 = 3.0 * u2 * t
    b2 = 3.0 * u * t2
    b3 = t2 * t
    x = b0 * p0[0] + b1 * c1[0] + b2 * c2[0] + b3 * p3[0]
    y = b0 * p0[1] + b1 * c1[1] + b2 * c2[1] + b3 * p3[1]
    return (x, y)


def _perpendicular_distance(
    pt: tuple[float, float],
    line_start: tuple[float, float],
    line_end: tuple[float, float],
) -> float:
    """Perpendicular distance from pt to segment (line_start -> line_end)."""
    dx = line_end[0] - line_start[0]
    dy = line_end[1] - line_start[1]
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq < 1e-9:
        return math.hypot(pt[0] - line_start[0], pt[1] - line_start[1])
    t = ((pt[0] - line_start[0]) * dx + (pt[1] - line_start[1]) * dy) / seg_len_sq
    t = max(0.0, min(1.0, t))
    proj_x = line_start[0] + t * dx
    proj_y = line_start[1] + t * dy
    return math.hypot(pt[0] - proj_x, pt[1] - proj_y)


def simplify_waypoints_rdp(
    points: Sequence[tuple[float, float]],
    epsilon: float = 22.0,
) -> list[tuple[float, float]]:
    """
    Ramer-Douglas-Peucker polyline simplification.
    Extracts key structural waypoints from dense mouse recordings while collapsing hand noise.
    """
    if len(points) <= 2:
        return list(points)

    max_dist = -1.0
    index = 0
    start = points[0]
    end = points[-1]

    for i in range(1, len(points) - 1):
        d = _perpendicular_distance(points[i], start, end)
        if d > max_dist:
            max_dist = d
            index = i

    if max_dist > epsilon:
        left = simplify_waypoints_rdp(points[: index + 1], epsilon)
        right = simplify_waypoints_rdp(points[index:], epsilon)
        return left[:-1] + right
    return [start, end]


@dataclass
class HumanizerConfig:
    """User-configurable parameters driving the Humanization Engine."""

    curve_deviation: float = 35.0  # 0.0 to 100.0 (%)
    jitter_radius: float = 5.0  # 0.0 to 20.0 (px)
    speed_variance: float = 15.0  # 0.0 to 40.0 (%)
    micro_overshoot: bool = True  # Toggle natural target micro-overshoot
    overshoot_chance: float = 0.45  # Probability per eligible click approach

    def sanitized(self) -> "HumanizerConfig":
        """Return a bounds-checked copy of the configuration."""
        return HumanizerConfig(
            curve_deviation=max(0.0, min(100.0, float(self.curve_deviation))),
            jitter_radius=max(0.0, min(20.0, float(self.jitter_radius))),
            speed_variance=max(0.0, min(40.0, float(self.speed_variance))),
            micro_overshoot=bool(self.micro_overshoot),
            overshoot_chance=max(0.0, min(1.0, float(self.overshoot_chance))),
        )


class Humanizer:
    """Stateful/configurable humanizer generating organic mouse paths and timings."""

    def __init__(
        self,
        config: HumanizerConfig | None = None,
        seed: int | None = None,
    ) -> None:
        self.config = (config or HumanizerConfig()).sanitized()
        self.rng = random.Random(seed)

    def update_config(self, config: HumanizerConfig) -> None:
        self.config = config.sanitized()

    def apply_jitter(
        self,
        x: float,
        y: float,
        radius: float | None = None,
        bounds: tuple[int, int, int, int] | None = None,
    ) -> tuple[int, int]:
        """
        Offset (x, y) uniformly inside a circle of `radius` pixels and clamp to screen bounds.
        """
        screen = bounds if bounds is not None else get_virtual_screen_bounds()
        r_max = self.config.jitter_radius if radius is None else max(0.0, min(20.0, float(radius)))
        if r_max <= 0.0:
            return clamp_point(x, y, screen)
        # Uniform disk sampling via sqrt(random)
        r = r_max * math.sqrt(self.rng.random())
        theta = self.rng.uniform(0.0, 2.0 * math.pi)
        jx = x + r * math.cos(theta)
        jy = y + r * math.sin(theta)
        return clamp_point(jx, jy, screen)

    def vary_duration(
        self,
        duration: float,
        variance_pct: float | None = None,
    ) -> float:
        """
        Apply configurable percentage variance (0% to 40%) to movement durations and action delays.
        """
        base = max(0.0, float(duration))
        if base == 0.0:
            return 0.0
        pct = self.config.speed_variance if variance_pct is None else max(0.0, min(40.0, float(variance_pct)))
        if pct <= 0.0:
            return base
        frac = pct / 100.0
        factor = self.rng.uniform(1.0 - frac, 1.0 + frac)
        return max(0.001, base * factor)

    def generate_bezier_points(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        curve_deviation: float | None = None,
        bounds: tuple[int, int, int, int] | None = None,
        num_steps: int | None = None,
        micro_overshoot: bool = False,
    ) -> list[tuple[int, int]]:
        """
        Generate clamped 2D pixel coordinates along a randomized cubic/quadratic Bezier trajectory
        from `start` to `end`, optionally incorporating natural micro-overshoot + correction.
        """
        timed = self.generate_bezier_path(
            start=start,
            end=end,
            duration=0.20,
            curve_deviation=curve_deviation,
            allow_overshoot=micro_overshoot,
            force_overshoot=micro_overshoot,
            bounds=bounds,
            num_steps=num_steps,
        )
        return [(pt[0], pt[1]) for pt in timed]

    def generate_bezier_path(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        duration: float = 0.25,
        curve_deviation: float | None = None,
        allow_overshoot: bool = False,
        force_overshoot: bool = False,
        bounds: tuple[int, int, int, int] | None = None,
        num_steps: int | None = None,
    ) -> list[tuple[int, int, float]]:
        """
        Generate timed `(x, y, step_dt)` movement steps from `start` to `end`.
        - Uses ease-in-out spatial progression so physical cursor velocity accelerates smoothly
          from rest and decelerates naturally into the target.
        - Handles zero-distance and sub-pixel movements safely.
        - Strictly enforces screen boundaries across all curve and overshoot samples.
        """
        screen = bounds if bounds is not None else get_virtual_screen_bounds()
        p0 = clamp_point(start[0], start[1], screen)
        p3 = clamp_point(end[0], end[1], screen)

        varied_total_dt = self.vary_duration(max(0.0, duration))

        dx = float(p3[0] - p0[0])
        dy = float(p3[1] - p0[1])
        dist = math.hypot(dx, dy)

        # Edge Case 1: Zero-distance or sub-pixel movement
        if dist < 1.0:
            return [(p3[0], p3[1], varied_total_dt)]

        # Edge Case 2: Tiny 1-3 px nudge
        if dist < 3.5:
            return [
                (p0[0], p0[1], 0.0),
                (p3[0], p3[1], varied_total_dt),
            ]

        dev_pct = (
            self.config.curve_deviation
            if curve_deviation is None
            else max(0.0, min(100.0, float(curve_deviation)))
        )
        dev = dev_pct / 100.0

        # Decide if micro-overshoot triggers on this trajectory
        do_overshoot = False
        if dist >= 24.0:
            if force_overshoot:
                do_overshoot = True
            elif allow_overshoot and self.config.micro_overshoot:
                do_overshoot = self.rng.random() < self.config.overshoot_chance

        # Target of primary stroke (either p3 directly, or slightly past p3 if overshooting)
        ux = dx / dist
        uy = dy / dist
        nx = -uy
        ny = ux

        primary_target: tuple[float, float] = (float(p3[0]), float(p3[1]))
        if do_overshoot:
            over_mag = min(dist * 0.14, self.rng.uniform(4.5, 13.5)) * (0.65 + 0.35 * max(dev, 0.25))
            lat_mag = self.rng.uniform(-0.35, 0.35) * over_mag
            ox = p3[0] + ux * over_mag + nx * lat_mag
            oy = p3[1] + uy * over_mag + ny * lat_mag
            clamped_over = clamp_point(ox, oy, screen)
            # Only overshoot if screen boundary didn't collapse overshoot point onto p3
            if math.hypot(clamped_over[0] - p3[0], clamped_over[1] - p3[1]) >= 2.0:
                primary_target = (float(clamped_over[0]), float(clamped_over[1]))
            else:
                do_overshoot = False

        # Recompute primary chord vector to primary_target
        pdx = primary_target[0] - p0[0]
        pdy = primary_target[1] - p0[1]
        pdist = math.hypot(pdx, pdy)
        pux = pdx / pdist if pdist > 1e-6 else ux
        puy = pdy / pdist if pdist > 1e-6 else uy
        pnx = -puy
        pny = pux

        # Build randomized Cubic Bezier control points c1, c2
        if dev <= 0.002:
            c1 = (p0[0] + pdx * 0.33, p0[1] + pdy * 0.33)
            c2 = (p0[0] + pdx * 0.67, p0[1] + pdy * 0.67)
        else:
            max_spread = min(pdist * 0.36, 260.0) * dev
            side = self.rng.choice((-1.0, 1.0))
            # 75% natural C-arc, 25% subtle S-inflection
            c2_side = side if self.rng.random() < 0.75 else -side * 0.45

            t1 = self.rng.uniform(0.20, 0.42)
            t2 = self.rng.uniform(0.58, 0.84)
            off1 = side * self.rng.uniform(0.30, 1.0) * max_spread
            off2 = c2_side * self.rng.uniform(0.25, 0.90) * max_spread

            c1 = clamp_float_point(
                p0[0] + pdx * t1 + pnx * off1,
                p0[1] + pdy * t1 + pny * off1,
                screen,
            )
            c2 = clamp_float_point(
                p0[0] + pdx * t2 + pnx * off2,
                p0[1] + pdy * t2 + pny * off2,
                screen,
            )

        # Determine smooth step count (~125-160 Hz target rate without excess overhead)
        if num_steps is not None:
            total_steps = max(3, int(num_steps))
        else:
            steps_by_dist = int(dist / 7.0) + 6
            steps_by_time = int(varied_total_dt / 0.007) if varied_total_dt > 0 else 12
            total_steps = max(6, min(140, max(steps_by_dist, min(steps_by_time, 110))))

        asymmetry = self.rng.uniform(0.84, 1.04)
        tremor_amp = min(1.3, 1.4 * dev) if dist > 20.0 else 0.0
        tremor_freq = self.rng.uniform(2.0, 4.5) * math.pi
        tremor_phase = self.rng.uniform(0.0, 2.0 * math.pi)

        result: list[tuple[int, int, float]] = []

        if not do_overshoot:
            step_dt = varied_total_dt / total_steps if total_steps > 0 else 0.0
            for i in range(1, total_steps + 1):
                t_norm = i / total_steps
                s = minimum_jerk_ease(t_norm, asymmetry=asymmetry)
                bx, by = cubic_bezier((float(p0[0]), float(p0[1])), c1, c2, primary_target, s)

                # Subtle physiological hand tremor tapering to 0 at start and end
                if tremor_amp > 0.0 and 0 < i < total_steps:
                    envelope = math.sin(math.pi * t_norm)
                    wobble = tremor_amp * envelope * math.sin(tremor_freq * t_norm + tremor_phase)
                    bx += pnx * wobble
                    by += pny * wobble

                cx, cy = clamp_point(bx, by, screen)
                result.append((cx, cy, step_dt))
        else:
            # Split steps & time between primary stroke (80%) and corrective homing (20%)
            primary_steps = max(4, int(round(total_steps * 0.78)))
            corr_steps = max(3, total_steps - primary_steps)

            settle_pause = min(0.022, varied_total_dt * 0.08)
            rem_dt = max(0.0, varied_total_dt - settle_pause)
            primary_dt = (rem_dt * 0.80) / primary_steps
            corr_dt = (rem_dt * 0.20) / corr_steps

            for i in range(1, primary_steps + 1):
                t_norm = i / primary_steps
                s = minimum_jerk_ease(t_norm, asymmetry=asymmetry)
                bx, by = cubic_bezier((float(p0[0]), float(p0[1])), c1, c2, primary_target, s)
                cx, cy = clamp_point(bx, by, screen)
                dt_here = primary_dt + (settle_pause if i == primary_steps else 0.0)
                result.append((cx, cy, dt_here))

            # Quadratic Bezier micro-correction back from primary_target -> p3
            cdx = p3[0] - primary_target[0]
            cdy = p3[1] - primary_target[1]
            q_ctrl = clamp_float_point(
                primary_target[0] + cdx * 0.45 - cdy * 0.22 * self.rng.choice((-1.0, 1.0)),
                primary_target[1] + cdy * 0.45 + cdx * 0.22 * self.rng.choice((-1.0, 1.0)),
                screen,
            )
            for j in range(1, corr_steps + 1):
                t_norm = j / corr_steps
                s = minimum_jerk_ease(t_norm, asymmetry=1.0)
                qx, qy = quadratic_bezier(primary_target, q_ctrl, (float(p3[0]), float(p3[1])), s)
                cx, cy = clamp_point(qx, qy, screen)
                result.append((cx, cy, corr_dt))

        # Guarantee exact final target alignment
        if not result:
            result.append((p3[0], p3[1], varied_total_dt))
        else:
            last_dt = result[-1][2]
            result[-1] = (p3[0], p3[1], last_dt)

        return result

    def humanize_events(
        self,
        events: Sequence[dict],
        start_cursor: tuple[int, int] | None = None,
        bounds: tuple[int, int, int, int] | None = None,
    ) -> list[dict]:
        """
        Convert a recorded macro event list into a humanized sequence of playback actions
        for a single loop iteration. Every loop call produces a unique organic trajectory.
        """
        if not events:
            return []

        screen = bounds if bounds is not None else get_virtual_screen_bounds()
        output: list[dict] = []

        # Pre-scan click press->release pairs to detect stationary clicks vs intentional drags
        press_release_stationary: dict[int, bool] = {}
        open_presses: dict[str, tuple[int, float, float]] = {}
        for idx, ev in enumerate(events):
            if ev.get("type") == "click":
                btn = str(ev.get("button", "left"))
                if ev.get("pressed", False):
                    open_presses[btn] = (idx, float(ev.get("x", 0)), float(ev.get("y", 0)))
                elif btn in open_presses:
                    p_idx, px, py = open_presses.pop(btn)
                    rx, ry = float(ev.get("x", px)), float(ev.get("y", py))
                    is_stationary = math.hypot(rx - px, ry - py) <= 6.0
                    press_release_stationary[p_idx] = is_stationary

        # Determine initial cursor anchor
        first_ev = events[0]
        first_raw = clamp_point(float(first_ev.get("x", 0)), float(first_ev.get("y", 0)), screen)
        if start_cursor is not None:
            current_pos = clamp_point(start_cursor[0], start_cursor[1], screen)
        else:
            current_pos = self.apply_jitter(first_raw[0], first_raw[1], radius=self.config.jitter_radius * 0.5, bounds=screen)

        move_buffer: list[tuple[float, float, float]] = []
        locked_click_targets: dict[str, tuple[int, int]] = {}

        def flush_moves_to_target(
            target_xy: tuple[int, int],
            extra_dt: float,
            ending_in_click_press: bool,
        ) -> tuple[int, int]:
            nonlocal current_pos
            raw_chain: list[tuple[float, float]] = [(float(current_pos[0]), float(current_pos[1]))]
            total_move_dt = max(0.0, extra_dt)
            for mx, my, mdt in move_buffer:
                raw_chain.append((mx, my))
                total_move_dt += max(0.0, mdt)
            move_buffer.clear()
            raw_chain.append((float(target_xy[0]), float(target_xy[1])))

            dist_direct = math.hypot(target_xy[0] - current_pos[0], target_xy[1] - current_pos[1])
            if dist_direct < 1.0 and len(raw_chain) <= 2:
                if total_move_dt > 0.0:
                    output.append(
                        {
                            "type": "move",
                            "x": target_xy[0],
                            "y": target_xy[1],
                            "dt": self.vary_duration(total_move_dt),
                        }
                    )
                current_pos = target_xy
                return current_pos

            # Simplify dense intermediate move points into key structural waypoints
            epsilon = max(18.0, min(65.0, dist_direct * 0.12))
            waypoints = simplify_waypoints_rdp(raw_chain, epsilon=epsilon)

            # Jitter intermediate waypoints slightly; keep start=current_pos and end=target_xy exact
            jittered_wps: list[tuple[int, int]] = [current_pos]
            for wp in waypoints[1:-1]:
                jwp = self.apply_jitter(
                    wp[0],
                    wp[1],
                    radius=self.config.jitter_radius * 0.65,
                    bounds=screen,
                )
                jittered_wps.append(jwp)
            jittered_wps.append(target_xy)

            # Compute chord lengths to distribute move duration proportionally
            seg_lengths: list[float] = []
            for k in range(len(jittered_wps) - 1):
                a, b = jittered_wps[k], jittered_wps[k + 1]
                seg_lengths.append(math.hypot(b[0] - a[0], b[1] - a[1]))
            sum_len = sum(seg_lengths)

            # If macro had clicks without recorded moves (or instant move), synthesize realistic glide time
            if total_move_dt < 0.012 and sum_len > 8.0:
                total_move_dt = min(0.35, max(0.045, sum_len / 2400.0))

            for k, seg_len in enumerate(seg_lengths):
                seg_start = jittered_wps[k]
                seg_end = jittered_wps[k + 1]
                is_final_seg = k == len(seg_lengths) - 1
                seg_dt = (total_move_dt * (seg_len / sum_len)) if sum_len > 1e-6 else total_move_dt

                bezier_steps = self.generate_bezier_path(
                    start=seg_start,
                    end=seg_end,
                    duration=seg_dt,
                    allow_overshoot=(is_final_seg and ending_in_click_press),
                    bounds=screen,
                )
                for bx, by, bdt in bezier_steps:
                    output.append({"type": "move", "x": bx, "y": by, "dt": bdt})

            current_pos = target_xy
            return current_pos

        for idx, ev in enumerate(events):
            ev_type = ev.get("type", "move")
            ex = float(ev.get("x", current_pos[0]))
            ey = float(ev.get("y", current_pos[1]))
            edt = max(0.0, float(ev.get("dt", 0.0)))

            if ev_type == "move":
                # If there was a deliberate human pause/hover (> 0.22s) mid-movement, anchor a dwell waypoint
                if edt > 0.22 and move_buffer:
                    prev_x, prev_y, _ = move_buffer[-1]
                    dwell_target = self.apply_jitter(
                        prev_x,
                        prev_y,
                        radius=self.config.jitter_radius * 0.5,
                        bounds=screen,
                    )
                    flush_moves_to_target(dwell_target, extra_dt=0.0, ending_in_click_press=False)
                    output.append(
                        {
                            "type": "wait",
                            "x": current_pos[0],
                            "y": current_pos[1],
                            "dt": self.vary_duration(edt),
                        }
                    )
                    move_buffer.append((ex, ey, 0.0))
                else:
                    move_buffer.append((ex, ey, edt))

            elif ev_type == "click":
                btn = str(ev.get("button", "left"))
                pressed = bool(ev.get("pressed", True))

                if pressed:
                    target_xy = self.apply_jitter(ex, ey, bounds=screen)
                    if press_release_stationary.get(idx, False):
                        locked_click_targets[btn] = target_xy
                    else:
                        locked_click_targets.pop(btn, None)

                    # If move_buffer is empty and cursor is already very close, edt is a pre-click dwell
                    if not move_buffer and math.hypot(target_xy[0] - current_pos[0], target_xy[1] - current_pos[1]) <= 20.0:
                        if target_xy != current_pos:
                            flush_moves_to_target(target_xy, extra_dt=min(edt, 0.035), ending_in_click_press=False)
                            click_delay = max(0.0, edt - 0.035)
                        else:
                            click_delay = edt
                    else:
                        # Split edt if no intermediate moves were recorded: 85% travel, 15% pre-click settle
                        travel_dt = edt * 0.85 if not move_buffer else 0.0
                        click_delay = edt * 0.15 if not move_buffer else edt
                        flush_moves_to_target(target_xy, extra_dt=travel_dt, ending_in_click_press=True)

                    output.append(
                        {
                            "type": "click",
                            "x": current_pos[0],
                            "y": current_pos[1],
                            "button": btn,
                            "pressed": True,
                            "dt": self.vary_duration(click_delay),
                        }
                    )
                else:
                    # Button release
                    if btn in locked_click_targets:
                        target_xy = locked_click_targets.pop(btn)
                        move_buffer.clear()  # Ignore sub-pixel micro-slip during stationary click hold
                        output.append(
                            {
                                "type": "click",
                                "x": target_xy[0],
                                "y": target_xy[1],
                                "button": btn,
                                "pressed": False,
                                "dt": self.vary_duration(max(0.018, edt)),
                            }
                        )
                        current_pos = target_xy
                    else:
                        # Intentional drag release
                        target_xy = self.apply_jitter(ex, ey, bounds=screen)
                        flush_moves_to_target(target_xy, extra_dt=0.0, ending_in_click_press=False)
                        output.append(
                            {
                                "type": "click",
                                "x": current_pos[0],
                                "y": current_pos[1],
                                "button": btn,
                                "pressed": False,
                                "dt": self.vary_duration(max(0.015, edt)),
                            }
                        )

            elif ev_type == "scroll":
                target_xy = self.apply_jitter(
                    ex,
                    ey,
                    radius=self.config.jitter_radius * 0.5,
                    bounds=screen,
                )
                if move_buffer or math.hypot(target_xy[0] - current_pos[0], target_xy[1] - current_pos[1]) > 4.0:
                    flush_moves_to_target(target_xy, extra_dt=0.0, ending_in_click_press=False)
                output.append(
                    {
                        "type": "scroll",
                        "x": current_pos[0],
                        "y": current_pos[1],
                        "dx": int(ev.get("dx", 0)),
                        "dy": int(ev.get("dy", 0)),
                        "dt": self.vary_duration(edt),
                    }
                )

        # Flush any trailing movement after the final click/scroll
        if move_buffer:
            last_mx, last_my, _ = move_buffer[-1]
            final_target = self.apply_jitter(last_mx, last_my, bounds=screen)
            flush_moves_to_target(final_target, extra_dt=0.0, ending_in_click_press=False)

        return output

    def build_preview_paths(
        self,
        events: Sequence[dict] | None = None,
        bounds: tuple[int, int, int, int] | None = None,
    ) -> dict[str, list[tuple[int, int]] | bool]:
        """
        Generate raw path polyline, simulated humanized Bezier polyline, and click markers
        for the Live Path Preview Canvas (360x120 px).
        Uses a sample multi-target trajectory when no macro is currently loaded.
        """
        screen = bounds if bounds is not None else get_virtual_screen_bounds()
        is_demo = not events

        if is_demo:
            min_x, min_y, max_x, max_y = screen
            w = max(400, max_x - min_x)
            h = max(300, max_y - min_y)
            source_events = [
                {"type": "move", "x": int(min_x + w * 0.12), "y": int(min_y + h * 0.76), "dt": 0.0},
                {"type": "click", "x": int(min_x + w * 0.12), "y": int(min_y + h * 0.76), "button": "left", "pressed": True, "dt": 0.02},
                {"type": "click", "x": int(min_x + w * 0.12), "y": int(min_y + h * 0.76), "button": "left", "pressed": False, "dt": 0.06},
                {"type": "click", "x": int(min_x + w * 0.42), "y": int(min_y + h * 0.24), "button": "left", "pressed": True, "dt": 0.35},
                {"type": "click", "x": int(min_x + w * 0.42), "y": int(min_y + h * 0.24), "button": "left", "pressed": False, "dt": 0.06},
                {"type": "click", "x": int(min_x + w * 0.72), "y": int(min_y + h * 0.68), "button": "left", "pressed": True, "dt": 0.38},
                {"type": "click", "x": int(min_x + w * 0.72), "y": int(min_y + h * 0.68), "button": "left", "pressed": False, "dt": 0.06},
                {"type": "click", "x": int(min_x + w * 0.89), "y": int(min_y + h * 0.30), "button": "left", "pressed": True, "dt": 0.32},
                {"type": "click", "x": int(min_x + w * 0.89), "y": int(min_y + h * 0.30), "button": "left", "pressed": False, "dt": 0.06},
            ]
        else:
            source_events = list(events)

        raw_points: list[tuple[int, int]] = []
        raw_clicks: list[tuple[int, int]] = []
        for ev in source_events:
            if "x" in ev and "y" in ev:
                pt = (int(round(float(ev["x"]))), int(round(float(ev["y"]))))
                if not raw_points or raw_points[-1] != pt:
                    raw_points.append(pt)
                if ev.get("type") == "click" and ev.get("pressed", False):
                    raw_clicks.append(pt)

        # Temporarily boost overshoot chance during preview when toggle is enabled so user clearly sees it
        saved_chance = self.config.overshoot_chance
        if self.config.micro_overshoot:
            self.config.overshoot_chance = 0.75
        try:
            sim_events = self.humanize_events(source_events, bounds=screen)
        finally:
            self.config.overshoot_chance = saved_chance

        human_points: list[tuple[int, int]] = []
        human_clicks: list[tuple[int, int]] = []
        for sev in sim_events:
            if "x" in sev and "y" in sev:
                pt = (int(sev["x"]), int(sev["y"]))
                if not human_points or human_points[-1] != pt:
                    human_points.append(pt)
                if sev.get("type") == "click" and sev.get("pressed", False):
                    human_clicks.append(pt)

        return {
            "is_demo": is_demo,
            "raw_points": raw_points,
            "raw_clicks": raw_clicks,
            "human_points": human_points,
            "human_clicks": human_clicks,
        }
