from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel
from app.core.security import get_current_user
from app.services import pipeline_service

router = APIRouter(prefix="/pipeline", tags=["pipeline"])


class DownloadRequest(BaseModel):
    limit: int = 20
    scope: str = ""
    query: str = "Act"


@router.get("/status")
async def get_status(user=Depends(get_current_user)):
    return pipeline_service.get_pipeline_status()


@router.post("/download")
async def trigger_download(body: DownloadRequest, user=Depends(get_current_user)):
    started = pipeline_service.start_download(limit=body.limit, scope=body.scope, query=body.query)
    if not started:
        raise HTTPException(status_code=409, detail="Another pipeline stage is already running.")
    return {"message": "Download started", "status": pipeline_service.get_pipeline_status()}


@router.post("/preprocess")
async def trigger_preprocess(user=Depends(get_current_user)):
    started = pipeline_service.start_preprocess()
    if not started:
        raise HTTPException(status_code=409, detail="Another pipeline stage is already running.")
    return {"message": "Preprocessing started", "status": pipeline_service.get_pipeline_status()}


@router.post("/index")
async def trigger_index(user=Depends(get_current_user)):
    started = pipeline_service.start_index()
    if not started:
        raise HTTPException(status_code=409, detail="Another pipeline stage is already running.")
    return {"message": "Indexing started", "status": pipeline_service.get_pipeline_status()}


@router.post("/upload")
async def upload_pdf(file: UploadFile = File(...), user=Depends(get_current_user)):
    try:
        content = await file.read()
        saved_name = pipeline_service.save_uploaded_pdf(file.filename or "uploaded.pdf", content)
        started = pipeline_service.start_ingest_single_pdf(saved_name)
        if not started:
            raise HTTPException(status_code=409, detail="Another pipeline stage is already running.")
        return {
            "message": f"Uploaded {saved_name} and started incremental extraction, chunking & indexing.",
            "filename": saved_name,
            "status": pipeline_service.get_pipeline_status(),
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
