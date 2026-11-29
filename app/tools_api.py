"""Kiki 工具用的 API：網路搜尋、讀網頁（webtools.py），以及一個告訴頁面「現在有哪些工具」的 /api/tools/info。

網路功能要在 config.json 設 searxng（主機上自己架的 SearXNG，例如 http://127.0.0.1:8888）才會開；沒設時兩個 POST 都回 403。
這裡只轉發搜尋字和網址，不會把使用者的登入標頭或任何 cookie 往外送（webtools 自己組請求）。
"""
import webtools


def _base(h):
    return str(h.app.cfg.get("searxng") or "").strip()


def info(h, q):
    kb = h.app.kb
    h.json({"web": bool(_base(h)), "kb": {"docs": kb.count(h.user["name"]), "model": kb.model}})


def _web(h, fn):
    if not _base(h):
        return h.err("這台沒有開網路搜尋（config.json 的 searxng）", 403)
    try:
        return h.json(fn())
    except webtools.WebError as e:
        return h.err(str(e), e.code)


def web_search(h, b):
    _web(h, lambda: {"q": str(b.get("q") or "").strip(), "results": webtools.search(_base(h), b.get("q"))})


def fetch(h, b):
    _web(h, lambda: webtools.fetch(b.get("url")))


GET = {"/api/tools/info": info}
POST = {"/api/tools/web_search": web_search, "/api/tools/fetch": fetch}
USER_OK = {"/api/tools/info", "/api/tools/web_search", "/api/tools/fetch"}
