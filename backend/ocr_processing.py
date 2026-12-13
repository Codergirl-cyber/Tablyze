"""OCR helpers for scanned PDF pages."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from statistics import median
from typing import Any

logger = logging.getLogger(__name__)

_engine: Any = None
_engine_lock = threading.Lock()


class OCRProcessingError(Exception):
    """Raised when the OCR engine cannot process a page."""


@dataclass(frozen=True)
class _TextSpan:
    text: str
    left: float
    top: float
    right: float
    bottom: float
    slope: float

    @property
    def center_y(self) -> float:
        return (self.top + self.bottom) / 2

    @property
    def center_x(self) -> float:
        return (self.left + self.right) / 2

    @property
    def height(self) -> float:
        return self.bottom - self.top

    def row_position(self, slope: float) -> float:
        return self.center_y - slope * self.center_x


@dataclass
class OCRPageExtraction:
    text: str
    table_rows: list[list[list[str]]]
    low_confidence: bool
    table_debug: list[dict[str, Any]] = field(default_factory=list)


def _get_engine() -> Any:
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                try:
                    from rapidocr_onnxruntime import RapidOCR
                except ImportError as exc:
                    raise OCRProcessingError(
                        "OCR support is unavailable. Install the backend requirements and retry."
                    ) from exc
                _engine = RapidOCR()
    return _engine


def _group_spans_into_lines(
    spans: list[_TextSpan],
    slope: float = 0.0,
) -> list[list[_TextSpan]]:
    lines: list[list[_TextSpan]] = []
    for span in sorted(spans, key=lambda item: (item.row_position(slope), item.left)):
        matching_line = None
        for line in reversed(lines):
            line_center = median(item.row_position(slope) for item in line)
            line_height = median(item.height for item in line)
            tolerance = max(4.0, min(span.height, line_height) * 0.45)
            if abs(span.row_position(slope) - line_center) <= tolerance:
                matching_line = line
                break
            if line_center < span.row_position(slope) - max(
                span.height, line_height
            ):
                break

        if matching_line is None:
            lines.append([span])
        else:
            matching_line.append(span)

    return [
        _merge_adjacent_spans(sorted(line, key=lambda item: item.left))
        for line in lines
    ]


def _merge_adjacent_spans(spans: list[_TextSpan]) -> list[_TextSpan]:
    if len(spans) < 2:
        return spans

    typical_height = median(span.height for span in spans)
    merged: list[_TextSpan] = []
    for span in spans:
        if merged and span.left - merged[-1].right <= max(3.0, typical_height * 0.3):
            previous = merged[-1]
            merged[-1] = _TextSpan(
                text=f"{previous.text} {span.text}",
                left=previous.left,
                top=min(previous.top, span.top),
                right=max(previous.right, span.right),
                bottom=max(previous.bottom, span.bottom),
                slope=median([previous.slope, span.slope]),
            )
        else:
            merged.append(span)
    return merged


def _reconstruct_table(
    lines: list[list[_TextSpan]],
    slope: float,
) -> tuple[list[list[list[str]]], list[dict[str, Any]]]:
    if len(lines) < 2:
        return [], []

    typical_height = median(
        span.height for line in lines for span in line
    )
    row_limit = max(3 * typical_height, 70.0)
    regions: list[list[list[_TextSpan]]] = []
    for line in lines:
        if len(line) < 2:
            continue
        position = median(span.row_position(slope) for span in line)
        if not regions:
            regions.append([line])
            continue
        previous_position = median(
            span.row_position(slope) for span in regions[-1][-1]
        )
        if position - previous_position > row_limit:
            regions.append([line])
        else:
            regions[-1].append(line)

    tables: list[list[list[str]]] = []
    table_debug: list[dict[str, Any]] = []
    for region in regions:
        if len(region) < 2:
            continue
        header_index = max(range(len(region)), key=lambda index: len(region[index]))
        header = region[header_index]
        if len(header) < 2:
            continue

        selected_lines = region[header_index:]
        anchors = [span.left for span in header]
        boundaries = [
            (anchors[index] + anchors[index + 1]) / 2
            for index in range(len(anchors) - 1)
        ]
        rows: list[list[str | None]] = []
        for line in selected_lines:
            cells: list[str | None] = [None] * len(anchors)
            for span in line:
                column = 0
                while column < len(boundaries) and span.left >= boundaries[column]:
                    column += 1
                cells[column] = (
                    f"{cells[column]} {span.text}".strip()
                    if cells[column]
                    else span.text
                )
            rows.append(cells)

        if len(rows) < 2:
            continue
        table = [[cell if cell is not None else "" for cell in row] for row in rows]
        all_spans = [span for line in selected_lines for span in line]
        tables.append(table)
        table_debug.append(
            {
                "table_bounds": {
                    "left": round(min(span.left for span in all_spans), 1),
                    "top": round(min(span.top for span in all_spans), 1),
                    "right": round(max(span.right for span in all_spans), 1),
                    "bottom": round(max(span.bottom for span in all_spans), 1),
                },
                "column_boundaries": [round(value, 1) for value in boundaries],
                "row_count": len(table) - 1,
                "column_count": len(anchors),
                "reconstructed_table": table,
            }
        )
    return tables, table_debug


def _estimate_slope(spans: list[_TextSpan]) -> float:
    if not spans:
        return 0.0

    polygon_slopes = [span.slope for span in spans if abs(span.slope) <= 0.25]
    orientation_hint = median(polygon_slopes) if polygon_slopes else 0.0
    typical_height = median(span.height for span in spans)
    tolerance = max(4.0, typical_height * 0.45)

    def concentration(slope: float) -> int:
        positions = sorted(span.row_position(slope) for span in spans)
        groups: list[list[float]] = []
        for position in positions:
            if groups and abs(position - median(groups[-1])) <= tolerance:
                groups[-1].append(position)
            else:
                groups.append([position])
        return sum(len(group) ** 2 for group in groups if len(group) > 1)

    candidates = [step / 4000 for step in range(-600, 601, 10)]
    return max(
        candidates,
        key=lambda slope: (
            concentration(slope),
            -abs(slope - orientation_hint),
        ),
    )


def extract_ocr_page(image_bytes: bytes) -> OCRPageExtraction:
    """Recognize text and aligned table rows from one rendered PDF page."""
    try:
        detections, _ = _get_engine()(image_bytes)
    except OCRProcessingError:
        raise
    except Exception as exc:
        logger.exception("OCR engine failed to process a scanned PDF page")
        raise OCRProcessingError("OCR could not process this scanned page.") from exc

    spans: list[_TextSpan] = []
    reliable_spans: list[_TextSpan] = []
    low_confidence = False
    for detection in detections or []:
        if len(detection) < 3:
            continue
        confidence = float(detection[2])
        points, text = detection[0], str(detection[1]).strip()
        if not text:
            continue
        horizontal_edges = []
        if len(points) >= 4:
            for start, end in ((points[0], points[1]), (points[3], points[2])):
                delta_x = float(end[0]) - float(start[0])
                if abs(delta_x) > 0.5:
                    horizontal_edges.append(
                        (float(end[1]) - float(start[1])) / delta_x
                    )
        span_slope = median(horizontal_edges) if horizontal_edges else 0.0
        span = _TextSpan(
            text=text,
            left=min(float(point[0]) for point in points),
            top=min(float(point[1]) for point in points),
            right=max(float(point[0]) for point in points),
            bottom=max(float(point[1]) for point in points),
            slope=span_slope,
        )
        spans.append(span)
        if confidence < 0.5:
            low_confidence = True
        else:
            reliable_spans.append(span)

    slope = _estimate_slope(reliable_spans)
    lines = _group_spans_into_lines(spans, slope)
    reliable_lines = _group_spans_into_lines(reliable_spans, slope)
    text = "\n".join(
        "\t".join(span.text for span in line)
        for line in sorted(
            lines,
            key=lambda row: median(span.row_position(slope) for span in row),
        )
    )
    table_rows, table_debug = _reconstruct_table(reliable_lines, slope)
    return OCRPageExtraction(
        text=text,
        table_rows=table_rows,
        low_confidence=low_confidence,
        table_debug=table_debug,
    )
