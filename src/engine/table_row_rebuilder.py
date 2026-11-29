# -*- coding: utf-8 -*-
from typing import List, Dict, Any
import numpy as np


def _union_bbox(b1: Any, b2: Any) -> Any:
    if not b2 or len(b2) < 4:
        return b1
    if not b1 or len(b1) < 4:
        return list(b2[:4])
    return [min(b1[0], b2[0]), min(b1[1], b2[1]), max(b1[2], b2[2]), max(b1[3], b2[3])]


class TableRowRebuilder:
    """
    Table Row Rebuilder for Invoice Extraction.
    Uses bounded row-anchor clustering (preventing chaining drift across adjacent rows)
    and implements multiline merging while preserving union bounding boxes.
    """

    def __init__(self, proximity_threshold_ratio: float = 0.75):
        self.ratio = proximity_threshold_ratio

    def rebuild_rows(self, tokens: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
        """Groups tokens into horizontal rows using row-anchor centroid + max-spread bounds."""
        if not tokens:
            return []

        for t in tokens:
            bbox = t["bbox"]
            t["y_center"] = (bbox[1] + bbox[3]) / 2.0
            t["height"] = max(1.0, float(bbox[3] - bbox[1]))

        heights = [t["height"] for t in tokens]
        median_h = float(np.median(heights)) if heights else 10.0
        threshold = max(4.0, self.ratio * median_h)
        max_row_spread = max(6.0, 1.35 * threshold)

        sorted_tokens = sorted(tokens, key=lambda x: x["y_center"])

        rows: List[List[Dict[str, Any]]] = []
        current_row = [sorted_tokens[0]]
        row_anchor_y = sorted_tokens[0]["y_center"]
        row_min_y = sorted_tokens[0]["y_center"]

        for i in range(1, len(sorted_tokens)):
            curr = sorted_tokens[i]
            cy = curr["y_center"]
            # Bounded row-anchor check prevents chaining across closely spaced rows
            if abs(cy - row_anchor_y) <= threshold and (cy - row_min_y) <= max_row_spread:
                current_row.append(curr)
                row_anchor_y = sum(t["y_center"] for t in current_row) / len(current_row)
            else:
                rows.append(current_row)
                current_row = [curr]
                row_anchor_y = cy
                row_min_y = cy
        rows.append(current_row)

        for row in rows:
            row.sort(key=lambda x: x["bbox"][0])

        return rows

    def merge_multiline_items(self, raw_rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Merge adjacent rows that follow the (Description-only) -> (Numeric-data) pattern."""
        if not raw_rows:
            return []

        merged_rows = []
        i = 0
        while i < len(raw_rows):
            curr = raw_rows[i]
            has_numeric = any(str(curr.get(k, "")).strip() for k in ["quantity", "unit_price", "total"])

            if not has_numeric and i + 1 < len(raw_rows):
                nxt = raw_rows[i + 1]
                has_next_numeric = any(str(nxt.get(k, "")).strip() for k in ["quantity", "unit_price", "total"])

                if has_next_numeric:
                    nxt["name"] = f"{curr.get('name', '').strip()} {nxt.get('name', '').strip()}".strip()
                    if curr.get("bbox") or nxt.get("bbox"):
                        nxt["bbox"] = _union_bbox(curr.get("bbox"), nxt.get("bbox"))
                    i += 1
                    continue

            merged_rows.append(curr)
            i += 1

        return merged_rows
