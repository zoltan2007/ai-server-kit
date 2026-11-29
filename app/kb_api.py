"""知識庫的 API（kb.py）。每個帳號都能看、放、刪自己的文件，查自己的＋共用的；共用文件只有管理員能放、能刪。

上傳：POST /api/kb/upload {scope, name, text}（文字在瀏覽器裡抽好）。檢查不過、嵌入模型還沒下載 → 一般的 JSON 錯誤；
第一批向量算好之後改成一行一行回（NDJSON）：{"t":"p","done":已算,"total":全部} … 最後 {"t":"end","doc":{…}}
或 {"t":"error","error":"…"}。大文件在 CPU 上要算好幾分鐘，頁面靠這個顯示進度。
"""
from kb import KbError, MAX_DOCS_SHARED, MAX_DOCS_USER, MAX_SHARED_BYTES, MAX_TEXT, MAX_USER_BYTES


def _admin(h):
    return h.user.get("role") == "admin"


def _run(h, fn):
    try:
        return h.json(fn())
    except KbError as e:
        return h.err(str(e))
    except OSError as e:          # 磁碟滿之類：回清楚的錯誤，不回 500
        return h.err("存檔失敗：%s" % (e.strerror or e))


def kb_list(h, q):
    kb, name = h.app.kb, h.user["name"]
    _run(h, lambda: {"docs": kb.list(name), "admin": _admin(h), "model": kb.model, "used": kb.used(name),
                     "limits": {"text": MAX_TEXT, "user_bytes": MAX_USER_BYTES, "shared_bytes": MAX_SHARED_BYTES,
                                "user_docs": MAX_DOCS_USER, "shared_docs": MAX_DOCS_SHARED}})


def kb_upload(h, b):
    streaming = []

    def progress(done, total):
        if not streaming:
            h.stream_start()
            streaming.append(True)
        h.send_line({"t": "p", "done": done, "total": total})

    try:
        doc = h.app.kb.add(h.user["name"], str(b.get("scope") or "me"), b.get("name"), b.get("text"), _admin(h), progress)
    except ConnectionError:       # 使用者關掉頁面：算到一半就停，什麼都不存
        return
    except (KbError, OSError) as e:
        msg = str(e) if isinstance(e, KbError) else "存檔失敗：%s" % (e.strerror or e)
        return h.send_line({"t": "error", "error": msg}) if streaming else h.err(msg)
    if not streaming:
        h.stream_start()
    h.send_line({"t": "end", "doc": doc})


def kb_delete(h, b):
    _run(h, lambda: {"ok": h.app.kb.delete(h.user["name"], b.get("id"), _admin(h))})


def kb_search(h, b):
    """search_knowledge 工具：查自己的＋共用的文件，回最像的幾段。"""
    _run(h, lambda: h.app.kb.search(h.user["name"], b.get("q")))


GET = {"/api/kb": kb_list}
POST = {"/api/kb/upload": kb_upload, "/api/kb/delete": kb_delete, "/api/kb/search": kb_search}
USER_OK = {"/api/kb", "/api/kb/upload", "/api/kb/delete", "/api/kb/search"}
