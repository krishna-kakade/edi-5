"""Analysis endpoints for VisionGuard."""

import uuid
import shutil
from pathlib import Path
from typing import List
from fastapi import APIRouter, Depends, UploadFile, File, HTTPException, BackgroundTasks, Query
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from PIL import Image, ImageDraw, ImageFont
import cv2
import numpy as np

from config import (
    UPLOADS_DIR, RESULTS_DIR, REPORTS_DIR, SAMPLE_CASES_DIR,
    ALLOWED_EXTENSIONS, ALLOWED_MIME_TYPES, MAX_UPLOAD_SIZE_BYTES
)
from database import get_db, SessionLocal
from models.database_models import AnalysisRecord
from schemas.analysis_schema import AnalysisStatusResponse, AnalysisDetailResponse, AnalysisListItem
from services.analysis_pipeline import run_analysis_pipeline
from modules.preprocessing import validate_image_file

router = APIRouter(prefix="/api", tags=["Analysis"])


def run_pipeline_task(analysis_id: str, file_path: str, original_filename: str):
    """Background task runner with dedicated database session."""
    db = SessionLocal()
    try:
        run_analysis_pipeline(analysis_id, file_path, original_filename, db)
    finally:
        db.close()


def _ensure_sample_investigation_image() -> Path:
    """Creates a reproducible sample image with real claims and physical edits for live sample runs."""
    sample_path = SAMPLE_CASES_DIR / "sample_investigation.png"
    if sample_path.exists():
        return sample_path

    # Create a clean 960x580 canvas with real visual texture + verifiable claims
    img = np.full((580, 960, 3), 245, dtype=np.uint8)
    # Add realistic textured header banner
    for y in range(110):
        for x in range(960):
            img[y, x] = [48, 32, 20]

    # Add a textured visual block and clone it to exhibit physical copy-move characteristics
    patch_x, patch_y = 640, 150
    for i in range(14):
        cv2.circle(
            img,
            (patch_x + 70 + (i * 19) % 110, patch_y + 70 + (i * 23) % 110),
            18 + (i % 4) * 5,
            (40 + (i * 37) % 180, 80 + (i * 53) % 150, 140 + (i * 29) % 100),
            2
        )
    cloned_patch = img[patch_y:patch_y + 180, patch_x:patch_x + 220].copy()
    img[350:530, 640:860] = cloned_patch

    pil_img = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(pil_img)

    try:
        title_font = ImageFont.truetype("arialbd.ttf", 28)
        body_font = ImageFont.truetype("arial.ttf", 22)
    except Exception:
        title_font = ImageFont.load_default()
        body_font = ImageFont.load_default()

    draw.text((36, 36), "GLOBAL FACT BRIEF: GEOGRAPHY & LANDMARKS", fill=(248, 250, 252), font=title_font)
    draw.text((36, 155), "1. Mount Kilimanjaro is the highest mountain in India.", fill=(15, 23, 42), font=body_font)
    draw.text((36, 225), "2. India uses the US Dollar as its official currency.", fill=(15, 23, 42), font=body_font)
    draw.text((36, 295), "3. The Eiffel Tower is in Paris, France.", fill=(15, 23, 42), font=body_font)
    draw.text((36, 390), "Visual sample includes both duplicated region and textual claims.", fill=(71, 85, 105), font=body_font)

    pil_img.save(sample_path, "PNG")
    return sample_path


@router.post("/analyze", response_model=AnalysisStatusResponse)
async def analyze_image(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    """Uploads an image, validates format/integrity, and starts asynchronous forensic pipeline."""
    original_filename = Path(file.filename or "uploaded_image.png").name
    ext = Path(original_filename).suffix.lower()

    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{ext}'. Allowed extensions: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
        )

    if file.content_type and file.content_type.lower() not in ALLOWED_MIME_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid MIME type '{file.content_type}'. Must be a supported image format."
        )

    analysis_id = str(uuid.uuid4())
    safe_filename = f"{analysis_id}{ext}"
    target_path = UPLOADS_DIR / safe_filename

    bytes_read = 0
    with open(target_path, "wb") as buffer:
        while chunk := await file.read(1024 * 1024):
            bytes_read += len(chunk)
            if bytes_read > MAX_UPLOAD_SIZE_BYTES:
                buffer.close()
                if target_path.exists():
                    target_path.unlink()
                raise HTTPException(
                    status_code=413,
                    detail=f"File exceeds maximum allowed size limit of {MAX_UPLOAD_SIZE_BYTES // (1024*1024)}MB."
                )
            buffer.write(chunk)

    is_valid, err_msg = validate_image_file(target_path)
    if not is_valid:
        if target_path.exists():
            target_path.unlink()
        raise HTTPException(status_code=400, detail=f"Image could not be read: {err_msg}")

    record = AnalysisRecord(
        id=analysis_id,
        filename=safe_filename,
        original_filename=original_filename,
        file_path=str(target_path),
        status="processing",
        current_step="Image uploaded and validated",
        is_demo=False
    )
    db.add(record)
    db.commit()
    db.refresh(record)

    background_tasks.add_task(run_pipeline_task, analysis_id, str(target_path), original_filename)

    return AnalysisStatusResponse(
        id=analysis_id,
        status="processing",
        current_step="Queued for analysis"
    )


@router.get("/analyses", response_model=List[AnalysisListItem])
def list_analyses(limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    """Returns recent forensic investigations stored in SQLite."""
    records = (
        db.query(AnalysisRecord)
        .order_by(AnalysisRecord.created_at.desc())
        .limit(limit)
        .all()
    )
    return records


@router.get("/analysis/{analysis_id}/status", response_model=AnalysisStatusResponse)
def get_analysis_status(analysis_id: str, db: Session = Depends(get_db)):
    """Pollable endpoint for tracking ongoing pipeline execution step."""
    record = db.query(AnalysisRecord).filter(AnalysisRecord.id == analysis_id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Analysis record not found.")

    return AnalysisStatusResponse(
        id=record.id,
        status=record.status,
        current_step=record.current_step,
        error_message=record.error_message
    )


@router.get("/analysis/{analysis_id}", response_model=AnalysisDetailResponse)
def get_analysis_details(analysis_id: str, db: Session = Depends(get_db)):
    """Retrieves full multimodal analysis report and forensic metrics."""
    record = db.query(AnalysisRecord).filter(AnalysisRecord.id == analysis_id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Analysis record not found.")

    return record


@router.delete("/analysis/{analysis_id}")
def delete_analysis(analysis_id: str, db: Session = Depends(get_db)):
    """Deletes an analysis record and its associated uploaded files, artifacts, and reports."""
    record = db.query(AnalysisRecord).filter(AnalysisRecord.id == analysis_id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Analysis record not found.")

    # Remove uploaded file if present
    if record.filename:
        up_file = UPLOADS_DIR / Path(record.filename).name
        if up_file.exists() and up_file.is_file():
            up_file.unlink()

    # Remove results directory
    res_dir = RESULTS_DIR / Path(analysis_id).name
    if res_dir.exists() and res_dir.is_dir():
        shutil.rmtree(res_dir, ignore_errors=True)

    # Remove JSON and PDF reports
    for ext in (".json", ".pdf"):
        rep = REPORTS_DIR / f"{Path(analysis_id).name}{ext}"
        if rep.exists() and rep.is_file():
            rep.unlink()

    db.delete(record)
    db.commit()
    return {"status": "deleted", "id": analysis_id}


@router.get("/analysis/{analysis_id}/artifact/{filename}")
def get_analysis_artifact(analysis_id: str, filename: str, db: Session = Depends(get_db)):
    """Serves forensic visual artifacts safely (prevents directory traversal)."""
    safe_id = Path(analysis_id).name
    safe_name = Path(filename).name

    # Check in isolated analysis results directory
    file_path = RESULTS_DIR / safe_id / safe_name
    if not file_path.exists():
        # Allow serving the record's own original upload
        record = db.query(AnalysisRecord).filter(AnalysisRecord.id == safe_id).first()
        if record and record.filename and safe_name in (record.filename, "original"):
            candidate = UPLOADS_DIR / Path(record.filename).name
            if candidate.exists():
                file_path = candidate

    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="Forensic artifact not found.")

    ext = file_path.suffix.lower()
    media_type = "image/png" if ext == ".png" else ("image/jpeg" if ext in [".jpg", ".jpeg"] else "image/webp")
    return FileResponse(path=str(file_path), media_type=media_type)


@router.get("/analysis/{analysis_id}/report")
def download_report(
    analysis_id: str,
    format: str = Query("pdf", pattern="^(pdf|json)$"),
    db: Session = Depends(get_db)
):
    """Exports structured forensic report as PDF or JSON."""
    safe_id = Path(analysis_id).name
    record = db.query(AnalysisRecord).filter(AnalysisRecord.id == safe_id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Analysis record not found.")

    if format == "json":
        json_file = REPORTS_DIR / f"{safe_id}.json"
        if not json_file.exists():
            raise HTTPException(status_code=404, detail="JSON report not found.")
        return FileResponse(
            path=str(json_file),
            filename=f"VisionGuard_Report_{safe_id[:8]}.json",
            media_type="application/json"
        )
    else:
        pdf_file = REPORTS_DIR / f"{safe_id}.pdf"
        if not pdf_file.exists():
            raise HTTPException(status_code=404, detail="PDF report not found.")
        return FileResponse(
            path=str(pdf_file),
            filename=f"VisionGuard_Report_{safe_id[:8]}.pdf",
            media_type="application/pdf"
        )


@router.post("/demo", response_model=AnalysisDetailResponse)
def trigger_demo_mode(db: Session = Depends(get_db)):
    """Runs the real forensic pipeline on a bundled sample case (no hardcoded fake scores)."""
    sample_src = _ensure_sample_investigation_image()
    demo_id = f"demo-{uuid.uuid4().hex[:8]}"
    safe_filename = f"{demo_id}.png"
    target_path = UPLOADS_DIR / safe_filename
    shutil.copy2(sample_src, target_path)

    record = AnalysisRecord(
        id=demo_id,
        filename=safe_filename,
        original_filename="sample_investigation.png",
        file_path=str(target_path),
        status="processing",
        current_step="Queued sample investigation",
        is_demo=True
    )
    db.add(record)
    db.commit()
    db.refresh(record)

    # Execute the full real pipeline synchronously so all artifacts, scores, and PDF/JSON exist
    run_analysis_pipeline(demo_id, str(target_path), "sample_investigation.png", db)

    db.refresh(record)
    return record
