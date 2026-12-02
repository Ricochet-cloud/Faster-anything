"""Zero-dependency pure-Python PDF 1.4 renderer with TrueType CIDFont Korean embedding.

Used automatically as fallback when ReportLab is not installed (e.g. CI ``--locked --extra dev``).
Supports:
- Windows ``malgun.ttf`` / open-source TrueType Korean font embedding (Identity-H + ToUnicode CMap)
- Multi-page automatic pagination with running header/footer and page numbers
- Repeating table header rows when tables span page breaks
- Long-path and SHA-256 line wrapping
- Vector speedup bar + 95% CI whisker + T=1.10 threshold chart with legend
- Prominent ``FIXTURE`` badge stamped on EVERY page when ``fixture=True``
"""

from __future__ import annotations

import struct
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .fonts import ResolvedFont, wrap_text_lines
from .models import AssembledReport, ComparisonRow

PAGE_W = 595.28  # A4 points
PAGE_H = 841.89
MARGIN_L = 36.0
MARGIN_R = 36.0
MARGIN_T = 56.0
MARGIN_B = 42.0
CONTENT_W = PAGE_W - MARGIN_L - MARGIN_R


@dataclass(frozen=True)
class _TtfMetrics:
    font_name: str
    units_per_em: int
    ascent: int
    descent: int
    bbox: tuple[int, int, int, int]
    cmap: dict[int, int]
    widths: list[int]
    compressed_ttf: bytes
    raw_len: int


_TTF_CACHE: dict[tuple[str, int, int], _TtfMetrics] = {}


def _parse_ttf(path: Path) -> _TtfMetrics | None:
    stat = path.stat()
    cache_key = (str(path), stat.st_mtime_ns, stat.st_size)
    if cache_key in _TTF_CACHE:
        return _TTF_CACHE[cache_key]

    data = path.read_bytes()
    if len(data) < 12:
        return None
    sfnt_version, num_tables = struct.unpack_from(">IH", data, 0)
    if sfnt_version not in (0x00010000, 0x74727565):  # TrueType outlines only
        return None

    tables: dict[bytes, tuple[int, int]] = {}
    for i in range(num_tables):
        off = 12 + i * 16
        tag = data[off : off + 4]
        _, table_offset, table_len = struct.unpack_from(">III", data, off + 4)
        tables[tag] = (table_offset, table_len)

    required = (b"head", b"hhea", b"maxp", b"hmtx", b"cmap")
    if not all(tag in tables for tag in required):
        return None

    head_off, _ = tables[b"head"]
    units_per_em = struct.unpack_from(">H", data, head_off + 18)[0]
    x_min, y_min, x_max, y_max = struct.unpack_from(">hhhh", data, head_off + 36)

    hhea_off, _ = tables[b"hhea"]
    ascent, descent = struct.unpack_from(">hh", data, hhea_off + 4)
    num_hmetrics = struct.unpack_from(">H", data, hhea_off + 34)[0]

    maxp_off, _ = tables[b"maxp"]
    num_glyphs = struct.unpack_from(">H", data, maxp_off + 4)[0]

    hmtx_off, _ = tables[b"hmtx"]
    widths: list[int] = []
    last_w = units_per_em
    for gid in range(num_glyphs):
        if gid < num_hmetrics:
            adv = struct.unpack_from(">H", data, hmtx_off + gid * 4)[0]
            last_w = adv
        widths.append(int(round(last_w * 1000.0 / units_per_em)))

    cmap_off, _ = tables[b"cmap"]
    num_subtables = struct.unpack_from(">H", data, cmap_off + 2)[0]
    subtable_f12: int | None = None
    subtable_f4: int | None = None
    for i in range(num_subtables):
        plat_id, enc_id, rel_off = struct.unpack_from(">HHI", data, cmap_off + 4 + i * 8)
        abs_off = cmap_off + rel_off
        fmt = struct.unpack_from(">H", data, abs_off)[0]
        if fmt == 12 and (plat_id == 0 or (plat_id == 3 and enc_id == 10)):
            subtable_f12 = abs_off
        elif fmt == 4 and (plat_id == 0 or (plat_id == 3 and enc_id == 1)):
            subtable_f4 = abs_off

    cmap: dict[int, int] = {}
    if subtable_f12 is not None:
        num_groups = struct.unpack_from(">I", data, subtable_f12 + 12)[0]
        pos = subtable_f12 + 16
        for _ in range(num_groups):
            start_ch, end_ch, start_gid = struct.unpack_from(">III", data, pos)
            pos += 12
            if start_ch > 0xFFFF:
                continue
            limit = min(end_ch, 0xFFFF)
            for code in range(start_ch, limit + 1):
                gid = start_gid + (code - start_ch)
                if gid < num_glyphs:
                    cmap[code] = gid
    elif subtable_f4 is not None:
        seg_count_x2 = struct.unpack_from(">H", data, subtable_f4 + 6)[0]
        seg_count = seg_count_x2 // 2
        end_off = subtable_f4 + 14
        start_off = end_off + seg_count_x2 + 2
        delta_off = start_off + seg_count_x2
        range_off = delta_off + seg_count_x2
        for i in range(seg_count):
            end_c = struct.unpack_from(">H", data, end_off + i * 2)[0]
            start_c = struct.unpack_from(">H", data, start_off + i * 2)[0]
            id_delta = struct.unpack_from(">h", data, delta_off + i * 2)[0]
            id_range_pos = range_off + i * 2
            id_range = struct.unpack_from(">H", data, id_range_pos)[0]
            if start_c == 0xFFFF:
                continue
            for code in range(start_c, end_c + 1):
                if id_range == 0:
                    gid = (code + id_delta) & 0xFFFF
                else:
                    glyph_addr = id_range_pos + id_range + (code - start_c) * 2
                    if glyph_addr + 2 > len(data):
                        continue
                    gid = struct.unpack_from(">H", data, glyph_addr)[0]
                    if gid != 0:
                        gid = (gid + id_delta) & 0xFFFF
                if gid < num_glyphs:
                    cmap[code] = gid
    else:
        return None

    scale = 1000.0 / units_per_em
    metrics = _TtfMetrics(
        font_name=path.stem.replace(" ", ""),
        units_per_em=units_per_em,
        ascent=int(round(ascent * scale)),
        descent=int(round(descent * scale)),
        bbox=(
            int(round(x_min * scale)),
            int(round(y_min * scale)),
            int(round(x_max * scale)),
            int(round(y_max * scale)),
        ),
        cmap=cmap,
        widths=widths,
        compressed_ttf=zlib.compress(data, level=6),
        raw_len=len(data),
    )
    _TTF_CACHE[cache_key] = metrics
    return metrics


def _pdf_escape_ascii(text: str) -> str:
    safe = text.encode("latin-1", errors="replace").decode("latin-1")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


class _PageCanvas:
    def __init__(self, ttf: _TtfMetrics | None, used_gids: dict[int, int]) -> None:
        self._ops: list[str] = []
        self._ttf = ttf
        self._used_gids = used_gids

    def raw(self, op: str) -> None:
        self._ops.append(op)

    def fill_rect(
        self, x: float, y: float, w: float, h: float, rgb: tuple[float, float, float]
    ) -> None:
        r, g, b = rgb
        self._ops.append(f"q {r:.3f} {g:.3f} {b:.3f} rg {x:.2f} {y:.2f} {w:.2f} {h:.2f} re f Q")

    def stroke_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        rgb: tuple[float, float, float],
        width: float = 0.5,
    ) -> None:
        r, g, b = rgb
        self._ops.append(
            f"q {width:.2f} w {r:.3f} {g:.3f} {b:.3f} RG {x:.2f} {y:.2f} {w:.2f} {h:.2f} re S Q"
        )

    def line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        rgb: tuple[float, float, float],
        width: float = 0.7,
        dashed: bool = False,
    ) -> None:
        r, g, b = rgb
        dash = "[4 2] 0 d " if dashed else ""
        self._ops.append(
            f"q {width:.2f} w {dash}{r:.3f} {g:.3f} {b:.3f} RG "
            f"{x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S Q"
        )

    def text(
        self,
        x: float,
        y: float,
        value: str,
        size: float = 9.0,
        rgb: tuple[float, float, float] = (0.06, 0.09, 0.16),
    ) -> None:
        r, g, b = rgb
        if self._ttf is not None:
            hex_chunks: list[str] = []
            for ch in value:
                cp = ord(ch)
                gid = self._ttf.cmap.get(cp, self._ttf.cmap.get(ord("?"), 0))
                self._used_gids.setdefault(gid, cp)
                hex_chunks.append(f"{gid:04X}")
            hex_str = "".join(hex_chunks)
            self._ops.append(
                f"BT /F1 {size:.2f} Tf {r:.3f} {g:.3f} {b:.3f} rg "
                f"1 0 0 1 {x:.2f} {y:.2f} Tm <{hex_str}> Tj ET"
            )
        else:
            escaped = _pdf_escape_ascii(value)
            self._ops.append(
                f"BT /F1 {size:.2f} Tf {r:.3f} {g:.3f} {b:.3f} rg "
                f"1 0 0 1 {x:.2f} {y:.2f} Tm ({escaped}) Tj ET"
            )

    def content_bytes(self) -> bytes:
        return ("\n".join(self._ops) + "\n").encode("ascii")


class _BuiltinPdfBuilder:
    def __init__(self, report: AssembledReport, resolved_font: ResolvedFont) -> None:
        self.report = report
        self.resolved_font = resolved_font
        self.ttf = (
            _parse_ttf(resolved_font.regular_path)
            if resolved_font.regular_path is not None
            else None
        )
        self.used_gids: dict[int, int] = {}
        self.pages: list[_PageCanvas] = []
        self.y = PAGE_H - MARGIN_T
        self._new_page()

    def _new_page(self) -> None:
        canvas = _PageCanvas(self.ttf, self.used_gids)
        self.pages.append(canvas)
        self.y = PAGE_H - MARGIN_T

    @property
    def cur(self) -> _PageCanvas:
        return self.pages[-1]

    def ensure_space(self, height: float) -> None:
        if self.y - height < MARGIN_B:
            self._new_page()

    def add_heading(self, text: str, level: int = 1) -> None:
        size = 13.5 if level == 1 else 10.5
        pad_top = 10.0 if level == 1 else 6.0
        min_follow = 48.0 if level == 1 else 28.0
        self.ensure_space(size + pad_top + min_follow)
        self.y -= pad_top
        if level == 1:
            self.cur.fill_rect(MARGIN_L, self.y - 4.0, CONTENT_W, size + 6.0, (0.94, 0.96, 0.99))
            self.cur.line(
                MARGIN_L, self.y - 4.0, MARGIN_L + CONTENT_W, self.y - 4.0, (0.11, 0.31, 0.85), 1.0
            )
        self.cur.text(MARGIN_L + 4.0, self.y, text, size=size, rgb=(0.06, 0.09, 0.16))
        self.y -= size + 6.0

    def add_paragraph(self, text: str, size: float = 8.5) -> None:
        max_chars = int(CONTENT_W / (size * 0.56))
        lines = wrap_text_lines(text, max_chars)
        leading = size + 3.5
        for line in lines:
            self.ensure_space(leading)
            self.cur.text(MARGIN_L + 2.0, self.y - size, line, size=size)
            self.y -= leading
        self.y -= 2.0

    def add_table(
        self,
        headers: Sequence[str],
        rows: Sequence[Sequence[str]],
        col_ratios: Sequence[float],
        *,
        font_size: float = 7.6,
    ) -> None:
        total = sum(col_ratios)
        col_widths = [(r / total) * CONTENT_W for r in col_ratios]
        leading = font_size + 2.8

        def draw_row(cells: Sequence[str], *, is_header: bool) -> float:
            wrapped_cols: list[list[str]] = []
            max_lines = 1
            for cell, cw in zip(cells, col_widths, strict=True):
                max_chars = max(4, int((cw - 8.0) / (font_size * 0.63)))
                lines = wrap_text_lines(str(cell), max_chars)
                wrapped_cols.append(lines)
                max_lines = max(max_lines, len(lines))
            row_h = max_lines * leading + 6.0

            if self.y - row_h < MARGIN_B:
                self._new_page()
                if not is_header:
                    draw_row(headers, is_header=True)

            top_y = self.y
            bot_y = top_y - row_h
            bg = (0.91, 0.94, 0.98) if is_header else (1.0, 1.0, 1.0)
            self.cur.fill_rect(MARGIN_L, bot_y, CONTENT_W, row_h, bg)
            x = MARGIN_L
            for lines, cw in zip(wrapped_cols, col_widths, strict=True):
                self.cur.stroke_rect(x, bot_y, cw, row_h, (0.80, 0.84, 0.88), 0.4)
                ty = top_y - 3.0 - font_size
                for line in lines:
                    self.cur.text(x + 3.0, ty, line, size=font_size)
                    ty -= leading
                x += cw
            self.y = bot_y
            return row_h

        self.ensure_space(leading * 2 + 14.0)
        draw_row(headers, is_header=True)
        for row in rows:
            draw_row(row, is_header=False)
        self.y -= 6.0

    def add_speedup_chart(self, rows: Sequence[ComparisonRow], threshold: float) -> None:
        if not rows:
            return
        chart_h = max(95.0, 44.0 + len(rows) * 28.0)
        self.ensure_space(chart_h + 12.0)
        top_y = self.y
        bot_y = top_y - chart_h
        self.cur.fill_rect(MARGIN_L, bot_y, CONTENT_W, chart_h, (0.99, 0.99, 1.0))
        self.cur.stroke_rect(MARGIN_L, bot_y, CONTENT_W, chart_h, (0.80, 0.84, 0.88), 0.6)

        # Legend
        ly = top_y - 14.0
        self.cur.fill_rect(MARGIN_L + 8.0, ly, 10.0, 7.0, (0.15, 0.39, 0.92))
        self.cur.text(MARGIN_L + 22.0, ly, "전체 Speedup (B/C)", size=7.5)
        self.cur.line(MARGIN_L + 115.0, ly + 3.5, MARGIN_L + 130.0, ly + 3.5, (0.06, 0.09, 0.16), 1.3)
        self.cur.text(MARGIN_L + 134.0, ly, "95% CI", size=7.5)
        self.cur.fill_rect(MARGIN_L + 180.0, ly, 10.0, 7.0, (0.05, 0.58, 0.53))
        self.cur.text(MARGIN_L + 194.0, ly, "함수 Speedup", size=7.5)
        self.cur.line(
            MARGIN_L + 265.0, ly + 3.5, MARGIN_L + 282.0, ly + 3.5, (0.86, 0.15, 0.15), 1.3, dashed=True
        )
        self.cur.text(MARGIN_L + 286.0, ly, f"최소 기준 T={threshold:.2f}x", size=7.5)

        plot_x = MARGIN_L + 92.0
        plot_w = CONTENT_W - 135.0
        plot_top = top_y - 24.0
        plot_bot = bot_y + 18.0
        max_val = max(
            [threshold * 1.25, 1.5]
            + [r.ci95_upper for r in rows]
            + [r.speedup for r in rows]
            + [r.function_speedup for r in rows if r.function_speedup is not None]
        )
        x_max = max(2.0, max_val * 1.15)

        def x_of(val: float) -> float:
            return plot_x + (max(0.0, min(val, x_max)) / x_max) * plot_w

        # Axis & threshold T line
        self.cur.line(plot_x, plot_bot, plot_x + plot_w, plot_bot, (0.4, 0.45, 0.52), 0.7)
        tx = x_of(threshold)
        self.cur.line(tx, plot_bot, tx, plot_top, (0.86, 0.15, 0.15), 1.2, dashed=True)
        x1 = x_of(1.0)
        self.cur.line(x1, plot_bot, x1, plot_top, (0.5, 0.55, 0.62), 0.7, dashed=True)

        for idx, row in enumerate(rows):
            cy = plot_top - 14.0 - idx * 24.0
            self.cur.text(MARGIN_L + 6.0, cy - 2.0, row.candidate_id[:14], size=7.8)
            bx = x_of(row.speedup)
            color = (0.09, 0.64, 0.29) if row.meets_threshold else (0.15, 0.39, 0.92)
            self.cur.fill_rect(plot_x, cy - 4.0, max(2.0, bx - plot_x), 9.0, color)
            lo_x = x_of(row.ci95_lower)
            hi_x = x_of(row.ci95_upper)
            self.cur.line(lo_x, cy + 0.5, hi_x, cy + 0.5, (0.06, 0.09, 0.16), 1.2)
            self.cur.line(lo_x, cy - 3.0, lo_x, cy + 4.0, (0.06, 0.09, 0.16), 1.2)
            self.cur.line(hi_x, cy - 3.0, hi_x, cy + 4.0, (0.06, 0.09, 0.16), 1.2)
            self.cur.text(max(bx, hi_x) + 4.0, cy - 2.0, f"{row.speedup:.2f}x", size=7.2)

            if row.function_speedup is not None:
                fx = x_of(row.function_speedup)
                self.cur.fill_rect(plot_x, cy - 10.0, max(2.0, fx - plot_x), 4.5, (0.05, 0.58, 0.53))

        self.y = bot_y - 8.0

    def _stamp_headers_and_footers(self) -> None:
        total_pages = len(self.pages)
        result = self.report.report_model.result
        is_fixture = self.report.report_model.fixture
        for idx, page in enumerate(self.pages, start=1):
            # Running header
            header_y = PAGE_H - 28.0
            page.text(
                MARGIN_L,
                header_y,
                f"Faster-anything 보고서 | job={result.job_id} | outcome={result.outcome.value}",
                size=8.0,
                rgb=(0.28, 0.33, 0.41),
            )
            if is_fixture:
                badge_w = 138.0
                bx = PAGE_W - MARGIN_R - badge_w
                page.fill_rect(bx, header_y - 4.0, badge_w, 16.0, (0.86, 0.15, 0.15))
                page.text(
                    bx + 8.0,
                    header_y,
                    "FIXTURE · 합성 데이터",
                    size=8.5,
                    rgb=(1.0, 1.0, 1.0),
                )
            page.line(MARGIN_L, PAGE_H - 36.0, PAGE_W - MARGIN_R, PAGE_H - 36.0, (0.80, 0.84, 0.88), 0.6)
            # Running footer
            page.line(MARGIN_L, 30.0, PAGE_W - MARGIN_R, 30.0, (0.80, 0.84, 0.88), 0.5)
            page.text(
                MARGIN_L,
                18.0,
                f"오프라인 정적 PDF · 폰트: {self.resolved_font.name}",
                size=7.5,
                rgb=(0.40, 0.45, 0.52),
            )
            page.text(
                PAGE_W - MARGIN_R - 64.0,
                18.0,
                f"Page {idx} / {total_pages}",
                size=7.5,
                rgb=(0.40, 0.45, 0.52),
            )

    def _build_tounicode_cmap(self) -> bytes:
        entries = sorted(self.used_gids.items())
        lines = [
            "/CIDInit /ProcSet findresource begin",
            "12 dict begin",
            "begincmap",
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
            "/CMapName /Adobe-Identity-UCS def",
            "/CMapType 2 def",
            "1 begincodespacerange",
            "<0000> <FFFF>",
            "endcodespacerange",
        ]
        chunk_size = 100
        for i in range(0, len(entries), chunk_size):
            chunk = entries[i : i + chunk_size]
            lines.append(f"{len(chunk)} beginbfchar")
            for gid, cp in chunk:
                if cp <= 0xFFFF:
                    lines.append(f"<{gid:04X}> <{cp:04X}>")
                else:
                    lines.append(f"<{gid:04X}> <003F>")
            lines.append("endbfchar")
        lines.extend(
            [
                "endcmap",
                "CMapName currentdict /CMap defineresource pop",
                "end",
                "end",
            ]
        )
        return ("\n".join(lines) + "\n").encode("ascii")

    def serialize(self) -> bytes:
        self._stamp_headers_and_footers()

        objects: list[bytes] = []

        def add_obj(body: bytes) -> int:
            objects.append(body)
            return len(objects)

        catalog_id = add_obj(b"")  # placeholder 1
        pages_id = add_obj(b"")  # placeholder 2

        if self.ttf is not None:
            font_stream_id = add_obj(
                f"<< /Length {len(self.ttf.compressed_ttf)} /Length1 {self.ttf.raw_len} "
                f"/Filter /FlateDecode >>\nstream\n".encode("ascii")
                + self.ttf.compressed_ttf
                + b"\nendstream"
            )
            x0, y0, x1, y1 = self.ttf.bbox
            font_desc_id = add_obj(
                (
                    f"<< /Type /FontDescriptor /FontName /{self.ttf.font_name} "
                    f"/Flags 32 /FontBBox [{x0} {y0} {x1} {y1}] /ItalicAngle 0 "
                    f"/Ascent {self.ttf.ascent} /Descent {self.ttf.descent} "
                    f"/CapHeight {self.ttf.ascent} /StemV 80 "
                    f"/FontFile2 {font_stream_id} 0 R >>"
                ).encode("ascii")
            )
            w_parts = [
                f"{gid} [{self.ttf.widths[gid]}]"
                for gid in sorted(self.used_gids)
                if gid < len(self.ttf.widths)
            ]
            w_array = " ".join(w_parts)
            cid_font_id = add_obj(
                (
                    f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /{self.ttf.font_name} "
                    f"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
                    f"/FontDescriptor {font_desc_id} 0 R /DW 1000 "
                    f"/W [ {w_array} ] /CIDToGIDMap /Identity >>"
                ).encode("ascii")
            )
            tounicode_raw = zlib.compress(self._build_tounicode_cmap(), level=6)
            tounicode_id = add_obj(
                f"<< /Length {len(tounicode_raw)} /Filter /FlateDecode >>\nstream\n".encode("ascii")
                + tounicode_raw
                + b"\nendstream"
            )
            font_obj_id = add_obj(
                (
                    f"<< /Type /Font /Subtype /Type0 /BaseFont /{self.ttf.font_name} "
                    f"/Encoding /Identity-H /DescendantFonts [{cid_font_id} 0 R] "
                    f"/ToUnicode {tounicode_id} 0 R >>"
                ).encode("ascii")
            )
        else:
            font_obj_id = add_obj(
                b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
            )

        page_ids: list[int] = []
        for page in self.pages:
            raw_stream = zlib.compress(page.content_bytes(), level=6)
            content_id = add_obj(
                f"<< /Length {len(raw_stream)} /Filter /FlateDecode >>\nstream\n".encode("ascii")
                + raw_stream
                + b"\nendstream"
            )
            page_id = add_obj(
                (
                    f"<< /Type /Page /Parent {pages_id} 0 R "
                    f"/MediaBox [0 0 {PAGE_W:.2f} {PAGE_H:.2f}] "
                    f"/Resources << /Font << /F1 {font_obj_id} 0 R >> >> "
                    f"/Contents {content_id} 0 R >>"
                ).encode("ascii")
            )
            page_ids.append(page_id)

        kids = " ".join(f"{pid} 0 R" for pid in page_ids)
        objects[pages_id - 1] = (
            f"<< /Type /Pages /Count {len(page_ids)} /Kids [ {kids} ] >>".encode("ascii")
        )
        objects[catalog_id - 1] = (
            f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii")
        )

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets: list[int] = [0]
        for idx, body in enumerate(objects, start=1):
            offsets.append(len(out))
            out.extend(f"{idx} 0 obj\n".encode("ascii"))
            out.extend(body)
            out.extend(b"\nendobj\n")

        xref_offset = len(out)
        out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
        out.extend(b"0000000000 65535 f \n")
        for off in offsets[1:]:
            out.extend(f"{off:010d} 00000 n \n".encode("ascii"))

        out.extend(
            (
                f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
                f"startxref\n{xref_offset}\n%%EOF\n"
            ).encode("ascii")
        )
        return bytes(out)


def render_builtin_pdf(report: AssembledReport, resolved_font: ResolvedFont) -> bytes:
    """Render a complete Korean PDF using the zero-dependency built-in PDF 1.4 engine."""
    builder = _BuiltinPdfBuilder(report, resolved_font)
    result = report.report_model.result

    builder.add_heading(report.title, level=1)
    builder.add_paragraph(
        f"코어 판정: {result.outcome.value} | 채택 후보: {result.selected_candidate_id or '없음 (원본 유지)'} | "
        f"모드: {report.optimization_mode.value} | 범위: {report.requested_scope} | "
        f"단계: {report.phase} | 최소 개선폭 T={report.threshold:.2f}x"
    )
    if report.report_model.fixture:
        builder.add_paragraph(
            "[FIXTURE] 이 문서는 합성 테스트 데이터(fixture=True) 기반이며 실제 채택 근거가 아닙니다."
        )

    # 1. Mode / Scope / Coverage
    builder.add_heading("1. 모드 · 포팅 범위 · 누락", level=1)
    cov = report.coverage
    builder.add_table(
        ["항목", "값"],
        [
            ["최적화 모드", report.optimization_mode.value],
            ["요청 범위", report.requested_scope],
            ["커버리지", cov.coverage.value if cov else "N/A"],
            ["포팅 대상", ", ".join(cov.covered) if cov and cov.covered else "없음"],
            ["누락 항목", ", ".join(cov.missing) if cov and cov.missing else "없음"],
        ],
        [0.28, 0.72],
    )

    # 2. Recommendations & Override
    builder.add_heading("2. 언어 추천 근거 · Override", level=1)
    rec_rows: list[list[str]] = []
    if report.language_recommendation is not None:
        for fn_name, langs in sorted(report.language_recommendation.recommendations.items()):
            rec_rows.append(
                [
                    fn_name,
                    ", ".join(langs),
                    report.language_recommendation.rationale.get(fn_name, ""),
                    report.language_overrides.get(fn_name, "—"),
                ]
            )
    if not rec_rows:
        rec_rows = [["—", "—", "기록된 추천 근거 없음", "—"]]
    builder.add_table(["함수", "추천 언어", "근거", "Override"], rec_rows, [0.20, 0.18, 0.44, 0.18])

    # 3. Provenance, public I/O, environment, repro commands
    builder.add_heading("3. 원본 · 후보 · 공개 입출력 · 환경 · 재현 명령", level=1)
    target_rows = [
        [
            t.target_id,
            t.role,
            t.language,
            t.entrypoint_or_wrapper,
            t.binary_path or "—",
            "PASS" if t.correctness_passed else "FAIL",
        ]
        for t in report.targets
    ] or [["—", "—", "—", "—", "—", "—"]]
    builder.add_table(
        ["대상 ID", "역할", "언어", "진입점/래퍼 경로", "바이너리 경로", "정확성"],
        target_rows,
        [0.14, 0.10, 0.10, 0.30, 0.26, 0.10],
    )
    if report.environment:
        builder.add_table(
            ["환경 항목", "값"],
            [[k, v] for k, v in sorted(report.environment.items())],
            [0.28, 0.72],
        )
    if report.repro_commands:
        builder.add_table(
            ["재현 명령"],
            [[cmd] for cmd in report.repro_commands],
            [1.0],
        )

    # 4. Execution boundaries & telemetry
    builder.add_heading("4. 실제 경로 · native_calls / fallback_calls · 측정 경계", level=1)
    for boundary in report.measurement_boundaries:
        builder.add_paragraph(f"- {boundary}")
    tel_rows = [
        [
            t.target_id,
            t.workload_id,
            "—" if t.native_calls is None else str(t.native_calls),
            "—" if t.fallback_calls is None else str(t.fallback_calls),
            "예" if t.all_fallback else "아니오",
            "포함" if t.eligible_for_improvement else f"제외({t.exclusion_reason or 'excluded'})",
        ]
        for t in report.telemetry
    ] or [["—", "—", "—", "—", "—", "—"]]
    builder.add_table(
        ["대상 ID", "Workload", "native", "fallback", "all_fallback", "적격성"],
        tel_rows,
        [0.16, 0.24, 0.12, 0.12, 0.14, 0.22],
    )

    # 5. Lineage & Costs
    builder.add_heading("5. 수정 계보 · 시도 · 분리 비용", level=1)
    if report.lineage:
        builder.add_table(
            ["시도 ID", "부모", "후보 ID", "언어", "단계", "상태", "요약"],
            [
                [
                    entry.attempt_id,
                    entry.parent_attempt_id or "root",
                    entry.candidate_id,
                    entry.language,
                    entry.stage,
                    entry.status,
                    entry.summary,
                ]
                for entry in report.lineage
            ],
            [0.12, 0.12, 0.14, 0.10, 0.12, 0.10, 0.30],
        )
    if report.cost_breakdowns:
        builder.add_table(
            ["대상 ID", "정상 중앙값(ns)", "Cold Init(ns)", "Import Init(ns)", "빌드(ms)", "모델(USD)"],
            [
                [
                    c.target_id,
                    f"{c.steady_state_median_ns:,.0f}" if c.steady_state_median_ns else "—",
                    f"{c.cold_init_ns:,}" if c.cold_init_ns is not None else "—",
                    f"{c.import_init_ns:,}" if c.import_init_ns is not None else "—",
                    f"{c.build_cost_ms:.2f}" if c.build_cost_ms is not None else "—",
                    f"{c.model_cost_usd:.4f}" if c.model_cost_usd is not None else "—",
                ]
                for c in report.cost_breakdowns
            ],
            [0.18, 0.20, 0.18, 0.18, 0.13, 0.13],
        )

    # 6. Static & Dynamic Evidence
    builder.add_heading("6. 정적 · 동적 검증 근거", level=1)
    if report.static_evidence:
        builder.add_table(
            ["후보 ID", "정적 상태", "필수완료", "차단수", "위임 의무 ID", "요약"],
            [
                [
                    s.candidate_id,
                    s.status.value,
                    "예" if s.required_checks_complete else "아니오",
                    str(s.blocking_diagnostic_count),
                    ", ".join(s.delegated_obligation_ids) or "—",
                    s.summary,
                ]
                for s in report.static_evidence
            ],
            [0.15, 0.12, 0.10, 0.08, 0.25, 0.30],
        )
    if report.dynamic_evidence:
        builder.add_table(
            ["후보 ID", "단계", "동적 상태", "의무(통과/실행)", "함수/통합", "반례수", "요약"],
            [
                [
                    d.candidate_id,
                    d.phase,
                    d.status.value,
                    f"{d.obligations_passed}/{d.obligations_executed}",
                    f"{d.function_cases_passed}/{d.integration_cases_passed}",
                    str(d.counterexample_count),
                    d.summary,
                ]
                for d in report.dynamic_evidence
            ],
            [0.14, 0.16, 0.12, 0.14, 0.12, 0.08, 0.24],
        )

    # 7. Statistics, Chart, Raw Samples, Retention & Limitations
    builder.add_heading("7. 전체/함수 통계 · 95% 신뢰구간 · 원본 유지 사유 · 한계", level=1)
    builder.add_speedup_chart(report.comparison_rows, report.threshold)
    comp_rows = [
        [
            r.candidate_id,
            f"{r.speedup:.4f}x",
            f"[{r.ci95_lower:.4f}, {r.ci95_upper:.4f}]",
            f"{r.percent_reduction:.2f}%" if r.percent_reduction is not None else "—",
            f"{r.function_speedup:.4f}x" if r.function_speedup is not None else "—",
            r.threshold_relation,
        ]
        for r in report.comparison_rows
    ] or [["—", "—", "—", "—", "—", "—"]]
    builder.add_table(
        ["후보 ID", "Speedup(B/C)", "95% CI", "단축률", "함수 Speedup", f"T={report.threshold:.2f} 판정"],
        comp_rows,
        [0.16, 0.14, 0.22, 0.12, 0.14, 0.22],
    )

    if report.sample_rows:
        builder.add_heading("원시 표본 표 (CSV 동일 sample_id)", level=2)
        builder.add_table(
            ["sample_id", "경계", "대상 ID", "Workload", "블록", "elapsed(ns)", "적격성"],
            [
                [
                    s.sample_id,
                    s.boundary,
                    s.target_id,
                    s.workload_id,
                    s.block_id,
                    f"{s.elapsed:,}",
                    "포함" if s.eligible_for_improvement else f"제외({s.exclusion_reason or ''})",
                ]
                for s in report.sample_rows
            ],
            [0.34, 0.11, 0.12, 0.14, 0.08, 0.11, 0.10],
            font_size=7.0,
        )

    for reason in result.reasons:
        builder.add_paragraph(f"- 코어 결정 사유: {reason}")
    for reason in report.baseline_retention_reasons:
        builder.add_paragraph(f"- 원본 유지 사유: {reason}")
    for lim in report.limitations:
        builder.add_paragraph(f"- 한계: {lim}")

    # 8. Hash ledger
    builder.add_heading("8. 모든 암호화 해시 (SHA-256)", level=1)
    hash_rows = [
        [h.label, h.path_or_scope, h.sha256] for h in report.hash_entries
    ] or [["—", "—", "—"]]
    builder.add_table(
        ["구분", "경로 / 대상", "SHA-256"],
        hash_rows,
        [0.22, 0.34, 0.44],
        font_size=7.0,
    )

    return builder.serialize()
