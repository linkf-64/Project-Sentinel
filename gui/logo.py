"""Sentinel robot logo as an SVG template (Qt-free, so it can also be exported from a script).

The accent colour drives the eyes, antenna beacon, ear lights, forehead chip and circuit traces,
so one design serves every model: Qwen green, Sentinel blue, Heretic red.
"""
from __future__ import annotations

import math

STATES = ("idle", "listening", "thinking", "tool", "speaking", "error")
_BAR_OFFSETS = (0.0, 0.17, 0.5, 0.28, 0.67)  # so the five grille bars do not move in step


def _wave(t: float, period: float, offset: float = 0.0) -> float:
    """0..1..0 over one period (a smooth pulse)."""
    return 0.5 - 0.5 * math.cos(2 * math.pi * (t / period + offset))


def robot_pose(state: str, t: float) -> dict:
    """How the robot looks at time `t` (seconds) in an app state. Keys match logo_svg's `pose`.

    idle: blinks every 4.5 s. listening: eyes wide, grille follows a mic level, visor glows.
    thinking: eyes scan left/right, visor glows. tool: antenna and forehead chip blink.
    speaking: grille moves like a mouth. error: eyes flash (the widget also turns the robot red).
    """
    pose = {"eye_sy": 1.0, "eye_dx": 0.0, "eye_op": 1.0, "bars": [1.0] * 5, "tip": 1.0, "chip": [1.0] * 3, "glow": 1.0}
    if state == "idle":
        ph = (t % 4.5) / 4.5
        if 0.92 <= ph < 0.95:
            pose["eye_sy"] = 1 - (ph - 0.92) / 0.03 * 0.88
        elif 0.95 <= ph < 0.98:
            pose["eye_sy"] = 0.12 + (ph - 0.95) / 0.03 * 0.88
    elif state == "listening":
        pose["eye_sy"] = 1.3
        pose["bars"] = [0.35 + 0.65 * _wave(t, 0.9, o) for o in _BAR_OFFSETS]
        pose["glow"] = 0.35 + 0.65 * _wave(t, 1.2)
    elif state == "thinking":
        pose["eye_dx"] = -10 * math.cos(2 * math.pi * t / 1.4)
        pose["glow"] = 0.35 + 0.65 * _wave(t, 1.4)
    elif state == "tool":
        pose["tip"] = 1.0 if (t % 0.6) < 0.3 else 0.15
        pose["chip"] = [1.0 if ((t - 0.2 * i) % 0.6) < 0.3 else 0.15 for i in range(3)]
    elif state == "speaking":
        pose["bars"] = [0.3 + 0.8 * _wave(t, 0.64, o) for o in _BAR_OFFSETS]
    elif state == "error":
        pose["eye_op"] = 1.0 if (t % 0.5) < 0.25 else 0.1
    return pose


def _scale_about(cx: float, cy: float, sx: float, sy: float) -> str:
    return f"translate({cx:.2f} {cy:.2f}) scale({sx:.3f} {sy:.3f}) translate({-cx:.2f} {-cy:.2f})"


def logo_svg(accent: str, px: int = 256, card: bool = False, pose: dict | None = None) -> str:
    """Return the logo as SVG text, rendered at `px` x `px`. `card` adds the dark rounded app-icon card.
    `pose` (from robot_pose) animates eyes, grille, antenna, chip and glow; None gives the still logo."""
    if pose is None:
        grille = "".join(
            f'<rect x="{96 + i * 14}" y="164" width="8" height="22" rx="3" fill="#14171c"/>' for i in range(5)
        )
        chip = "".join(f'<rect x="{117 + i * 9}" y="72" width="4" height="4" fill="{accent}"/>' for i in range(3))
        eyes = f"""<rect x="80" y="108" width="36" height="20" rx="4" fill="{accent}"/>
  <rect x="140" y="108" width="36" height="20" rx="4" fill="{accent}"/>
  <rect x="84" y="111" width="28" height="3" rx="1.5" fill="#ffffff" opacity="0.55"/>
  <rect x="144" y="111" width="28" height="3" rx="1.5" fill="#ffffff" opacity="0.55"/>"""
        tip_op = glow_op = 1.0
    else:
        grille = "".join(
            f'<rect x="{96 + i * 14}" y="164" width="8" height="22" rx="3" fill="#14171c" '
            f'transform="{_scale_about(100 + i * 14, 175, 1, pose["bars"][i])}"/>' for i in range(5))
        chip = "".join(f'<rect x="{117 + i * 9}" y="72" width="4" height="4" fill="{accent}" '
                       f'opacity="{pose["chip"][i]:.2f}"/>' for i in range(3))
        eye = []
        for x in (80, 140):
            eye.append(f'<g transform="{_scale_about(x + 18, 118, 1, pose["eye_sy"])}">'
                       f'<rect x="{x}" y="108" width="36" height="20" rx="4" fill="{accent}"/>'
                       f'<rect x="{x + 4}" y="111" width="28" height="3" rx="1.5" fill="#ffffff" opacity="0.55"/></g>')
        eyes = f'<g transform="translate({pose["eye_dx"]:.2f} 0)" opacity="{pose["eye_op"]:.2f}">{"".join(eye)}</g>'
        tip_op, glow_op = pose["tip"], pose["glow"]
    bg = '<rect width="256" height="256" rx="56" fill="#0b0b0e"/>' if card else ""
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" width="{px}" height="{px}">
  <!-- Sentinel robot mark: octagonal armoured head, antenna beacon, ear modules, LED visor, vent grille. -->
  <defs>
    <linearGradient id="metal" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#6b7380"/><stop offset="1" stop-color="#2a2f37"/>
    </linearGradient>
    <linearGradient id="plate" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#e3e7ec"/><stop offset="1" stop-color="#9aa2ad"/>
    </linearGradient>
    <radialGradient id="glow" cx="0.5" cy="0.5" r="0.5">
      <stop offset="0" stop-color="{accent}" stop-opacity="0.55"/><stop offset="1" stop-color="{accent}" stop-opacity="0"/>
    </radialGradient>
  </defs>
  {bg}
  <circle cx="128" cy="16" r="16" fill="url(#glow)"/>
  <rect x="123" y="16" width="10" height="30" rx="3" fill="#2a2f37"/>
  <circle cx="128" cy="16" r="8" fill="{accent}" opacity="{tip_op:.2f}"/>
  <rect x="14" y="98" width="26" height="64" rx="6" fill="url(#metal)"/>
  <rect x="216" y="98" width="26" height="64" rx="6" fill="url(#metal)"/>
  <rect x="21" y="112" width="8" height="36" rx="3" fill="{accent}"/>
  <rect x="227" y="112" width="8" height="36" rx="3" fill="{accent}"/>
  <path d="M72 40 H184 L224 80 V180 L184 228 H72 L32 180 V80 Z" fill="url(#metal)"/>
  <path d="M82 58 H174 L204 88 V172 L172 208 H84 L52 172 V88 Z" fill="url(#plate)"/>
  <circle cx="74" cy="84" r="5" fill="#6b7380"/><circle cx="182" cy="84" r="5" fill="#6b7380"/>
  <rect x="112" y="68" width="32" height="12" rx="3" fill="#14171c"/>{chip}
  <ellipse cx="128" cy="118" rx="104" ry="36" fill="url(#glow)" opacity="{glow_op:.2f}"/>
  <path d="M60 98 H196 L188 140 H68 Z" fill="#14171c"/>
  {eyes}
  <path d="M60 150 H74 L80 156 V170" stroke="{accent}" stroke-width="3" fill="none" stroke-linecap="round" opacity="0.85"/>
  <path d="M196 150 H182 L176 156 V170" stroke="{accent}" stroke-width="3" fill="none" stroke-linecap="round" opacity="0.85"/>
  {grille}
</svg>
"""
