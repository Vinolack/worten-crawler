import logging
import time
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from src.fetcher import fetch_html_direct
from src.extractor import extract_product_details, extract_other_sellers, extract_more_offers_link, parse_price, extract_shop_product_urls
from . import configloader
from urllib.parse import urlparse, parse_qs, urlencode

logger = logging.getLogger('worten_scraper')
c = configloader.config()
MAX_WORKERS = int(c.get_key("MAX_WORKERS") or 10)

def transform_to_search_url(original_url: str) -> str:
    """
    自动识别并将店铺主页链接转换为可爬取的搜索结果页链接
    """
    if "marketplace-seller" in original_url:
        parsed = urlparse(original_url)
        params = parse_qs(parsed.query)
        seller_id = params.get('seller_id', [None])[0]
        
        if seller_id:
            new_url = f"https://www.worten.pt/search?query=*&facetFilters=seller_id:{seller_id}"
            logger.info(f"URL 转换: {original_url} -> {new_url}")
            return new_url
            
    return original_url

# ==========================================
# 页面有效性与 Cloudflare 拦截检测
# ==========================================
def validate_html_content(html: str) -> str:
    """
    检查 HTML 是否正常。
    如果是正常页面，返回 None。
    如果有异常，返回对应的错误原因 (str)。
    """
    if not html or html.strip() == "":
        return "请求失败：HTML 源码为空"
        
    # 常见的 Cloudflare 拦截特征 (五秒盾、Turnstile 验证码、Attention Required)
    cf_markers = [
        "<title>Just a moment...</title>",
        "cf-browser-verification",
        "cf-turnstile",
        "Attention Required! | Cloudflare",
        "id=\"cf-wrapper\""
    ]
    if any(marker in html for marker in cf_markers):
        return "请求拦截：触发 Cloudflare 人机验证"
        
    # 检查是否为 Worten 的 404 页面
    if "error404__title" in html or "<title>Worten.pt - 404</title>" in html:
        return "请求失败：页面 404 不存在"
        
    return None # 正常页面


# ==========================================
# 单商品/查价任务：加入校验与标准错误格式
# ==========================================
def process_single_task(url: str, task_type: str):
    try:
        html = fetch_html_direct(url)
        
        # 统一校验页面合法性
        error_msg = validate_html_content(html)
        if error_msg:
            # 无论什么任务类型，失败时统一返回带有原链接的错误信息
            return {"原链接": url, "error": error_msg}

        # ==== 分发处理逻辑 ====
        if task_type == "price_check":
            details = extract_product_details(html, url)
            return {
                "原链接": url, # 统一输出原链接方便对账
                "价格": details.get("价格", "N/A"),
                "运费": details.get("运费", "N/A"),
                "销售和发货方": details.get("销售和发货方", "N/A")
            }

        elif task_type == "more_seller":
            more_offers_url = extract_more_offers_link(html)
            if not more_offers_url:
                fallback_sellers = extract_other_sellers(html, url)
                return fallback_sellers if fallback_sellers else [{"原链接": url, "error": "无跟卖商家或提取失败"}]
                
            time.sleep(1) 
            offers_html = fetch_html_direct(more_offers_url)
            
            # 对跟卖列表页也要进行校验
            offers_error = validate_html_content(offers_html)
            if offers_error:
                return [{"原链接": more_offers_url, "error": f"卖家列表页{offers_error}"}]
            
            sellers = extract_other_sellers(offers_html, url)
            return sellers if sellers else [{"原链接": url, "error": "提取跟卖商家列表为空"}]

        else: # "product" 全量模式
            details = extract_product_details(html, url)
            more_offers_url = extract_more_offers_link(html)
            others = []
            
            if more_offers_url:
                time.sleep(1)
                offers_html = fetch_html_direct(more_offers_url)
                if not validate_html_content(offers_html): # 仅当卖家列表页正常时提取
                    others = extract_other_sellers(offers_html, url)
            else:
                others = extract_other_sellers(html, url)

            prices = []
            p1 = parse_price(details.get("价格"))
            if p1: prices.append(p1)
            for o in others:
                p2 = parse_price(o.get('price'))
                if p2: prices.append(p2)
                
            if prices:
                details["当前售价（最低）"] = f"€{min(prices):.2f}"

            final_data = {'原链接': url, **details} 
            competitors = others[1:] if len(others) > 1 else others
            for i, s in enumerate(competitors[:3]):
                final_data[f'店铺{i+1}'] = s.get('店铺名称')
                final_data[f'售价{i+1}'] = s.get('price')
                final_data[f'运费{i+1}'] = s.get('店铺运费')
                
            return final_data

    except Exception as e:
        logger.error(f"Error processing {url}: {e}")
        return {"原链接": url, "error": f"解析异常：{str(e)}"}


# ==========================================
# 店铺翻页逻辑：收集失败的分页链接
# ==========================================
def process_single_shop_pages(shop_url: str, max_pages: int):
    """返回 (提取到的商品URL集合, 失败记录的列表)"""
    shop_product_urls = set()
    failed_records = []
    
    for page in range(1, max_pages + 1):
        connector = "&" if "?" in shop_url else "?"
        page_url = f"{shop_url}{connector}page={page}"
        
        logger.info(f"正在获取店铺分页: {page_url}")
        html = fetch_html_direct(page_url)
        
        # 页面有效性校验
        error_msg = validate_html_content(html)
        if error_msg:
            logger.warning(f"店铺分页异常 ({error_msg}): {page_url}")
            # 将该页加入失败记录，并且立即跳出该店铺后续翻页（因为如果是CF封锁，后续肯定也过不去）
            failed_records.append({"原链接": page_url, "error": f"店铺翻页终止：{error_msg}"})
            break  
        
        extracted_urls = extract_shop_product_urls(html)
        if not extracted_urls:
            logger.info(f"店铺已无更多商品，停止翻页: {page_url}")
            break  
            
        shop_product_urls.update(extracted_urls)
        time.sleep(0.5) 

    return shop_product_urls, failed_records


# ==========================================
# 调度总控
# ==========================================
def run_batch_job(task_type: str, urls: list, job_store: dict, job_id: str, max_pages: int = 1):
    job_store[job_id]["status"] = "processing"
    
    final_errors_from_shop = [] # 保存店铺预处理期间产生的错误
    
    # ====== 第一阶段：店铺翻页预处理 ======
    if task_type == "shop_products":
        processed_urls = [transform_to_search_url(u) for u in urls]
        job_store[job_id]["progress"] = f"正在并发处理 {len(urls)} 个店铺 (每个最高 {max_pages} 页)..."
        all_product_urls = set()
        
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pre_executor:
            future_to_shop = {pre_executor.submit(process_single_shop_pages, shop_url, max_pages): shop_url for shop_url in processed_urls}
            
            for future in as_completed(future_to_shop):
                try:
                    # 解包两个返回值
                    shop_urls, failed_records = future.result()
                    all_product_urls.update(shop_urls)
                    if failed_records:
                        final_errors_from_shop.extend(failed_records)
                except Exception as e:
                    shop_url = future_to_shop[future]
                    logger.error(f"处理店铺 {shop_url} 发生异常: {e}")
                    final_errors_from_shop.append({"原链接": shop_url, "error": f"线程异常：{str(e)}"})
                    
        urls = list(all_product_urls)
        task_type = "product" 
        job_store[job_id]["total"] = len(urls)
        
        if not urls:
            job_store[job_id]["status"] = "completed"
            job_store[job_id]["progress"] = "未提取到商品，提前结束"
            job_store[job_id]["results"] = final_errors_from_shop # 把错误记录吐出
            job_store[job_id]["completed_at"] = datetime.now().isoformat()
            return
            
        job_store[job_id]["progress"] = f"成功提取 {len(urls)} 个商品，开始并发详情爬取..."
    
    # ====== 第二阶段：商品详情爬取 ======
    final_results = final_errors_from_shop # 将前面店铺失败的记录预先放进结果
    processed_count = 0
    total_errors = len(final_errors_from_shop)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        future_to_url = {executor.submit(process_single_task, u, task_type): u for u in urls}
        
        for future in as_completed(future_to_url):
            try:
                res = future.result()
                if isinstance(res, list):
                    for item in res:
                        if "error" in item: total_errors += 1
                    final_results.extend(res)
                elif isinstance(res, dict):
                    if "error" in res: total_errors += 1
                    final_results.append(res)
            except Exception as e:
                total_errors += 1
                logger.error(f"Future Exception: {e}")
            finally:
                processed_count += 1
                job_store[job_id]["processed"] = processed_count
                job_store[job_id]["progress"] = f"Processed {processed_count}/{len(urls)}"

    job_store[job_id]["status"] = "completed" if total_errors < len(urls) else "failed"
    job_store[job_id]["progress"] = "Completed" if total_errors < len(urls) else "All failed"
    job_store[job_id]["results"] = final_results 
    job_store[job_id]["results_count"] = len(final_results)
    job_store[job_id]["completed_at"] = datetime.now().isoformat()