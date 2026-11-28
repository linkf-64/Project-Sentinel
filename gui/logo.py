"""Sentinel robot logo as an SVG template (Qt-free, so it can also be exported from a script).

The accent colour drives the eyes, antenna beacon, ear lights, forehead chip and circuit traces,
so one design serves every model: Qwen green, Sentinel blue, Heretic red.
"""
from __future__ import annotations


def logo_svg(accent: str, px: int = 256, card: bool = False) -> str:
    """Return the logo as SVG text, rendered at `px` x `px`. `card` adds the dark rounded app-icon card."""
    grille = "".join(f'<rect x="{96 + i * 14}" y="164" width="8" height="22" rx="3" fill="#14171c"/>' for i in range(5))
    chip = "".join(f'<rect x="{117 + i * 9}" y="72" width="4" height="4" fill="{accent}"/>' for i in range(3))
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
  <circle cx="128" cy="16" r="8" fill="{accent}"/>
  <rect x="14" y="98" width="26" height="64" rx="6" fill="url(#metal)"/>
  <rect x="216" y="98" width="26" height="64" rx="6" fill="url(#metal)"/>
  <rect x="21" y="112" width="8" height="36" rx="3" fill="{accent}"/>
  <rect x="227" y="112" width="8" height="36" rx="3" fill="{accent}"/>
  <path d="M72 40 H184 L224 80 V180 L184 228 H72 L32 180 V80 Z" fill="url(#metal)"/>
  <path d="M82 58 H174 L204 88 V172 L172 208 H84 L52 172 V88 Z" fill="url(#plate)"/>
  <circle cx="74" cy="84" r="5" fill="#6b7380"/><circle cx="182" cy="84" r="5" fill="#6b7380"/>
  <rect x="112" y="68" width="32" height="12" rx="3" fill="#14171c"/>{chip}
  <ellipse cx="128" cy="118" rx="104" ry="36" fill="url(#glow)"/>
  <path d="M60 98 H196 L188 140 H68 Z" fill="#14171c"/>
  <rect x="80" y="108" width="36" height="20" rx="4" fill="{accent}"/>
  <rect x="140" y="108" width="36" height="20" rx="4" fill="{accent}"/>
  <rect x="84" y="111" width="28" height="3" rx="1.5" fill="#ffffff" opacity="0.55"/>
  <rect x="144" y="111" width="28" height="3" rx="1.5" fill="#ffffff" opacity="0.55"/>
  <path d="M60 150 H74 L80 156 V170" stroke="{accent}" stroke-width="3" fill="none" stroke-linecap="round" opacity="0.85"/>
  <path d="M196 150 H182 L176 156 V170" stroke="{accent}" stroke-width="3" fill="none" stroke-linecap="round" opacity="0.85"/>
  {grille}
</svg>
"""
