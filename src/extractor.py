import re
import logging
from bs4 import BeautifulSoup
from urllib.parse import urljoin
import json

logger = logging.getLogger('worten_scraper')
BASE_URL = "https://www.worten.pt"

def parse_price(price_str: str):
    if not price_str: return None
    try:
        price_str = price_str.replace('€', '').replace('.', '').replace(',', '.').strip()
        price_str = ''.join(price_str.split())
        return float(price_str)
    except: return None

def extract_product_details(html_content: str, product_url: str):
    """商品全量信息提取"""
    if not html_content:
        return {"_status": "page_load_failed"}
        
    soup = BeautifulSoup(html_content, 'html.parser')
    details = {
        "标题": "N/A", "产品评分": "N/A", "类目": "N/A", "价格": "N/A", 
        "销售和发货方": "N/A", "运费": "N/A", "EAN": "N/A", "SKU": "N/A", 
        "品牌": "N/A", "描述": "N/A"
    }

    # 1. 404检测
    if soup.select(".error404__title"):
        return {"_status": "invalid"}

    # 2. 标题和价格
    title_el = soup.select_one("h1.product-header__title")
    if title_el: details["标题"] = title_el.get_text(strip=True)

    price_el = soup.select_one(".product-price-info .price__numbers")
    if price_el: details["价格"] = price_el.get_text(strip=True)

    # 3. 运费
    shipping_found = False
    lt_boxes = soup.select(".lead-time-box__price, .lead-time-box__option")
    for box in lt_boxes:
        txt = box.get_text(strip=True)
        if "€" in txt or "Grátis" in txt:
            details["运费"] = txt.replace('Desde', '').strip().replace(',', '.')
            shipping_found = True
            break
            
    if not shipping_found:
        ship_selectors = [".bold.notranslate.bold", ".add-07", ".product-price-info__shipping"]
        for selector in ship_selectors:
            elements = soup.select(selector)
            for el in elements:
                t = el.get_text(strip=True)
                if t and any(c.isdigit() or "Grátis" in t for c in t):
                    details["运费"] = t.replace(',', '.')
                    shipping_found = True
                    break
            if shipping_found: break

    # 4. 规格和描述提取 (针对静态 HTML，通常所有 Modal 的 DOM 会隐藏存在于源码中)
    rows = soup.select(".table-specifications__row")
    for row in rows:
        k = row.select_one(".table__subtitle")
        v = row.select_one(".table-specifications__right-container")
        if k and v:
            key_text = k.get_text(strip=True)
            val_text = v.get_text(strip=True)
            if "EAN" in key_text: details["EAN"] = val_text
            elif "Referência" in key_text: details["SKU"] = val_text
            elif "Marca" in key_text: details["品牌"] = val_text

    desc_parts = []
    sub_title = soup.select_one(".modal__content h3.font-m")
    if sub_title: desc_parts.append(sub_title.get_text(strip=True))
    
    desc_container = soup.select_one(".modal__content .rich-text-wrapper, .about-product .rich-text-wrapper")
    if desc_container: desc_parts.append(desc_container.get_text(strip=True))
    if desc_parts: details["描述"] = "\n".join(desc_parts)

    # 5. 提取图片地址
    imgs = soup.select("img.product-gallery__slider-image")
    urls = [img.get('src') for img in imgs if img.get('src')][:5]
    for i, url in enumerate(urls):
        details[f"图{i+1}_URL"] = url # 后续可独立投递下载任务

    return details


def extract_more_offers_link(html_content: str) -> str:
    """
    从商品详情页源码中，寻找“查看更多卖家”的链接
    """
    if not html_content:
        return None
    
    soup = BeautifulSoup(html_content, 'html.parser')
    # 查找 href 包含 marketplace-see-more-offers 的 a 标签
    link_tag = soup.find('a', href=lambda x: x and '/marketplace-see-more-offers?product_id=' in x)
    
    if link_tag and link_tag.get('href'):
        # 拼接出完整链接: https://www.worten.pt/marketplace-see-more-offers?product_id=...
        return urljoin(BASE_URL, link_tag.get('href'))
    
    return None

def extract_other_sellers(html_content: str, product_url: str):
    """
    从“跟卖列表页”源码中提取所有的卖家卡片信息
    """
    soup = BeautifulSoup(html_content, 'html.parser')
    sellers_list = []
    
    # 获取所有的卖家卡片（排除骨架屏 .seller-card--loading）
    cards = soup.select("article.seller-card:not(.seller-card--loading)")
    if not cards: 
        return []

    for i, card in enumerate(cards):
        seller_info = {
            "初始链接": product_url, 
            "店铺名称": "N/A", 
            "链接": "N/A",
            "店铺运费": "0", 
            "送货时间": "N/A", 
            "price": "N/A"
        }
        
        # 提取价格 (如果存在)
        price_elem = card.select_one("div.seller-card__buybox-container > span > span > span")
        if price_elem:
            # 假设你保留了 parse_price 函数
            price_val = parse_price(price_elem.get_text(strip=True))
            seller_info['price'] = f"€{price_val:.2f}" if price_val is not None else "N/A"

        # 提取名称和链接
        name_t2 = card.select_one(".seller-card__name")
        link_t1 = card.select_one(".seller-card__seller a")
        
        if name_t2: # 官方自营
            seller_info['店铺名称'] = name_t2.get_text(strip=True)
            seller_info['链接'] = BASE_URL
        elif link_t1: # 第三方跟卖
            seller_info['店铺名称'] = link_t1.get_text(strip=True)
            href = link_t1.get('href')
            seller_info['链接'] = urljoin(BASE_URL, href) if href else "N/A"
            
        # 提取运费
        shipping_elem = card.select_one(".seller-card__shipping--price")
        if shipping_elem:
            seller_info['店铺运费'] = shipping_elem.get_text(strip=True).replace(',', '.')

        # 提取送货时间
        delivery_elems = card.select("span.neu-11")
        if delivery_elems:
            seller_info['送货时间'] = delivery_elems[-1].get_text(strip=True)

        sellers_list.append(seller_info)

    return sellers_list

def extract_shop_product_urls(html_content: str) -> list:
    """仅从店铺/搜索列表页提取商品链接"""
    if not html_content:
        return []
    
    urls = []
    soup = BeautifulSoup(html_content, 'html.parser')
    
    # 优先使用 JSON-LD 提取 (速度快，抗页面 DOM 变化)
    json_ld_script = soup.find('script', id='schema-jsonld-filtered-grid-item-list')
    if json_ld_script and json_ld_script.string:
        try:
            data = json.loads(json_ld_script.string)
            items = data.get('itemListElement', [])
            for item in items:
                prod = item.get('item', {})
                url = prod.get('url')
                if url:
                    urls.append(url)
            if urls:
                return urls
        except Exception as e:
            logger.error(f"JSON-LD parsing failed for URLs: {e}")
            pass
            
    # Fallback：降级使用 DOM 提取链接
    link_tags = soup.select("article.product-card a.w-app-link")
    for link in link_tags:
        href = link.get('href')
        if href:
            urls.append(urljoin(BASE_URL, href))
            
    # 去重并返回
    return list(set(urls))