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


class SeriesInfo(TypedDict):
    series_name: str
    season_number: int
    tmdb_season_number: int | None
    brief: str
    post_url: str
    tmdb_id: int | None


def _tmdb_auth(api_key: str, params: dict, headers: dict) -> None:
    if api_key.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {api_key}"
    else:
        params["api_key"] = api_key


_COUNTRY_ZH = {
    "CN": "中国大陆",
    "HK": "中国香港",
    "TW": "中国台湾",
    "US": "美国",
    "GB": "英国",
    "JP": "日本",
    "KR": "韩国",
    "IN": "印度",
    "FR": "法国",
    "DE": "德国",
    "CA": "加拿大",
    "AU": "澳大利亚",
    "ES": "西班牙",
    "IT": "意大利",
    "RU": "俄罗斯",
    "TH": "泰国",
    "SE": "瑞典",
    "NO": "挪威",
    "DK": "丹麦",
    "NZ": "新西兰",
    "MX": "墨西哥",
    "BR": "巴西",
    "SG": "新加坡",
}


def _format_countries(details: dict) -> str:
    codes = details.get("origin_country") or []
    names: list[str] = []
    if isinstance(codes, list) and codes:
        for code in codes:
            c = str(code).upper()
            label = _COUNTRY_ZH.get(c, c)
            if label and label not in names:
                names.append(label)
    if not names:
        for item in details.get("production_countries") or []:
            if not isinstance(item, dict):
                continue
            code = str(item.get("iso_3166_1") or "").upper()
            label = _COUNTRY_ZH.get(code) or str(item.get("name") or "").strip()
            if label and label not in names:
                names.append(label)
    return " / ".join(names[:3])


def _format_actors(details: dict, limit: int = 5) -> str:
    cast = ((details.get("credits") or {}).get("cast")) or []
    names = [
        str(person.get("name") or "").strip()
        for person in cast[:limit]
        if isinstance(person, dict) and str(person.get("name") or "").strip()
    ]
    return " / ".join(names)


def _format_genres(details: dict) -> str:
    genres = details.get("genres") or []
    names = [
        str(g.get("name") or "").strip()
        for g in genres
        if isinstance(g, dict) and str(g.get("name") or "").strip()
    ]
    return " / ".join(names[:4])


def fetch_tmdb_rich_metadata(
    media_type: str,
    query: str,
    year: int | str | None = None,
    tmdb_id: int | None = None,
) -> dict:
    """Fetch rich TMDB metadata including actors, country, genres, rating, release_date, overview, and poster."""
    norm_type = "tv" if str(media_type).lower() in ("series", "tv") else "movie"
    result = {
        "tmdb_id": tmdb_id,
        "title": query,
        "original_title": "",
        "year": str(year or "").strip(),
        "release_date": "",
        "rating": 0.0,
        "country": "",
        "actors": "",
        "genres": "",
        "overview": "",
        "post_url": "",
    }
    api_key = str(init.bot_config.get("tmdb_api_key", "")).strip()
    if not api_key or api_key.lower() == "your_tmdb_api_key":
        return result

    headers = {"accept": "application/json", "user-agent": init.USER_AGENT}
    try:
        resolved_id = int(tmdb_id) if tmdb_id and int(tmdb_id) > 0 else None
        if not resolved_id:
            params: dict = {
                "query": query,
                "language": "zh-CN",
                "include_adult": "false",
                "page": 1,
            }
            if year and str(year).isdigit():
                params["first_air_date_year" if norm_type == "tv" else "year"] = int(year)
            _tmdb_auth(api_key, params, headers)
            resp = requests.get(
                f"https://api.themoviedb.org/3/search/{norm_type}",
                headers=headers,
                params=params,
                timeout=15,
            )
            if resp.status_code != 200:
                return result
            items = resp.json().get("results") or []
            if not items:
                return result
            with_poster = [r for r in items if r.get("poster_path")]
            candidates = with_poster or items
            title_key = "name" if norm_type == "tv" else "title"
            orig_key = "original_name" if norm_type == "tv" else "original_title"
            matched = next(
                (r for r in candidates if query in (r.get(title_key), r.get(orig_key))),
                candidates[0],
            )
            resolved_id = int(matched["id"])

        detail_params: dict = {
            "language": "zh-CN",
            "append_to_response": "credits",
        }
        detail_headers = {"accept": "application/json", "user-agent": init.USER_AGENT}
        _tmdb_auth(api_key, detail_params, detail_headers)
        detail_resp = requests.get(
            f"https://api.themoviedb.org/3/{norm_type}/{resolved_id}",
            headers=detail_headers,
            params=detail_params,
            timeout=15,
        )
        if detail_resp.status_code != 200:
            return result
        details = detail_resp.json() or {}
        date_str = str(
            details.get("first_air_date" if norm_type == "tv" else "release_date") or ""
        )
        result["tmdb_id"] = resolved_id
        result["title"] = (
            details.get("name" if norm_type == "tv" else "title")
            or details.get("original_name" if norm_type == "tv" else "original_title")
            or query
        )
        result["original_title"] = str(
            details.get("original_name" if norm_type == "tv" else "original_title") or ""
        )
        result["release_date"] = date_str
        if len(date_str) >= 4 and date_str[:4].isdigit():
            result["year"] = date_str[:4]
        try:
            result["rating"] = round(float(details.get("vote_average") or 0), 1)
        except (TypeError, ValueError):
            result["rating"] = 0.0
        result["country"] = _format_countries(details)
        result["actors"] = _format_actors(details)
        result["genres"] = _format_genres(details)
        result["overview"] = str(details.get("overview") or "").strip()
        if details.get("poster_path"):
            result["post_url"] = f"https://image.tmdb.org/t/p/w500{details['poster_path']}"
        return result
    except Exception as error:
        _log("warning", f"TMDB 详情元数据获取失败[{query}]: {error}")
        return result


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
    _tmdb_auth(api_key, params, headers)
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
        if matched.get("id"):
            movie_info["tmdb_id"] = int(matched["id"])
        if matched.get("original_title"):
            movie_info["original_title"] = matched["original_title"]
        if matched.get("vote_average"):
            movie_info["rating"] = round(float(matched["vote_average"]), 1)
        if release_date:
            movie_info["release_date"] = release_date
        if matched.get("poster_path"):
            movie_info["post_url"] = f"https://image.tmdb.org/t/p/w500{matched['poster_path']}"
        return movie_info
    except Exception as e:
        init.logger.error(f"TMDB API获取封面失败: {e}")
        return movie_info


def _series_match_score(query: str, reference: str, candidate: dict) -> int:
    query_text = str(query or "").strip().lower()
    reference_text = str(reference or "").lower()
    names = [
        str(candidate.get("name") or "").strip().lower(),
        str(candidate.get("original_name") or "").strip().lower(),
    ]
    score = 0
    if query_text in names:
        score += 50
    elif any(query_text and name.startswith(query_text) for name in names):
        score += 15

    first_air_date = str(candidate.get("first_air_date") or "")
    candidate_year = first_air_date[:4] if len(first_air_date) >= 4 else ""
    reference_years = {
        year
        for year in re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", reference_text)
    }
    if candidate_year in reference_years:
        score += 100

    markers = (
        (2, r"(?:第二季|第2季|blue\s+planet\s+ii|\bii\b)"),
        (3, r"(?:第三季|第3季|blue\s+planet\s+iii|\biii\b)"),
        (4, r"(?:第四季|第4季|blue\s+planet\s+iv|\biv\b)"),
    )
    for ordinal, pattern in markers:
        if not re.search(pattern, reference_text, re.IGNORECASE):
            continue
        title_markers = (
            str(ordinal),
            {2: " ii", 3: " iii", 4: " iv"}[ordinal],
        )
        if any(
            marker in f" {name}"
            for name in names
            for marker in title_markers
        ):
            score += 60
    return score


def _standalone_series_ordinal(series_name: str) -> int | None:
    text = str(series_name or "").lower()
    markers = (
        (4, r"(?:\biv\b|第4季|第四季|4$)"),
        (3, r"(?:\biii\b|第3季|第三季|3$)"),
        (2, r"(?:\bii\b|第2季|第二季|2$)"),
    )
    for ordinal, pattern in markers:
        if re.search(pattern, text):
            return ordinal
    return None


def _fetch_tmdb_season(
    series_id: int,
    requested_season: int,
    fallback_season: int | None,
    api_key: str,
) -> tuple[dict, int] | None:
    season_numbers = [requested_season]
    if fallback_season and fallback_season != requested_season:
        season_numbers.append(fallback_season)

    for season_number in season_numbers:
        params = {"language": "zh-CN"}
        headers = {"accept": "application/json", "user-agent": init.USER_AGENT}
        _tmdb_auth(api_key, params, headers)
        response = requests.get(
            f"https://api.themoviedb.org/3/tv/{series_id}/season/{season_number}",
            headers=headers,
            params=params,
            timeout=15,
        )
        if response.status_code != 200:
            continue
        season = response.json()
        if int(season.get("season_number", -1)) == season_number:
            return season, season_number
    return None


def get_series_cover_by_api(
    query: str,
    season_number: int,
    reference: str = "",
) -> SeriesInfo:
    series_info: SeriesInfo = {
        "series_name": query,
        "season_number": season_number,
        "tmdb_season_number": None,
        "brief": "",
        "post_url": "",
        "tmdb_id": None,
    }
    api_key = str(init.bot_config.get("tmdb_api_key", "")).strip()
    if not api_key or api_key.lower() == "your_tmdb_api_key":
        _log("warning", "未配置TMDB API Key(tmdb_api_key)")
        return series_info

    headers = {"accept": "application/json", "user-agent": init.USER_AGENT}
    params = {
        "query": query,
        "language": "zh-CN",
        "include_adult": "false",
        "page": 1,
    }
    _tmdb_auth(api_key, params, headers)

    try:
        search_response = requests.get(
            "https://api.themoviedb.org/3/search/tv",
            headers=headers,
            params=params,
            timeout=15,
        )
        if search_response.status_code != 200:
            _log(
                "warning",
                f"TMDB剧集搜索失败: {search_response.status_code}"
            )
            return series_info

        results = search_response.json().get("results", [])
        matched = max(
            results,
            key=lambda item: _series_match_score(query, reference, item),
            default=None,
        )
        if not matched or not matched.get("id"):
            _log("info", f"TMDB未找到匹配剧集: {query}")
            return series_info

        series_id = int(matched["id"])
        series_info["tmdb_id"] = series_id
        series_info["series_name"] = (
            matched.get("name") or matched.get("original_name") or query
        )

        ordinal = _standalone_series_ordinal(series_info["series_name"])
        fallback_season = 1 if ordinal and ordinal == season_number else None
        season_result = _fetch_tmdb_season(
            series_id,
            season_number,
            fallback_season,
            api_key,
        )
        if not season_result:
            _log(
                "warning",
                f"TMDB未找到剧集[{series_id}]第{season_number}季信息"
            )
            return series_info

        season, tmdb_season_number = season_result
        series_info["tmdb_season_number"] = tmdb_season_number
        series_info["brief"] = (
            season.get("overview")
            or matched.get("overview")
            or ""
        )
        if season.get("poster_path"):
            series_info["post_url"] = (
                f"https://image.tmdb.org/t/p/w500{season['poster_path']}"
            )
        return series_info
    except Exception as error:
        _log("error", f"TMDB API获取剧集封面失败: {error}")
        return series_info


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