"""Optical Character Recognition (OCR) module for VisionGuard.

Safely attempts Tesseract / EasyOCR with graceful fallback to 'unavailable' status
if OCR engines are not locally installed on the host system.
"""

from pathlib import Path
from typing import Dict, Any, List
import shutil
import cv2
import numpy as np
from PIL import Image

try:
    import pytesseract
except ImportError:
    pytesseract = None

try:
    import easyocr
except ImportError:
    easyocr = None

_EASYOCR_READER = None


def _get_easyocr_reader():
    """Lazily initializes and caches the EasyOCR reader across requests."""
    global _EASYOCR_READER
    if _EASYOCR_READER is None and easyocr is not None:
        _EASYOCR_READER = easyocr.Reader(['en'], gpu=False, verbose=False)
    return _EASYOCR_READER


def _reconstruct_reading_order(boxes: List[Dict[str, Any]]) -> str:
    """Reconstructs column- and paragraph-aware reading order from OCR bounding boxes.

    Prevents horizontal interleaving across multi-column infographics and posters.
    """
    if not boxes:
        return ""

    # 1. Group words/fragments into horizontal line segments within the same column
    sorted_boxes = sorted(boxes, key=lambda b: (b["y"] + b["height"] * 0.5, b["x"]))
    lines: List[Dict[str, Any]] = []

    for b in sorted_boxes:
        bx, by, bw, bh = b["x"], b["y"], max(1, b["width"]), max(1, b["height"])
        b_cy = by + bh * 0.5

        best_line = None
        for line in lines:
            l_cy = line["cy"]
            l_h = line["h"]
            # Must align vertically on the same line
            if abs(b_cy - l_cy) <= max(bh, l_h) * 0.55:
                # Must be horizontally adjacent (avoid bridging separate infographic columns)
                gap_right = bx - (line["x"] + line["w"])
                gap_left = line["x"] - (bx + bw)
                h_gap = max(gap_right, gap_left)
                max_inline_gap = max(bh, l_h) * 2.0
                if h_gap <= max_inline_gap and max(bh, l_h) <= min(bh, l_h) * 2.2:
                    best_line = line
                    break

        if best_line is not None:
            best_line["items"].append(b)
            min_x = min(best_line["x"], bx)
            max_x = max(best_line["x"] + best_line["w"], bx + bw)
            min_y = min(best_line["y"], by)
            max_y = max(best_line["y"] + best_line["h"], by + bh)
            best_line["x"] = min_x
            best_line["y"] = min_y
            best_line["w"] = max_x - min_x
            best_line["h"] = max_y - min_y
            best_line["cy"] = (min_y + max_y) * 0.5
        else:
            lines.append({
                "items": [b],
                "x": bx, "y": by, "w": bw, "h": bh, "cy": b_cy
            })

    # Format text for each line left-to-right
    for line in lines:
        line["items"].sort(key=lambda it: it["x"])
        line["text"] = " ".join(it["text"] for it in line["items"]).strip()

    # 2. Cluster consecutive vertically stacked lines into cohesive column/paragraph blocks
    lines.sort(key=lambda l: (l["y"], l["x"]))
    blocks: List[Dict[str, Any]] = []

    for line in lines:
        lx, ly, lw, lh = line["x"], line["y"], line["w"], line["h"]
        best_block = None
        best_score = float("inf")

        for blk in blocks:
            v_gap = ly - (blk["y"] + blk["h"])
            # Must be vertically below and reasonably close to the previous line of the block
            if -lh * 0.3 <= v_gap <= max(lh, blk["last_h"]) * 1.45:
                # Check horizontal alignment (left-aligned, centered, or overlapping column)
                overlap = min(lx + lw, blk["x"] + blk["w"]) - max(lx, blk["x"])
                left_aligned = abs(lx - blk["x"]) <= max(45, lh * 2.0)
                similar_size = max(lh, blk["last_h"]) <= min(lh, blk["last_h"]) * 1.75
                if (overlap > 0 or left_aligned) and similar_size:
                    dist = v_gap + abs(lx - blk["x"]) * 0.25
                    if dist < best_score:
                        best_score = dist
                        best_block = blk

        if best_block is not None:
            best_block["lines"].append(line["text"])
            min_x = min(best_block["x"], lx)
            max_x = max(best_block["x"] + best_block["w"], lx + lw)
            max_y = max(best_block["y"] + best_block["h"], ly + lh)
            best_block["x"] = min_x
            best_block["w"] = max_x - min_x
            best_block["h"] = max_y - best_block["y"]
            best_block["last_h"] = lh
        else:
            blocks.append({
                "lines": [line["text"]],
                "x": lx, "y": ly, "w": lw, "h": lh, "last_h": lh
            })

    # Order blocks top-to-bottom in major rows, left-to-right within rows
    blocks.sort(key=lambda blk: (blk["y"] // 80, blk["x"]))

    paragraphs = []
    for blk in blocks:
        para = " ".join(blk["lines"]).strip()
        # Clean stray trailing OCR underscores/colons at end of headings
        para = para.rstrip("_")
        if para:
            paragraphs.append(para)

    return "\n".join(paragraphs)


def extract_text(image_path: Path, output_dir: Path) -> Dict[str, Any]:
    """Attempts to extract text, confidence scores, and bounding boxes from the image."""
    output_dir.mkdir(parents=True, exist_ok=True)
    annotated_output_path = output_dir / "ocr_annotated.png"

    # Attempt 1: Tesseract OCR (only if tesseract binary is installed on host)
    if pytesseract is not None and shutil.which("tesseract") is not None:
        try:
            with Image.open(image_path) as pil_img:
                data = pytesseract.image_to_data(pil_img, output_type=pytesseract.Output.DICT)
                
                extracted_words = []
                confidences = []
                boxes = []
                
                n_boxes = len(data["text"])
                cv_img = cv2.imread(str(image_path))
                
                for i in range(n_boxes):
                    text = data["text"][i].strip()
                    conf = float(data["conf"][i])
                    if conf > 20 and text:
                        extracted_words.append(text)
                        confidences.append(conf)
                        x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
                        boxes.append({"text": text, "x": x, "y": y, "width": w, "height": h, "confidence": conf})
                        
                        if cv_img is not None:
                            cv2.rectangle(cv_img, (x, y), (x + w, y + h), (0, 220, 0), 2)
                            cv2.putText(
                                cv_img, text, (x, max(15, y - 5)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 220, 0), 1, cv2.LINE_AA
                            )

                full_text = " ".join(extracted_words).strip()
                avg_conf = float(np.mean(confidences)) if confidences else 0.0

                if cv_img is not None:
                    cv2.imwrite(str(annotated_output_path), cv_img)

                return {
                    "status": "success",
                    "engine": "pytesseract",
                    "text": full_text,
                    "confidence": round(avg_conf, 1),
                    "bounding_boxes": boxes,
                    "boxes_count": len(boxes),
                    "visualization_path": str(annotated_output_path) if boxes else None,
                    "artifact_name": "ocr_annotated.png" if boxes else None,
                    "explanation": f"Extracted {len(extracted_words)} words with average confidence {avg_conf:.1f}% using Tesseract."
                }
        except Exception:
            # Tesseract binary not installed on machine or failed
            pass

    # Attempt 2: EasyOCR
    if easyocr is not None:
        try:
            reader = _get_easyocr_reader()
            cv_img = cv2.imread(str(image_path))
            ocr_input = cv_img
            scale = 1.0
            if cv_img is not None and min(cv_img.shape[:2]) < 550:
                scale = 2.0
                ocr_input = cv2.resize(cv_img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)

            results = reader.readtext(ocr_input if ocr_input is not None else str(image_path))
            
            extracted_words = []
            confidences = []
            boxes = []

            for bbox, text, conf in results:
                if text.strip():
                    extracted_words.append(text.strip())
                    confidences.append(conf * 100)
                    
                    pts = (np.array(bbox, np.float32) / scale).astype(np.int32).reshape((-1, 1, 2))
                    if cv_img is not None:
                        cv2.polylines(cv_img, [pts], isClosed=True, color=(0, 220, 0), thickness=2)
                    
                    x_min = int(min(p[0] for p in bbox) / scale)
                    y_min = int(min(p[1] for p in bbox) / scale)
                    x_max = int(max(p[0] for p in bbox) / scale)
                    y_max = int(max(p[1] for p in bbox) / scale)
                    
                    boxes.append({
                        "text": text.strip(),
                        "x": x_min,
                        "y": y_min,
                        "width": x_max - x_min,
                        "height": y_max - y_min,
                        "confidence": round(conf * 100, 1)
                    })

            full_text = _reconstruct_reading_order(boxes) or " ".join(extracted_words).strip()
            avg_conf = float(np.mean(confidences)) if confidences else 0.0

            if cv_img is not None:
                cv2.imwrite(str(annotated_output_path), cv_img)

            return {
                "status": "success",
                "engine": "easyocr",
                "text": full_text,
                "confidence": round(avg_conf, 1),
                "bounding_boxes": boxes,
                "boxes_count": len(boxes),
                "visualization_path": str(annotated_output_path) if boxes else None,
                "artifact_name": "ocr_annotated.png" if boxes else None,
                "explanation": f"Extracted {len(extracted_words)} text blocks with confidence {avg_conf:.1f}% using EasyOCR."
            }
        except Exception:
            pass

    # Graceful degradation per Rule 14 & Rule 44
    return {
        "status": "unavailable",
        "engine": "none",
        "text": "",
        "confidence": 0.0,
        "bounding_boxes": [],
        "boxes_count": 0,
        "visualization_path": None,
        "artifact_name": None,
        "explanation": "OCR engine (Tesseract or EasyOCR) is not installed or configured on the host system."
    }
