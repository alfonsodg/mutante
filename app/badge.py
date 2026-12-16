"""Shields-style SVG badge for a mutation score."""

from __future__ import annotations


def score_color(score: int) -> str:
    if score >= 80:
        return "#2f9e44"
    if score >= 60:
        return "#f08c00"
    if score >= 40:
        return "#e8590c"
    return "#c92a2a"


def render_badge_svg(score: int, label: str = "mutation score") -> str:
    score = max(0, min(100, int(score)))
    value = f"{score}%"
    color = score_color(score)
    label_width = 7 * len(label) + 12
    value_width = 8 * len(value) + 12
    total = label_width + value_width
    label_x = label_width / 2
    value_x = label_width + value_width / 2
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total}" height="20" '
        'role="img" aria-label="' + label + ": " + value + '">'
        f'<rect width="{label_width}" height="20" fill="#555"/>'
        f'<rect x="{label_width}" width="{value_width}" height="20" fill="{color}"/>'
        f'<g fill="#fff" text-anchor="middle" '
        'font-family="Verdana,Geneva,DejaVu Sans,sans-serif" font-size="11">'
        f'<text x="{label_x}" y="14">{label}</text>'
        f'<text x="{value_x}" y="14">{value}</text>'
        "</g></svg>"
    )
