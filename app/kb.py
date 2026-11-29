"""知識庫：每個帳號放自己的文件（管理員可以放共用的），Kiki 回答前用 search_knowledge 工具查相關段落。

    data_dir/kb/shared/<編號>.json|.txt|.vec        管理員放的，大家都查得到
    data_dir/kb/users/<帳號>/<編號>.json|.txt|.vec   每個帳號自己的，只有本人查得到

文字在瀏覽器裡抽好才送來（PDF 也是），主機只收文字。每份文件切成約 800 字一段（前後重疊約 100 字，
盡量在段落、換行、句尾切），用 Ollama 的 /api/embed 算向量（config.json 的 kb_model），
存成 float32（.vec，寫入時已經正規化，所以查詢時內積＝餘弦相似度）。.json 是索引（名稱、每段的起訖位置、
用哪個模型算的），.txt 是全文。查詢是暴力比對：自己的＋共用的全部比一次，取最像的 5 段。
總量上限算的是實際占的磁碟（文字＋向量；1024 維的向量大約是中文文字的兩倍大）。
換了 kb_model 之後，舊模型算的文件查不到（標「要重新上傳」），因為不同模型的向量不能互相比。
"""
import array
import collections
import heapq
import json
import math
import operator
import os
import re
import secrets
import shutil
import sys
import threading
import time

from ollama_api import OllamaError
from skills import USER_RE, win_ok

DEFAULT_MODEL = "qwen3-embedding:0.6b-q8_0"
CHUNK = 800                 # 一段最多幾個字
OVERLAP = 100               # 下一段往回重疊幾個字
MIN_CUT = 400               # 切點最早在一段的第幾個字（太早切會變成一堆小段）
EMBED_CTX = 2048            # 嵌入模型的長度：一段最多 800 字就夠，用預設的 32768 會多吃約 3.5 GB 顯存（warm.sh 要用同一個值，不然會重載）
BREAKS = ("\n\n", "\n", "。", "！", "？", "；", ". ", "! ", "? ", "; ", "，", ", ", " ")
OVERLAP_BREAKS = ("\n", "。", "！", "？", "；", ". ", "! ", "? ", " ")
BATCH = 16                  # 一次送幾段去算向量
TOP_K = 5
MAX_TEXT = 2 * 1024 * 1024            # 一份文件的文字（UTF-8 位元組）
MAX_USER_BYTES = 50 * 1024 * 1024     # 一個帳號全部文件占的磁碟（文字＋向量）
MAX_SHARED_BYTES = 200 * 1024 * 1024  # 共用文件加起來
MAX_DOCS_USER = 300
MAX_DOCS_SHARED = 1000
MAX_NAME = 120
MAX_QUERY = 500
MAX_DIM = 16384
CACHE_MAX = 512 * 1024 * 1024         # 記憶體裡最多快取多少位元組的向量
EMBED_WAIT = 600                      # 別人正在算向量時最多等幾秒（顯示卡只有一組）
SEARCH_SLOTS = 2                      # 同時最多幾個查詢（暴力比對很吃 CPU）
SEARCH_WAIT = 60
ID_RE = re.compile(r"^[0-9a-f]{12}$")
BAD_NAME = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]')
_dot = getattr(math, "sumprod", None) or (lambda a, b: sum(map(operator.mul, a, b)))   # 3.12 以上有 C 寫的 sumprod


class KbError(ValueError):
    pass


def check_name(name):
    """文件名稱（通常是檔名）：不能有路徑符號、控制字元，不能是 Windows 的裝置名稱（nul、con…）。"""
    name = re.sub(r"\s+", " ", str(name or "")).strip()
    if not name or len(name) > MAX_NAME or BAD_NAME.search(name) or name.startswith(".") or not win_ok(name):
        raise KbError("文件名稱不對：最多 %d 字，不能有 / \\ : * ? \" < > |，也不能是 nul、con 這類名稱" % MAX_NAME)
    return name


def clean_text(text):
    text = str(text if text is not None else "").replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    if not text.strip():
        raise KbError("文件裡沒有文字（掃描的 PDF、圖片檔抽不出字）")
    if len(text.encode("utf-8")) > MAX_TEXT:
        raise KbError("文件太大：抽出來的文字最多 2 MB，請把檔案拆小一點")
    return text


def chunk(text, size=CHUNK, overlap=OVERLAP):
    """切段：每段最多 size 字，盡量在段落、換行、句尾切；下一段從上一段結尾往回 overlap 字內的句子開頭開始。
    回傳 [(起, 迄)]（字元位置，去掉頭尾空白，空白段不算）。"""
    n, out, pos = len(text), [], 0
    while pos < n:
        while pos < n and text[pos].isspace():
            pos += 1
        if pos >= n:
            break
        end = min(n, pos + size)
        if end < n:
            lo = pos + min(MIN_CUT, size // 2)
            for b in BREAKS:
                i = text.rfind(b, lo, end)
                if i >= 0:
                    end = i + len(b)
                    break
        e = end
        while e > pos and text[e - 1].isspace():
            e -= 1
        if e > pos:
            out.append((pos, e))
        if end >= n:
            break
        nxt = max(end - overlap, pos + 1)
        cuts = [i + len(b) for b in OVERLAP_BREAKS for i in (text.find(b, nxt, end - 1),) if i >= 0]
        pos = min(cuts) if cuts else nxt
    return out


def _unit(v):
    if not isinstance(v, list) or not v or len(v) > MAX_DIM or not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v):
        raise KbError("嵌入模型回傳的向量格式不對")
    n = math.sqrt(_dot(v, v))
    return array.array("f", [x / n for x in v] if n else v)


def _embed_error(model, e):
    msg = str(e)
    low = msg.lower()
    if "not found" in low or "try pulling" in low:
        return ("知識庫要用嵌入模型「%s」，這台還沒下載。請管理員到「模型」的「嵌入」分類（或面板的下載）下載 %s 之後再試。"
                % (model, model))
    if "does not support" in low:
        return "「%s」不是嵌入模型，算不了向量（config.json 的 kb_model 要填嵌入模型）" % model
    return "算向量失敗（%s）：%s" % (model, msg)


def _disk(m):
    """一份文件占的磁碟：文字＋向量（舊的索引沒有 vec_bytes 就用段數×維度估）。"""
    vec = m.get("vec_bytes")
    if not isinstance(vec, int):
        vec = len(m.get("chunks") or []) * int(m.get("dim") or 0) * 4
    return int(m.get("bytes") or 0) + vec


def _write_bytes(path, data):
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _vec_bytes(vecs):
    arr = array.array("f")
    for v in vecs:
        arr.extend(v)
    if sys.byteorder == "big":       # 檔案一律存 little-endian，搬到別台也讀得懂
        arr.byteswap()
    return arr.tobytes()


class KnowledgeBase:
    def __init__(self, data_dir, ollama, model=None):
        self.root = os.path.join(data_dir, "kb")
        self.ollama = ollama
        self.model = str(model or "").strip() or DEFAULT_MODEL
        self.lock = threading.Lock()            # 寫檔
        self.gpu = threading.Semaphore(1)       # 一次只讓一份文件算向量
        self.searching = threading.BoundedSemaphore(SEARCH_SLOTS)
        self.cache_lock = threading.Lock()
        self.cache = collections.OrderedDict()  # .vec 路徑 -> (mtime_ns, 大小, array)，最久沒用的先丟
        self.cache_bytes = 0

    # ── 路徑 ──
    def _scope_dir(self, user, scope):
        if scope == "shared":
            return os.path.join(self.root, "shared")
        if scope == "me" and USER_RE.match(user or ""):
            return os.path.join(self.root, "users", user)
        raise KbError("知識庫範圍不對")

    def _split_id(self, user, did):
        scope, _, hexid = str(did or "").partition(":")
        if not ID_RE.match(hexid):
            raise KbError("文件編號不對")
        return scope, hexid, self._scope_dir(user, scope)

    # ── 讀 ──
    def _metas(self, scope_dir):
        out = []
        try:
            names = sorted(os.listdir(scope_dir))
        except OSError:
            return out
        for n in names:
            hexid, ext = os.path.splitext(n)
            if ext != ".json" or not ID_RE.match(hexid):
                continue
            try:
                with open(os.path.join(scope_dir, n), "rb") as f:
                    m = json.loads(f.read().decode("utf-8"))
                if isinstance(m, dict) and isinstance(m.get("chunks"), list) and isinstance(m.get("dim"), int):
                    m["id"] = hexid
                    out.append(m)
            except (OSError, ValueError, UnicodeDecodeError):
                continue
        return out

    def _visible(self, user):
        """(scope, 資料夾, 索引) 這個帳號查得到的全部文件：自己的＋共用的。"""
        rows = [("shared", self._scope_dir(user, "shared"), m) for m in self._metas(self._scope_dir(user, "shared"))]
        if USER_RE.match(user or ""):
            d = self._scope_dir(user, "me")
            rows += [("me", d, m) for m in self._metas(d)]
        return rows

    @staticmethod
    def _row(scope, m, model):
        return {"id": "%s:%s" % (scope, m["id"]), "name": m.get("name", ""), "scope": scope, "chars": m.get("chars", 0),
                "bytes": m.get("bytes", 0), "disk": _disk(m), "chunks": len(m["chunks"]), "at": m.get("at", 0),
                "stale": m.get("model") != model}

    def list(self, user):
        rows = [self._row(s, m, self.model) for s, _, m in self._visible(user)]
        rows.sort(key=lambda r: (-r["at"], r["name"]))
        return rows

    def count(self, user):
        """查得到的文件數（舊模型算的不算）。"""
        return sum(1 for _, _, m in self._visible(user) if m.get("model") == self.model)

    def used(self, user, scope="me"):
        """這個範圍占的磁碟（文字＋向量），總量上限就是算這個。"""
        try:
            return sum(_disk(m) for m in self._metas(self._scope_dir(user, scope)))
        except KbError:
            return 0

    # ── 算向量 ──
    def _query_text(self, q):
        # Qwen3-Embedding 的查詢要加一行說明（文件本身不用）；其他模型直接送
        if "qwen3-embedding" in self.model.lower():
            return "Instruct: Given a question, retrieve passages from the user's documents that answer it\nQuery: " + q
        return q

    def embed(self, texts, progress=None):
        out = []
        for i in range(0, len(texts), BATCH):
            part = texts[i:i + BATCH]
            try:
                r = self.ollama.post("/api/embed", {"model": self.model, "input": part, "truncate": True, "options": {"num_ctx": EMBED_CTX}}, timeout=300)
            except OllamaError as e:
                raise KbError(_embed_error(self.model, e))
            vecs = r.get("embeddings") if isinstance(r, dict) else None
            if not isinstance(vecs, list) or len(vecs) != len(part):
                raise KbError("嵌入模型回傳的格式不對")
            out.extend(_unit(v) for v in vecs)
            if len({len(v) for v in out}) > 1:
                raise KbError("嵌入模型回傳的向量長度不一致")
            if progress:
                progress(len(out), len(texts))
        return out

    # ── 寫 ──
    def _need(self, scope, is_admin):
        if scope == "shared" and not is_admin:
            raise KbError("共用文件只有管理員能放、能刪")

    def _room(self, user, scope, name, adding):
        """名額與總量：同名的會被取代，所以不算它原本的大小。"""
        metas = [m for m in self._metas(self._scope_dir(user, scope)) if m.get("name") != name]
        max_docs, max_bytes = (MAX_DOCS_SHARED, MAX_SHARED_BYTES) if scope == "shared" else (MAX_DOCS_USER, MAX_USER_BYTES)
        if len(metas) >= max_docs:
            raise KbError("文件數量到上限了（%d 份），先刪掉一些" % max_docs)
        if sum(_disk(m) for m in metas) + adding > max_bytes:
            raise KbError("%s加起來超過 %d MB 了，先刪掉一些" % ("共用文件" if scope == "shared" else "你的文件", max_bytes // (1024 * 1024)))

    def add(self, user, scope, name, text, is_admin=False, progress=None):
        """放一份文件（同一個範圍裡同名的會被取代）。progress(已算, 全部) 每算完一批呼叫一次。"""
        self._need(scope, is_admin)
        base = self._scope_dir(user, scope)
        name, text = check_name(name), clean_text(text)
        size = len(text.encode("utf-8"))
        self._room(user, scope, name, size)
        spans = chunk(text)
        if not spans:
            raise KbError("文件裡沒有文字")
        if not self.gpu.acquire(timeout=EMBED_WAIT):
            raise KbError("有別的文件正在算向量，等一下再試")
        try:
            vecs = self.embed([text[s:e] for s, e in spans], progress)
        finally:
            self.gpu.release()
        vec = _vec_bytes(vecs)
        hexid = secrets.token_hex(6)
        meta = {"name": name, "chars": len(text), "bytes": size, "vec_bytes": len(vec), "chunks": [list(x) for x in spans],
                "model": self.model, "dim": len(vecs[0]), "at": int(time.time())}
        with self.lock:
            self._room(user, scope, name, size + len(vec))     # 現在知道向量多大了；算向量時別的請求也可能放了文件
            os.makedirs(base, exist_ok=True)
            old = [m["id"] for m in self._metas(base) if m.get("name") == name]
            p = os.path.join(base, hexid)
            _write_bytes(p + ".txt", text.encode("utf-8"))
            _write_bytes(p + ".vec", vec)
            _write_bytes(p + ".json", json.dumps(meta, ensure_ascii=False).encode("utf-8"))   # 最後寫索引：有索引才算存在
            for o in old:
                self._remove(base, o)
        meta["id"] = hexid
        return dict(self._row(scope, meta, self.model), replaced=bool(old))

    def _remove(self, base, hexid):
        for ext in (".json", ".vec", ".txt"):           # 先拿掉索引，就算中途失敗也不會留下查得到的半份文件
            try:
                os.remove(os.path.join(base, hexid + ext))
            except FileNotFoundError:
                pass
        with self.cache_lock:
            got = self.cache.pop(os.path.join(base, hexid + ".vec"), None)
            if got:
                self.cache_bytes -= got[1]

    def delete(self, user, did, is_admin=False):
        scope, hexid, base = self._split_id(user, did)
        self._need(scope, is_admin)
        with self.lock:
            if not os.path.isfile(os.path.join(base, hexid + ".json")):
                raise KbError("沒有這份文件")
            self._remove(base, hexid)
        return True

    def purge_user(self, user):
        """刪帳號時把他的文件一起刪。"""
        if USER_RE.match(user or ""):
            shutil.rmtree(self._scope_dir(user, "me"), ignore_errors=True)

    # ── 查 ──
    def _vectors(self, base, m):
        path = os.path.join(base, m["id"] + ".vec")
        try:
            st = os.stat(path)
        except OSError:
            return None
        with self.cache_lock:
            got = self.cache.get(path)
            if got and got[0] == st.st_mtime_ns and got[1] == st.st_size:
                self.cache.move_to_end(path)
                return got[2]
        arr = array.array("f")
        try:
            with open(path, "rb") as f:
                arr.frombytes(f.read())
        except (OSError, ValueError):
            return None
        if sys.byteorder == "big":
            arr.byteswap()
        if len(arr) != len(m["chunks"]) * m["dim"]:
            return None
        with self.cache_lock:
            old = self.cache.pop(path, None)
            if old:
                self.cache_bytes -= old[1]
            while self.cache and self.cache_bytes + st.st_size > CACHE_MAX:     # 最久沒用的先丟
                _, dropped = self.cache.popitem(last=False)
                self.cache_bytes -= dropped[1]
            if st.st_size <= CACHE_MAX:
                self.cache[path] = (st.st_mtime_ns, st.st_size, arr)
                self.cache_bytes += st.st_size
        return arr

    def search(self, user, query, k=TOP_K):
        """回傳 {"results": [{doc, scope, id, text, score}], "docs": 查了幾份, "stale": 幾份是舊模型算的}。"""
        q = re.sub(r"\s+", " ", str(query or "")).strip()[:MAX_QUERY]
        if not q:
            raise KbError("要給搜尋的字")
        rows = self._visible(user)
        docs = [(s, d, m) for s, d, m in rows if m.get("model") == self.model]
        stale = len(rows) - len(docs)
        if not docs:
            return {"results": [], "docs": 0, "stale": stale}
        qv = self.embed([self._query_text(q)])[0]
        if not self.searching.acquire(timeout=SEARCH_WAIT):
            raise KbError("知識庫正忙，等一下再查")
        try:
            return self._rank(docs, qv, k, stale)
        finally:
            self.searching.release()

    def _rank(self, docs, qv, k, stale):
        dim = len(qv)

        def scores():
            for di, (_, base, m) in enumerate(docs):
                vec = self._vectors(base, m) if m["dim"] == dim else None
                if vec is None:
                    continue
                for ci in range(len(m["chunks"])):
                    yield _dot(qv, vec[ci * dim:(ci + 1) * dim]), di, ci
        top = heapq.nlargest(max(1, min(int(k), 20)), scores())
        texts, out = {}, []
        for score, di, ci in top:
            scope, base, m = docs[di]
            if di not in texts:
                try:
                    with open(os.path.join(base, m["id"] + ".txt"), "rb") as f:
                        texts[di] = f.read().decode("utf-8")
                except (OSError, UnicodeDecodeError):
                    texts[di] = ""
            s, e = m["chunks"][ci]
            out.append({"doc": m.get("name", ""), "scope": scope, "id": "%s:%s" % (scope, m["id"]),
                        "text": texts[di][s:e], "score": round(score, 4)})
        return {"results": out, "docs": len(docs), "stale": stale}
