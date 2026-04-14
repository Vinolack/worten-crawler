from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any, Literal

class TaskSubmitRequest(BaseModel):
    type: Literal["product", "price_check", "more_seller"] = Field(
        ..., 
        description="任务类型：'product'(全量详情), 'price_check'(仅查价), 'more_seller'(跟卖商家)"
    )
    urls: List[str] = Field(
        ..., 
        description="需要抓取的 Worten 商品链接列表"
    )

class TaskSubmitResponse(BaseModel):
    task_id: str
    message: str
    status_url: str

class TaskStatusResponse(BaseModel):
    task_id: str
    status: str
    progress: str
    processed: int = 0
    total: int = 0
    created_at: str
    completed_at: Optional[str] = None
    results_count: int = 0
    results: Optional[List[Dict[str, Any]]] = None