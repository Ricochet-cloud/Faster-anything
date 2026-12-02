"""Korean TrueType font discovery (Windows malgun.ttf + open-source fallback) and text wrapping."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

BUNDLED_FONTS_DIR = Path(__file__).with_name("fonts")


@dataclass(frozen=True)
class ResolvedFont:
    """Resolved regular (and optional bold) TrueType font paths for Korean PDF rendering."""

    name: str
    regular_path: Path | None
    bold_path: Path | None
    supports_korean: bool


def _first_existing(candidates: list[Path]) -> Path | None:
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def resolve_korean_font(explicit_path: Path | str | None = None) -> ResolvedFont:
    """Resolve a Korean-capable TrueType font with deterministic Windows & open-source fallbacks.

    Search order:
    1. Explicit ``explicit_path`` or ``FA_REPORT_FONT_PATH`` environment variable.
    2. Windows ``malgun.ttf`` (with ``malgunbd.ttf`` bold).
    3. Bundled open-source Korean font under ``src/fasteranything/reports/fonts/``.
    4. System open-source Korean TrueType fonts (NanumGothic, NotoSansKR, UnDotum).
    5. Fallback to built-in Helvetica (ASCII-safe) when no TTF is installed.
    """
    env_override = os.environ.get("FA_REPORT_FONT_PATH")
    override = explicit_path or env_override
    if override:
        p = Path(override)
        if p.is_file():
            return ResolvedFont(name=p.stem, regular_path=p, bold_path=None, supports_korean=True)

    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    malgun = win_fonts / "malgun.ttf"
    if malgun.is_file():
        malgun_bold = win_fonts / "malgunbd.ttf"
        return ResolvedFont(
            name="MalgunGothic",
            regular_path=malgun,
            bold_path=malgun_bold if malgun_bold.is_file() else None,
            supports_korean=True,
        )

    bundled_candidates = [
        BUNDLED_FONTS_DIR / "NanumGothic.ttf",
        BUNDLED_FONTS_DIR / "NotoSansKR-Regular.ttf",
        BUNDLED_FONTS_DIR / "Pretendard-Regular.ttf",
    ]
    bundled = _first_existing(bundled_candidates)
    if bundled is not None:
        bundled_bold = _first_existing(
            [
                BUNDLED_FONTS_DIR / "NanumGothicBold.ttf",
                BUNDLED_FONTS_DIR / "NotoSansKR-Bold.ttf",
                BUNDLED_FONTS_DIR / "Pretendard-Bold.ttf",
            ]
        )
        return ResolvedFont(
            name=bundled.stem,
            regular_path=bundled,
            bold_path=bundled_bold,
            supports_korean=True,
        )

    system_korean = [
        win_fonts / "NanumGothic.ttf",
        win_fonts / "NotoSansKR-VF.ttf",
        win_fonts / "HANDotum.ttf",
        Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"),
        Path("/usr/share/fonts/truetype/nanum/NanumBarunGothic.ttf"),
        Path("/usr/share/fonts/opentype/noto/NotoSansKR-Regular.otf"),
        Path("/usr/share/fonts/truetype/noto/NotoSansKR-Regular.ttf"),
        Path("/usr/share/fonts/truetype/unfonts-core/UnDotum.ttf"),
        Path("/Library/Fonts/AppleGothic.ttf"),
    ]
    found = _first_existing(system_korean)
    if found is not None:
        return ResolvedFont(
            name=found.stem,
            regular_path=found,
            bold_path=None,
            supports_korean=True,
        )

    latin_fallbacks = [
        win_fonts / "arial.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
    ]
    latin = _first_existing(latin_fallbacks)
    if latin is not None:
        return ResolvedFont(
            name=latin.stem,
            regular_path=latin,
            bold_path=None,
            supports_korean=False,
        )

    return ResolvedFont(name="Helvetica", regular_path=None, bold_path=None, supports_korean=False)


_BREAK_AFTER = re.compile(r"([/\\_\-.:,;])")


def insert_break_hints(text: str, *, max_token_len: int = 20) -> str:
    """Insert zero-width spaces so long paths, sample IDs, and SHA-256 hashes wrap cleanly."""
    hinted = _BREAK_AFTER.sub("\\1\u200b", text)
    chunks: list[str] = []
    for part in hinted.split("\u200b"):
        if len(part) <= max_token_len:
            chunks.append(part)
        else:
            for i in range(0, len(part), max_token_len):
                chunks.append(part[i : i + max_token_len])
    return "\u200b".join(chunks)


def wrap_text_lines(text: str, max_chars: int) -> list[str]:
    """Wrap arbitrary Korean/Latin/path strings into lines bounded by visual char width."""
    if max_chars < 4:
        max_chars = 4
    lines: list[str] = []
    for raw_paragraph in text.splitlines() or [""]:
        if not raw_paragraph:
            lines.append("")
            continue
        current = ""
        current_width = 0.0
        for ch in raw_paragraph:
            char_w = 1.7 if ord(ch) > 0x1100 else 1.0
            if current and current_width + char_w > max_chars:
                # Prefer breaking after path separator or space near the end of current line.
                break_idx = -1
                for sep in (" ", "/", "\\", "_", "-", ":", "."):
                    pos = current.rfind(sep)
                    if pos >= max(1, len(current) // 2):
                        break_idx = max(break_idx, pos + 1)
                if break_idx > 0 and break_idx < len(current):
                    lines.append(current[:break_idx].rstrip())
                    rem = current[break_idx:] + ch
                    current = rem
                    current_width = sum(1.7 if ord(c) > 0x1100 else 1.0 for c in current)
                else:
                    lines.append(current)
                    current = ch
                    current_width = char_w
            else:
                current += ch
                current_width += char_w
        if current:
            lines.append(current)
    return lines or [""]
