from fastapi import FastAPI, BackgroundTasks, HTTPException
from typing import Dict
import uuid
from datetime import datetime
import uvicorn
from src import schemas
from src import scraper

app = FastAPI(title="Worten Scraper API")

# 内存数据库，用于存储任务状态（后续可换成 Redis/MySQL）
JOBS_DB: Dict[str, dict] = {}

@app.post("/tasks", response_model=schemas.TaskSubmitResponse, status_code=202)
async def submit_task(request: schemas.TaskSubmitRequest, background_tasks: BackgroundTasks):
    if not request.urls:
        raise HTTPException(status_code=400, detail="URL list cannot be empty")

    job_id = str(uuid.uuid4())
    
    JOBS_DB[job_id] = {
        "task_id": job_id,
        "status": "pending",
        "progress": "Initializing...",
        "processed": 0,
        "total": len(request.urls),
        "created_at": datetime.now().isoformat(),
        "results_count": 0,
        "results": []
    }

    # 提交到后台执行
    background_tasks.add_task(
        scraper.run_batch_job, 
        request.type, 
        request.urls, 
        JOBS_DB, 
        job_id,
        request.max_pages
    )

    return {
        "task_id": job_id,
        "message": "Task submitted successfully",
        "status_url": f"/tasks/{job_id}"
    }

@app.get("/tasks/{task_id}", response_model=schemas.TaskStatusResponse)
async def get_task_status(task_id: str):
    if task_id not in JOBS_DB:
        raise HTTPException(status_code=404, detail="Task not found")
    
    task_data = JOBS_DB[task_id]
    response_data = task_data.copy()
    
    # 如果还没完成，则不返回庞大的 results 数组以节省网络带宽
    if task_data["status"] not in ["completed", "failed"]:
        response_data["results"] = None
        
    return response_data

@app.get("/health")
def health_check():
    return {"status": "ok"}

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)