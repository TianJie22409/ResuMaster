"""联网工具：抓公开网页 + 带着登录态抓网页。

两个层次：
1. fetch_page —— 普通公开网页（公司官网、技术博客、新闻），用 requests 抓 HTML，
   再用内置的"HTML → 纯文本"提取器把标签、脚本、样式全去掉，只留人话；
2. fetch_page_logged_in —— 必须登录才能看的页面（招聘网站、飞书文档、内网资料），
   用 Playwright 驱动你电脑上已经装好的 Edge / Chrome，带上你之前手动登录后保存下来的登录态去读。

登录态存在 data/web_sessions/<网站标识>.json：
- 只存在你自己的电脑上；data/ 已经在 .gitignore 里，永远不会被上传到 Git；
- 只存浏览器里的 Cookie 和本地存储，**不存你的账号密码**；
- 想撤销就删掉那个文件，或者在界面上点「删除」。

安全与礼貌（联网工具最容易踩的坑）：
- 只允许 http / https 两种网址，其它（比如 file:// 读你硬盘）一律拒绝；
- 同一个域名两次抓取至少隔 2 秒，别把人家网站当成爬虫机房；
- 单页最多读 5 MB、最多等 20 秒，超时就放弃，绝不卡死对话。
"""

from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
from agents import function_tool

from resumaster.config import get_settings

# 登录态文件夹名（放在 data/ 下面）
SESSIONS_DIR_NAME = "web_sessions"

# 只允许这两种协议
_ALLOWED_SCHEMES = ("http", "https")
# 同一个域名的最小抓取间隔（秒）
_MIN_INTERVAL_SECONDS = 2.0
# 单页最多读多少字节
_MAX_BYTES = 5 * 1024 * 1024
# 最多等多久（秒）
_TIMEOUT_SECONDS = 20
# 返回给 AI 的正文最多多少字（AI 上下文很贵，别把整页塞进去）
_DEFAULT_MAX_CHARS = 6000
_HARD_MAX_CHARS = 20000

# 伪装成普通浏览器：有些网站会拒绝"一看就是爬虫"的请求
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

# 记录每个域名上一次抓取的时刻，用来限速
_last_request_at: dict[str, float] = {}

# 这些标签里的文字不是"正文"，要整块丢掉（head 里只有标题和元信息，标题我们会单独抠出来）
_SKIP_TAGS = ("script", "style", "noscript", "svg", "template", "head")
# 这些标签结束时要换行，否则所有文字会挤成一行
_BLOCK_TAGS = (
    "p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
    "section", "article", "header", "footer", "table", "ul", "ol", "blockquote",
)


# ================= 登录态文件 =================
def sessions_dir() -> Path:
    """登录态文件夹（不存在就建一个）。"""
    directory = get_settings().data_dir / SESSIONS_DIR_NAME
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _safe_site(site: str) -> str:
    """把网站标识清洗成安全的文件名，防止有人用 ../ 跑到别的目录去。"""
    cleaned = re.sub(r'[\\/:*?"<>|.\s]+', "_", site.strip()).strip("_")
    return cleaned[:60] or "site"


def session_path(site: str) -> Path:
    """某个网站的登录态文件路径。"""
    return sessions_dir() / f"{_safe_site(site)}.json"


def list_saved_sessions() -> list[dict[str, Any]]:
    """列出已经保存了登录态的网站。"""
    items: list[dict[str, Any]] = []
    for path in sorted(sessions_dir().glob("*.json")):
        stat = path.stat()
        items.append(
            {
                "site": path.stem,
                "updated_at": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
                "size_kb": round(stat.st_size / 1024, 1),
            }
        )
    return items


def delete_saved_session(site: str) -> bool:
    """删除某个网站的登录态；本来就没有返回 False。"""
    path = session_path(site)
    if not path.exists():
        return False
    path.unlink()
    return True


# ================= 网址检查与限速 =================
def _check_url(url: str) -> str | None:
    """网址不合格就返回一句人话错误；合格返回 None。"""
    parsed = urlparse(url.strip())
    if parsed.scheme not in _ALLOWED_SCHEMES:
        return f"只支持 http / https 网址，收到的是：{url}"
    if not parsed.netloc:
        return f"网址不完整，缺域名：{url}"
    return None


def _throttle(host: str) -> float:
    """同一个域名两次抓取之间至少隔一小会儿；返回实际等了多久。"""
    now = time.monotonic()
    last = _last_request_at.get(host)
    waited = 0.0
    if last is not None:
        gap = _MIN_INTERVAL_SECONDS - (now - last)
        if gap > 0:
            time.sleep(gap)
            waited = gap
    _last_request_at[host] = time.monotonic()
    return waited


# ================= HTML → 纯文本 =================
class _TextExtractor(HTMLParser):
    """把 HTML 里"给人看的文字"抠出来。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    """HTML → 纯文本：去掉标签、脚本、样式，合并多余空白。"""
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    text = "".join(parser.parts)
    text = re.sub(r"[ \t\xa0]+", " ", text)  # 连续的空格合成一个
    text = re.sub(r"\n\s*\n+", "\n", text)  # 连续的空行合成一行
    return text.strip()


def _extract_title(html: str) -> str:
    """从 HTML 里抠出 <title>。"""
    match = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    return re.sub(r"\s+", " ", match.group(1)).strip() if match else ""


# ================= 层次一：公开网页 =================
def _download(url: str) -> dict[str, Any]:
    """真正发请求的地方（同步；外面用 asyncio.to_thread 包一层，不卡住对话）。"""
    parsed = urlparse(url)
    waited = _throttle(parsed.netloc)

    with requests.get(
        url, headers=_HEADERS, timeout=_TIMEOUT_SECONDS, stream=True, allow_redirects=True
    ) as response:
        content_type = response.headers.get("Content-Type", "")
        if "html" not in content_type.lower():
            return {
                "error": f"这不是网页（Content-Type: {content_type or '未知'}），换个网址试试。",
                "url": url,
            }

        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_content(chunk_size=65536):
            chunks.append(chunk)
            size += len(chunk)
            if size >= _MAX_BYTES:  # 太大了就到此为止
                break

        raw = b"".join(chunks)
        html = raw.decode(response.encoding or "utf-8", errors="replace")
        return {
            "url": response.url,
            "status": response.status_code,
            "title": _extract_title(html),
            "text": html_to_text(html),
            "waited_seconds": round(waited, 2),
        }


@function_tool(strict_mode=False)
async def fetch_page(url: str, max_chars: int = _DEFAULT_MAX_CHARS) -> dict[str, Any]:
    """抓取一个**公开**网页的正文文字（不需要登录就能看的那种）。

    适合：公司官网、技术博客、新闻、公开文档。抓不到或需要登录时会如实报错。

    Args:
        url: 完整网址，必须以 http:// 或 https:// 开头。
        max_chars: 最多返回多少字（默认 6000，AI 上下文很贵）。
    """
    error = _check_url(url)
    if error:
        return {"error": error}

    limit = max(500, min(int(max_chars), _HARD_MAX_CHARS))
    try:
        result = await asyncio.to_thread(_download, url.strip())
    except requests.Timeout:
        return {"error": f"等了 {_TIMEOUT_SECONDS} 秒还没反应，先放弃了：{url}"}
    except Exception as exc:  # noqa: BLE001 - 网络错误千奇百怪，一律如实告诉 AI
        return {"error": f"抓取失败：{exc}"}

    if "error" in result:
        return result

    text = result["text"]
    return {
        "url": result["url"],
        "status": result["status"],
        "title": result["title"],
        "chars": len(text),
        "truncated": len(text) > limit,
        "text": text[:limit],
    }


# ================= 层次二：带登录态 =================
async def _launch(playwright: Any, headless: bool) -> Any:
    """优先用本机已装的 Edge，其次 Chrome，最后才用 Playwright 自带的 Chromium。"""
    problems: list[str] = []
    for channel in ("msedge", "chrome", None):
        try:
            if channel is None:
                return await playwright.chromium.launch(headless=headless)
            return await playwright.chromium.launch(channel=channel, headless=headless)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{channel or 'chromium'}：{exc}")
    raise RuntimeError("找不到可用的浏览器。" + "；".join(problems))


@function_tool(strict_mode=False)
async def fetch_page_logged_in(
    url: str, site: str, max_chars: int = _DEFAULT_MAX_CHARS
) -> dict[str, Any]:
    """带着**已保存的登录态**抓取一个需要登录才能看的网页。

    适合：招聘网站的后台、飞书文档、公司内网资料。
    前提是你之前已经在界面上点「联网登录」把该网站登录过一次。

    Args:
        url: 要读的页面网址（必须 http/https）。
        site: 网站标识（登录时用的那个名字，比如 boss、feishu）。
        max_chars: 最多返回多少字（默认 6000）。
    """
    error = _check_url(url)
    if error:
        return {"error": error}

    path = session_path(site)
    if not path.exists():
        return {
            "error": (
                f"还没有「{site}」的登录态。请先在界面右上角点「联网登录」，"
                "用浏览器登录一次这个网站，之后我就能替你读了。"
            )
        }

    limit = max(500, min(int(max_chars), _HARD_MAX_CHARS))
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return {"error": "没装 Playwright，无法带登录态抓取。请先执行 uv sync。"}

    try:
        async with async_playwright() as playwright:
            browser = await _launch(playwright, headless=True)
            try:
                context = await browser.new_context(storage_state=str(path))
                page = await context.new_page()
                await page.goto(url, wait_until="networkidle", timeout=_TIMEOUT_SECONDS * 1000)
                title = await page.title()
                text = await page.inner_text("body")
            finally:
                await browser.close()
    except Exception as exc:  # noqa: BLE001
        return {"error": f"带登录态抓取失败：{exc}"}

    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    return {
        "url": url,
        "site": _safe_site(site),
        "title": title,
        "chars": len(text),
        "truncated": len(text) > limit,
        "text": text[:limit],
    }


@function_tool(strict_mode=False)
def list_web_sessions() -> dict[str, Any]:
    """列出已经保存了登录态的网站（AI 用它判断能不能带登录态去读某个页面）。"""
    items = list_saved_sessions()
    return {
        "count": len(items),
        "sessions": items,
        "hint": "没有登录态的网站只能用 fetch_page 抓公开页面。",
    }


# ================= 给 Web 外壳用的"登录一次" =================
async def login_and_save(
    site: str, login_url: str, timeout_seconds: int = 300
) -> dict[str, Any]:
    """打开一个**看得见**的浏览器让你手动登录，然后把登录态存下来。

    不收集你的账号密码：密码只在浏览器里输入，存下来的只有 Cookie。
    你登录完直接关掉浏览器窗口就结束了（最多等 timeout_seconds 秒）。
    """
    error = _check_url(login_url)
    if error:
        return {"ok": False, "detail": error}

    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return {"ok": False, "detail": "没装 Playwright，无法打开登录窗口。请先执行 uv sync。"}

    path = session_path(site)
    saved = False
    try:
        async with async_playwright() as playwright:
            browser = await _launch(playwright, headless=False)
            context = await browser.new_context()
            page = await context.new_page()
            await page.goto(login_url)

            deadline = time.monotonic() + timeout_seconds
            while time.monotonic() < deadline:
                await asyncio.sleep(2)
                if not browser.is_connected():  # 你把浏览器关了
                    break
                try:
                    # 每隔 2 秒存一次，这样随时关窗口都不会白登录
                    await context.storage_state(path=str(path))
                    saved = True
                except Exception:  # noqa: BLE001 - 浏览器正在关闭时会失败，直接收工
                    break

            try:
                await browser.close()
            except Exception:  # noqa: BLE001
                pass
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "detail": f"打开登录窗口失败：{exc}"}

    if not saved:
        return {"ok": False, "detail": "没有保存到登录态（窗口可能开得太快就关了）。"}
    return {
        "ok": True,
        "site": _safe_site(site),
        "detail": f"「{_safe_site(site)}」的登录态已保存，以后我可以直接读它的页面了。",
    }


# 导出给 Agent 用的工具清单
WEB_TOOLS = [fetch_page, fetch_page_logged_in, list_web_sessions]
