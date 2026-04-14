import time
import random
import string
import logging
import requests
import threading
from typing import Optional
import src.configloader as configloader

logger = logging.getLogger('worten_scraper')
c = configloader.config()

API_PORT = c.get_key("cf_bypass_port") or 3000
API_HOST = c.get_key("cf_host") or "127.0.0.1"
API_URL = f"http://{API_HOST}:{API_PORT}/cf-clearance-scraper"

PROXY_HOST = c.get_key('PROXY_HOST')
PROXY_PORT = c.get_key('PROXY_PORT')
PROXY_USER_BASE = c.get_key('PROXY_USER_BASE')
PROXY_PASS = c.get_key('PROXY_PASS')

_PROXY_LOCK = threading.Lock()
_PROXY_SESSION_STATE = {"session_id": None, "request_count": 0, "limit": 0, "current_config": None}

def get_proxy_config(force_rotate=False):
    if not PROXY_HOST: return None
    with _PROXY_LOCK:
        state = _PROXY_SESSION_STATE
        if force_rotate or state["session_id"] is None or state["request_count"] >= state["limit"]:
            session_id = ''.join(random.choices(string.ascii_letters + string.digits, k=8))
            full_username = f"{PROXY_USER_BASE}-sid-{session_id}-stime-60"
            state["session_id"] = session_id
            state["current_config"] = {
                "host": PROXY_HOST, "port": PROXY_PORT, 
                "username": full_username, "password": PROXY_PASS
            }
            state["limit"] = random.randint(50, 100) # 降低单IP复用次数
            state["request_count"] = 0
            logger.info(f"轮换代理 IP 隧道: {session_id}")
        state["request_count"] += 1
        return state["current_config"]

def fetch_html_direct(url, max_retries=3) -> Optional[str]:
    """直接调用 CF API 获取网页源码"""
    for attempt in range(max_retries):
        force_new_ip = (attempt > 0)
        proxy_conf = get_proxy_config(force_rotate=force_new_ip)
        payload = {"url": url, "mode": "source"}  # source 模式返回源码
        if proxy_conf: 
            payload["proxy"] = proxy_conf
            
        try:
            response = requests.post(API_URL, json=payload, timeout=(15, 90))
            if response.status_code == 200:
                data = response.json()
                if isinstance(data, dict) and data.get('code') == 200:
                    return data.get('source') or data.get('data')
                elif isinstance(data, str): 
                    return data
            elif response.status_code in [403, 429, 502, 503, 504]:
                logger.warning(f"API 状态异常 {response.status_code}，正在重试...")
                time.sleep(random.uniform(2, 5))
            else:
                logger.error(f"API 错误 {response.status_code} - {url}")
        except Exception as e:
            logger.error(f"连接 API 失败: {e}，正在重试...")
            
        time.sleep(2 + attempt * 2)
    return None