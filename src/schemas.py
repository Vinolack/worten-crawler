from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any, Literal

class TaskSubmitRequest(BaseModel):
    type: Literal["product", "price_check", "more_seller", "shop_products"] = Field(
        ...,
        description="任务类型：'product'(全量详情), 'price_check'(仅查价), 'more_seller'(跟卖商家), 'shop_products'(抓取店铺商品链接并爬取详情)"
    )
    urls: List[str] = Field(
        ...,
        description="需要抓取的 Worten 商品链接 或 店铺链接"
    )
    max_pages: Optional[int] = Field(
        default=1,
        description="（仅适用 shop_products）要抓取的最大页数，默认1"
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