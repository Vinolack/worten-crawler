import logging
import time
import math
import threading
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from src.fetcher import fetch_html_direct
from src.extractor import extract_product_details, extract_other_sellers, extract_more_offers_link, parse_price
from src import configloader

logger = logging.getLogger('worten_scraper')
c = configloader.config()
MAX_WORKERS = int(c.get_key("MAX_WORKERS") or 10)

def process_single_task(url: str, task_type: str):
    """
    处理单个 URL 的业务逻辑调度
    """
    try:
        # 1. 抓取商品主页
        html = fetch_html_direct(url)
        if not html:
            return [{"商品链接": url, "error": "Fetch Failed"}] if task_type == "more_seller" else {"商品链接": url, "error": "Fetch Failed"}

        if "error404__title" in html:
            return [{"初始链接": url, "店铺名称": "404"}] if task_type == "more_seller" else {"商品链接": url, "_status": "invalid"}

        # ==== 分发处理逻辑 ====
        if task_type == "price_check":
            details = extract_product_details(html, url)
            return {
                "商品链接": url,
                "价格": details.get("价格", "N/A"),
                "运费": details.get("运费", "N/A"),
                "销售和发货方": details.get("销售和发货方", "N/A")
            }

        elif task_type == "more_seller":
            more_offers_url = extract_more_offers_link(html)
            if not more_offers_url:
                fallback_sellers = extract_other_sellers(html, url)
                return fallback_sellers if fallback_sellers else [{"初始链接": url, "店铺名称": "无更多卖家"}]
                
            time.sleep(1) # 缓冲
            offers_html = fetch_html_direct(more_offers_url)
            if not offers_html:
                return [{"初始链接": url, "店铺名称": "获取卖家列表失败"}]
            
            sellers = extract_other_sellers(offers_html, url)
            return sellers if sellers else [{"初始链接": url, "店铺名称": "提取卖家信息为空"}]

        else: # "product" 全量模式
            details = extract_product_details(html, url)
            
            # 为了获取竞品价格，即使是全量模式，也需要走一遍跟卖逻辑
            more_offers_url = extract_more_offers_link(html)
            others = []
            if more_offers_url:
                time.sleep(1)
                offers_html = fetch_html_direct(more_offers_url)
                if offers_html:
                    others = extract_other_sellers(offers_html, url)
            else:
                others = extract_other_sellers(html, url)

            # 组装竞品信息
            prices = []
            p1 = parse_price(details.get("价格"))
            if p1: prices.append(p1)
            for o in others:
                p2 = parse_price(o.get('price'))
                if p2: prices.append(p2)
                
            if prices:
                details["当前售价（最低）"] = f"€{min(prices):.2f}"

            final_data = {'商品链接': url, **details}
            competitors = others[1:] if len(others) > 1 else others
            for i, s in enumerate(competitors[:3]):
                final_data[f'店铺{i+1}'] = s.get('店铺名称')
                final_data[f'售价{i+1}'] = s.get('price')
                final_data[f'运费{i+1}'] = s.get('店铺运费')
                
            return final_data

    except Exception as e:
        logger.error(f"Error processing {url}: {e}")
        return [{"初始链接": url, "error": str(e)}] if task_type == "more_seller" else {"商品链接": url, "error": str(e)}

def run_batch_job(task_type: str, urls: list, job_store: dict, job_id: str):
    """
    后台任务总控执行器
    """
    job_store[job_id]["status"] = "processing"
    job_store[job_id]["progress"] = f"Started processing {len(urls)} items..."
    
    final_results = []
    processed_count = 0
    total_errors = 0

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        future_to_url = {executor.submit(process_single_task, u, task_type): u for u in urls}
        
        for future in as_completed(future_to_url):
            try:
                res = future.result()
                if isinstance(res, list):
                    final_results.extend(res)
                elif isinstance(res, dict):
                    if "error" in res: total_errors += 1
                    final_results.append(res)
            except Exception as e:
                total_errors += 1
                logger.error(f"Future Exception: {e}")
            finally:
                processed_count += 1
                # 实时更新进度，前端可无缝轮询获取
                job_store[job_id]["processed"] = processed_count
                job_store[job_id]["progress"] = f"Processed {processed_count}/{len(urls)}"

    job_store[job_id]["status"] = "completed" if total_errors < len(urls) else "failed"
    job_store[job_id]["progress"] = "Completed" if total_errors < len(urls) else "All failed"
    job_store[job_id]["results"] = final_results 
    job_store[job_id]["results_count"] = len(final_results)
    job_store[job_id]["completed_at"] = datetime.now().isoformat()
    
    logger.info(f"Task {job_id} Finished. Total: {len(urls)}, Errors: {total_errors}")