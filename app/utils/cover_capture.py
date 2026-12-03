# -*- coding: utf-8 -*-
import os
import sys
import re
from urllib.parse import quote, urljoin, urlparse

current_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
parent_dir = os.path.dirname(current_dir)
sys.path.append(parent_dir)
sys.path.append(current_dir)
import requests
from bs4 import BeautifulSoup
import init
import asyncio
from typing import TypedDict
from app.core.selenium_browser import SeleniumBrowser


class MovieInfo(TypedDict):
    movie_name: str
    year: int | None
    brief: str
    post_url: str


def get_movie_cover_by_api(query: str, year: int | None = None) -> MovieInfo:
    """
    通过TMDB API获取电影名称、上映年份、简介和封面URL
    API Key读取顺序: config.yaml 的 tmdb_api_key，其次环境变量 TMDB_API_KEY
    同时支持 v3 API Key 和 v4 Read Access Token(Bearer)
    :param query: 电影名称
    :param year: 可选，上映年份
    :return: 电影信息字典；请求失败或无结果时字段使用默认值
    """
    movie_info = {
        "movie_name": query,
        "year": year,
        "brief": "",
        "post_url": "",
    }
    api_key = str(init.bot_config.get('tmdb_api_key', '')).strip()
    if not api_key or api_key.lower() == "your_tmdb_api_key":
        init.logger.warning("未配置TMDB API Key(tmdb_api_key)")
        return movie_info
    headers = {"accept": "application/json", "user-agent": init.USER_AGENT}
    params = {"query": query, "language": "zh-CN", "include_adult": "false", "page": 1}
    if year:
        params["year"] = year
    # v4 token 是JWT(以eyJ开头)，用Bearer；否则作为v3 api_key
    if api_key.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {api_key}"
    else:
        params["api_key"] = api_key
    try:
        response = requests.get("https://api.themoviedb.org/3/search/movie",
                                headers=headers, params=params, timeout=15)
        if response.status_code != 200:
            init.logger.warn(f"TMDB API请求失败: {response.status_code}")
            return movie_info
        results = response.json().get("results", [])
        if not results:
            init.logger.info(f"TMDB未找到匹配电影: {query}")
        # 优先标题完全匹配且有海报的结果，否则取第一个有海报的结果
        with_poster = [r for r in results if r.get("poster_path")]
        candidates = with_poster or results
        if not candidates:
            return movie_info
        matched = next((r for r in candidates
                        if query in (r.get("title"), r.get("original_title"))), candidates[0])
        release_date = matched.get("release_date") or ""
        if isinstance(release_date, str) and release_date[:4].isdigit():
            movie_info["year"] = int(release_date[:4])
        movie_info["movie_name"] = matched.get("title") or matched.get("original_title") or query
        movie_info["brief"] = matched.get("overview") or ""
        if matched.get("poster_path"):
            movie_info["post_url"] = f"https://image.tmdb.org/t/p/w500{matched['poster_path']}"
        return movie_info
    except Exception as e:
        init.logger.error(f"TMDB API获取封面失败: {e}")
        return movie_info


JAVBUS_BASE_URL = "https://www.javbus.com"
JAVDB_BASE_URL = "https://javdb.com"
AV_COVER_REQUEST_TIMEOUT = 20


def _normalize_av_code(value):
    return re.sub(r"[^A-Z0-9]", "", str(value).upper())


def _image_url(node):
    image = node.find("img")
    if image:
        for attribute in ("data-src", "data-original", "data-lazy-src", "src"):
            value = image.get(attribute, "").strip()
            if value and not value.startswith("data:"):
                return value

    style = node.get("style", "")
    match = re.search(r"url\(['\"]?([^)'\"\s]+)", style)
    return match.group(1) if match else ""


def _parse_search_result(html, base_url, query, item_selector, title_selector=None):
    soup = BeautifulSoup(html, "html.parser")
    expected_code = _normalize_av_code(query)

    for item in soup.select(item_selector):
        link = item if item.name == "a" else item.find("a", href=True)
        if not link:
            continue

        image = link.find("img")
        title_node = link.select_one(title_selector) if title_selector else None
        candidates = [
            image.get("title", "") if image else "",
            image.get("alt", "") if image else "",
            title_node.get_text(" ", strip=True) if title_node else "",
            link.get_text(" ", strip=True),
            link.get("href", ""),
        ]
        candidate_text = " ".join(candidates)
        if expected_code not in _normalize_av_code(candidate_text):
            continue

        cover_url = _image_url(link)
        if not cover_url:
            continue

        title = next(
            (value.strip() for value in candidates[:3] if value and value.strip()),
            f"[{query}]已下好，但标题未获取到",
        )
        return urljoin(base_url, link.get("href", "")), urljoin(base_url, cover_url), title

    return None


def _parse_javbus_search(html, base_url, query):
    return _parse_search_result(
        html, base_url, query, "a.movie-box", title_selector=".photo-info"
    )


def _parse_javdb_search(html, base_url, query):
    soup = BeautifulSoup(html, "html.parser")
    expected_code = _normalize_av_code(query)
    for link in soup.select("a.box[href*='/v/'], .movie-list .item a[href*='/v/']"):
        title_node = link.select_one(".video-title")
        candidates = [
            title_node.get_text(" ", strip=True) if title_node else "",
            link.get_text(" ", strip=True),
            link.get("href", ""),
        ]
        if expected_code not in _normalize_av_code(" ".join(candidates)):
            continue

        title = next((value.strip() for value in candidates if value.strip()), query)
        return urljoin(base_url, link.get("href", "")), "", title
    return None


def _parse_javdb_detail(html, base_url, title):
    soup = BeautifulSoup(html, "html.parser")
    selectors = (
        'meta[property="og:image"]',
        ".column-video-cover img",
        ".video-cover img",
        ".cover img",
    )
    for selector in selectors:
        for node in soup.select(selector):
            cover_url = (
                node.get("content", "")
                if node.name == "meta"
                else _image_url(node.parent)
            )
            if not cover_url or "noimage" in cover_url.lower():
                continue
            return urljoin(base_url, cover_url), title
    return None


def _is_blocked_javdb_page(html):
    page_text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True).lower()
    blocked_markers = (
        "access to this site is prohibited",
        "本站禁止了你的網路所在國家的訪問",
        "just a moment",
        "verify you are human",
    )
    return any(marker in page_text for marker in blocked_markers)


def _javbus_cover_url(image_url):
    parsed = urlparse(image_url)
    path = parsed.path
    if "/pics/thumb/" not in path:
        return image_url

    filename = path.rsplit("/", 1)[-1]
    stem, extension = os.path.splitext(filename)
    return parsed._replace(
        path=f"/pics/cover/{stem}_b{extension or '.jpg'}"
    ).geturl()


def _request_headers(referer=None):
    headers = {
        "User-Agent": init.USER_AGENT,
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if referer:
        headers["Referer"] = referer
    return headers


def _log(level, message):
    logger = getattr(init, "logger", None)
    if logger:
        getattr(logger, level)(message)


def _get_javbus_cover(query):
    last_error = None
    for path_template in ("/search/{query}?type=&parent=ce", "/uncensored/search/{query}?type=&parent=uc"):
        search_url = (
            f"{JAVBUS_BASE_URL}"
            f"{path_template.format(query=quote(query, safe=''))}"
        )
        try:
            response = requests.get(
                search_url,
                headers=_request_headers(JAVBUS_BASE_URL),
                timeout=AV_COVER_REQUEST_TIMEOUT,
            )
            response.raise_for_status()
            result = _parse_javbus_search(response.text, JAVBUS_BASE_URL, query)
            if not result:
                continue

            _, thumbnail_url, title = result
            return _javbus_cover_url(thumbnail_url), title
        except Exception as error:
            last_error = error
            _log("warning", f"JavBus封面搜索失败 ({search_url}): {error}")
    if last_error:
        raise last_error
    raise LookupError(f"JavBus未找到番号: {query}")


async def _get_javdb_cover_async(query):
    search_url = f"{JAVDB_BASE_URL}/search?q={quote(query, safe='')}&f=all"
    browser = SeleniumBrowser()
    try:
        await browser.init_browser()
        if not browser.driver:
            raise RuntimeError("浏览器初始化失败")
        await browser.goto(search_url)
        await browser.pass_cloudflare_check()
        html = await browser.get_page_source()
        if _is_blocked_javdb_page(html):
            current_url = await browser.get_current_url()
            raise RuntimeError(f"JavDB页面被地区或验证机制拦截: {current_url}")
        result = _parse_javdb_search(html, JAVDB_BASE_URL, query)
        if not result:
            current_url = await browser.get_current_url()
            raise LookupError(f"JavDB未返回匹配结果: {current_url}")
        detail_url, _, title = result
        await browser.goto(detail_url)
        await browser.pass_cloudflare_check()
        detail_html = await browser.get_page_source()
        if _is_blocked_javdb_page(detail_html):
            current_url = await browser.get_current_url()
            raise RuntimeError(f"JavDB详情页被地区或验证机制拦截: {current_url}")
        detail_result = _parse_javdb_detail(detail_html, JAVDB_BASE_URL, title)
        if not detail_result:
            raise LookupError(f"JavDB详情页未找到有效封面: {detail_url}")
        return detail_result
    except Exception as error:
        _log("warning", f"JavDB封面搜索失败 ({search_url}): {error}")
        raise
    finally:
        await browser.close()


def _get_javdb_cover(query):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_get_javdb_cover_async(query))

    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(lambda: asyncio.run(_get_javdb_cover_async(query))).result()


def get_av_cover(query):
    default_title = f"[{query}]已下好，但源没抓到~"
    default_cover = f"{init.IMAGE_PATH}/no_image.png"

    for provider, fetcher in (("JavBus", _get_javbus_cover), ("JavDB", _get_javdb_cover)):
        try:
            _log("info", f"正在从{provider}搜索AV封面: {query}")
            cover_url, title = fetcher(query)
            if cover_url:
                _log("info", f"从{provider}获取AV封面成功: {query}")
                return cover_url, title or default_title
        except Exception as error:
            _log("warning", f"从{provider}获取AV封面失败: {error}")

    return default_cover, default_title

def is_av_exist(div_list):
    """
    判断搜索结果是否存在
    :param div_list:
    :return:
    """
    is_found = True
    # 倒序遍历提高效率
    for div in reversed(div_list):
        if 'class' in div.attrs:
            if div['class'][0] == 'empty-message':
                is_found = False
                break
    return is_found


if __name__ == '__main__':
    # init.create_logger()
    init.load_yaml_config()
    # tmdb_id = get_tmdb_id("死人", 20)
    # print(f"TMDB ID: {tmdb_id}")
    movie_info = get_movie_cover_by_api("沙漠战士")
    print(f"电影信息: {movie_info}")
    # init.load_yaml_config()
    # init.create_logger()
    # cover_url, title = get_av_cover("ipz-466")
    # print(f"封面URL: {cover_url}")
    # print(f"标题: {title}")