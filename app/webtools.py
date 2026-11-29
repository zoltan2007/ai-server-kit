"""網路搜尋與讀網頁（Kiki 的 web_search／fetch_page 工具）。只用標準函式庫。

搜尋走主機上自己架的 SearXNG（config.json 的 searxng，例如 http://127.0.0.1:8888；沒設＝整個功能關掉）。
讀網頁的防護很嚴，因為模型可能被網頁或文件裡藏的指示騙去讀任何網址（提示注入），拿來掃家裡的網路：
- 只收 http／https，埠號只能 80／443（或不寫），網址不能帶帳號密碼；
- 先查 DNS，只要有一個位址不是公開網路（本機、10.x／172.16–31.x／192.168.x、100.64/10（Tailscale）、
  169.254.x（雲端主機的 metadata）、多播、保留、未指定，以及 IPv6 對應的位址）就拒絕；
- 直接連到檢查過的那個 IP（不再查一次 DNS，避免 DNS rebinding），HTTPS 照常用主機名稱驗憑證；
- 轉址自己處理，每一跳都重新檢查，最多 3 次；不走系統 proxy；不帶任何登入資訊或 cookie
  （使用者的 Authorization 標頭從來不會往外送）。
"""
import codecs
import html
import http.client
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from html.parser import HTMLParser

TIMEOUT = 15
MAX_BYTES = 2 * 1024 * 1024
MAX_TEXT = 20000
MAX_REDIRECTS = 3
MAX_RESULTS = 6
MAX_URL = 2048
MAX_QUERY = 300
ALLOWED_PORTS = (None, 80, 443)
UA = "Mozilla/5.0 (compatible; KikiFetch/1.0)"
BLOCKED_SUFFIX = (".localhost", ".local", ".internal", ".lan", ".home.arpa", ".intranet")
NAT64 = ipaddress.ip_network("64:ff9b::/96")
HTML_TYPES = ("text/html", "application/xhtml+xml")
TEXT_TYPES = ("text/", "application/json", "application/xml", "application/ld+json", "application/rss+xml", "application/atom+xml")


class WebError(ValueError):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


def _clip(s, n):
    s = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", str(s or "")))).strip()
    return s if len(s) <= n else s[:n - 1] + "…"


# ── 搜尋 ──
def search(base, q, n=MAX_RESULTS):
    """問 SearXNG，回傳前 n 筆 [{title, url, snippet}]。SearXNG 是管理員自己架在本機的，不受下面讀網頁的限制。"""
    q = re.sub(r"\s+", " ", str(q or "")).strip()
    if not q:
        raise WebError("要給搜尋的字")
    if len(q) > MAX_QUERY:
        raise WebError("搜尋的字太長（最多 %d 字）" % MAX_QUERY)
    url = base.rstrip("/") + "/search?" + urllib.parse.urlencode({"q": q, "format": "json", "language": "zh-TW"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": UA})
    try:
        with opener.open(req, timeout=TIMEOUT) as r:
            data = r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        if e.code == 403:
            raise WebError("SearXNG 不給 JSON 格式的結果：在它的 settings.yml 的 search.formats 加上 json 再重開", 502)
        raise WebError("搜尋服務 SearXNG 回應 HTTP %d" % e.code, 502)
    except (urllib.error.URLError, OSError) as e:
        raise WebError("連不到搜尋服務 SearXNG（%s）：%s" % (base, getattr(e, "reason", e)), 502)
    try:
        obj = json.loads(data[:MAX_BYTES].decode("utf-8", "replace"))
    except ValueError:
        raise WebError("SearXNG 回傳的不是 JSON", 502)
    out, seen = [], set()
    for r in (obj.get("results") if isinstance(obj, dict) else None) or []:
        if not isinstance(r, dict):
            continue
        u = str(r.get("url") or "").strip()
        if not re.match(r"^https?://", u, re.I) or len(u) > MAX_URL or u in seen:
            continue
        seen.add(u)
        out.append({"title": _clip(r.get("title"), 200) or u, "url": u, "snippet": _clip(r.get("content"), 500)})
        if len(out) >= n:
            break
    return out


# ── 讀網頁：網址與位址檢查 ──
def addr_ok(ip):
    """只收公開網路的位址。IPv6 裡藏著 IPv4 的（::ffff:、6to4、Teredo、NAT64）也拆出來檢查。"""
    try:
        a = ipaddress.ip_address(str(ip).split("%")[0])
    except ValueError:
        return False
    if a.version == 6:
        inner = [a.ipv4_mapped, a.sixtofour] + list(a.teredo or ())
        if a in NAT64:
            inner.append(ipaddress.IPv4Address(int(a) & 0xFFFFFFFF))
        if any(x is not None and not addr_ok(x) for x in inner):
            return False
        if a.is_site_local:
            return False
    bad = a.is_private or a.is_loopback or a.is_link_local or a.is_multicast or a.is_reserved or a.is_unspecified
    return a.is_global and not bad


def check_url(url):
    """格式檢查（還沒查 DNS）。回傳 (scheme, 主機, 埠, 路徑)。"""
    if not isinstance(url, str) or not url.strip() or len(url) > MAX_URL:
        raise WebError("網址是空的或太長")
    url = url.strip()
    if re.search(r"[\x00-\x20\x7f]", url):
        raise WebError("網址裡不能有空白或控制字元")
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port
    except ValueError:
        raise WebError("網址格式不對")
    scheme = u.scheme.lower()
    if scheme not in ("http", "https"):
        raise WebError("只能讀 http／https 的網頁")
    if "@" in u.netloc or u.username is not None or u.password is not None:
        raise WebError("網址不能帶帳號密碼")
    if port not in ALLOWED_PORTS:
        raise WebError("只能讀 80／443 埠的網頁（這個網址用 %s 埠）" % port)
    host = (u.hostname or "").rstrip(".")
    if not host:
        raise WebError("網址少了主機名稱")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        try:
            host = host.encode("idna").decode("ascii").lower()
        except UnicodeError:
            raise WebError("主機名稱不對")
        if host == "localhost" or host.endswith(BLOCKED_SUFFIX) or "." not in host:
            raise WebError("不能讀本機或內部網路的網址")
    path = urllib.parse.quote(u.path or "/", safe="/%:@!$&'()*+,;=~-._")
    if u.query:
        path += "?" + urllib.parse.quote(u.query, safe="/%:@!$&'()*+,;=~-._?")
    return scheme, host, port or (443 if scheme == "https" else 80), path


BLOCKED = "讀不到這個網址：找不到主機，或是本機／內部網路的位址"


def resolve(host, port):
    """查 DNS；全部位址都要是公開的才行。回傳要連的 IP。
    查不到和被擋回同一句話、不寫解析出來的 IP：不讓模型拿這個工具探內網有哪些名字。"""
    try:
        infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise WebError(BLOCKED)
    ips = [sa[0] for _, _, _, _, sa in infos]
    if not ips or not all(addr_ok(ip) for ip in ips):
        raise WebError(BLOCKED)
    return ips[0]


class _Conn(http.client.HTTPConnection):
    """連到指定的 IP（已經檢查過），Host 標頭照樣用主機名稱。"""

    def __init__(self, host, port, ip, timeout):
        super().__init__(host, port, timeout=timeout)
        self.kiki_ip = ip

    def connect(self):
        self.sock = socket.create_connection((self.kiki_ip, self.port), self.timeout)


class _TLSConn(http.client.HTTPSConnection):
    def __init__(self, host, port, ip, timeout):
        self.kiki_ctx = ssl.create_default_context()
        super().__init__(host, port, timeout=timeout, context=self.kiki_ctx)
        self.kiki_ip = ip

    def connect(self):
        self.sock = socket.create_connection((self.kiki_ip, self.port), self.timeout)   # 先掛上：握手太慢時看門狗也關得掉
        self.sock = self.kiki_ctx.wrap_socket(self.sock, server_hostname=self.host)


def _watchdog(conn, seconds):
    """時間到就直接把連線關掉：一個位元組一個位元組慢慢送的伺服器（slowloris）不會卡住處理緒。"""
    fired = threading.Event()

    def kill():
        fired.set()
        s = conn.sock
        if s is not None:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
    t = threading.Timer(max(0.1, seconds), kill)
    t.daemon = True
    t.start()
    return t, fired


def _read(resp, deadline, max_bytes, fired):
    buf, cut = bytearray(), False
    while True:
        if time.monotonic() > deadline:
            cut = True
            break
        try:
            part = resp.read1(min(65536, max_bytes + 1 - len(buf)))     # read1：有多少先拿多少，不等滿
        except OSError:
            if not fired.is_set():
                raise
            cut = True           # 看門狗把連線關了：留下已經收到的
            break
        if not part:
            break
        buf += part
        if len(buf) > max_bytes:
            del buf[max_bytes:]
            cut = True
            break
    enc = (resp.getheader("Content-Encoding") or "").lower().strip()
    if enc in ("gzip", "x-gzip", "deflate"):    # 我們要的是 identity，有些伺服器還是會壓縮；解壓也限大小（防壓縮炸彈）
        d = zlib.decompressobj(16 + zlib.MAX_WBITS if "gzip" in enc else zlib.MAX_WBITS)
        try:
            out = d.decompress(bytes(buf), max_bytes)
        except zlib.error:
            raise WebError("網頁的壓縮格式讀不了", 502)
        cut = cut or bool(d.unconsumed_tail)
        buf = out
    return bytes(buf), cut


def fetch(url, timeout=TIMEOUT, max_bytes=MAX_BYTES, max_text=MAX_TEXT):
    """讀一個公開網頁，回傳 {url（轉址後的）, title, text, truncated}。"""
    deadline = time.monotonic() + timeout
    for hop in range(MAX_REDIRECTS + 1):
        scheme, host, port, path = check_url(url)
        ip = resolve(host, port)
        left = deadline - time.monotonic()
        if left <= 0:
            raise WebError("讀網頁超過 %g 秒，放棄了" % timeout, 504)
        conn = (_TLSConn if scheme == "https" else _Conn)(host, port, ip, left)
        timer, fired = _watchdog(conn, left)
        try:
            conn.request("GET", path, headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5",
                                               "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8", "Connection": "close"})
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308):
                loc = (resp.getheader("Location") or "").strip()
                if not loc:
                    raise WebError("網頁要轉址，但沒有給新網址", 502)
                if hop >= MAX_REDIRECTS:
                    raise WebError("轉址太多次（最多 %d 次）" % MAX_REDIRECTS, 502)
                url = urllib.parse.urljoin(url, loc)
                continue
            if resp.status >= 400:
                raise WebError("網頁回應 HTTP %d" % resp.status, 502)
            ctype = resp.getheader("Content-Type") or ""
            data, cut = _read(resp, deadline, max_bytes, fired)
            if fired.is_set():           # 看門狗關的：拿到的可能只有一半
                if not data:
                    raise WebError("讀網頁超過 %g 秒，放棄了" % timeout, 504)
                cut = True
        except (OSError, http.client.HTTPException) as e:
            if fired.is_set() or isinstance(e, socket.timeout):     # 看門狗或 socket 逾時，誰先到都一樣
                raise WebError("讀網頁超過 %g 秒，放棄了" % timeout, 504)
            raise WebError("讀不到這個網頁：%s" % (getattr(e, "reason", None) or e), 502)
        finally:
            timer.cancel()
            conn.close()
        return dict(to_text(data, ctype, max_text, cut), url=url)
    raise WebError("轉址太多次", 502)


# ── 網頁 → 文字 ──
def _charset(data, ctype, is_html):
    m = re.search(r"charset=[\"']?([\w.:-]+)", ctype, re.I)
    if not m and is_html:
        m = re.search(rb"<meta[^>]+charset=[\"']?([\w.:-]+)", data[:4096], re.I)
    name = m.group(1) if m else None
    if isinstance(name, bytes):
        name = name.decode("ascii", "ignore")
    if name:
        try:
            return codecs.lookup(name).name
        except LookupError:
            pass
    return None


def _decode(data, ctype, is_html):
    cs = _charset(data, ctype, is_html)
    if cs:
        return data.decode(cs, "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return data.decode("cp950")       # 台灣的舊網站常是 Big5
        except UnicodeDecodeError:
            return data.decode("utf-8", "replace")


class _Text(HTMLParser):
    """把網頁變成純文字：丟掉 script／style 這類，選單、頁尾、側欄另外記，最後挑內容最像正文的那份。"""
    HIDE = {"script", "style", "noscript", "template", "svg", "iframe", "object", "embed", "canvas", "select", "math"}
    NOISE = {"nav", "footer", "aside"}
    MAIN = {"main", "article"}
    BLOCK = {"p", "div", "br", "li", "ul", "ol", "tr", "table", "section", "article", "main", "header", "footer", "blockquote",
             "pre", "dd", "dt", "dl", "hr", "figcaption", "figure", "form", "fieldset", "address", "details", "summary", "nav", "aside"}
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr", "param"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hide = self.noise = self.main = self.pre = 0
        self.in_title = self.in_head = self.got_title = False
        self.title, self.all, self.clean, self.body = [], [], [], []

    def _emit(self, s):
        self.all.append(s)
        if not self.noise:
            self.clean.append(s)
            if self.main:
                self.body.append(s)

    def handle_starttag(self, tag, attrs):
        if tag == "title" and not self.got_title:     # 只認第一個 <title>（svg 裡也有 title）
            self.in_title = True
        if tag in ("head", "body"):                    # </head> 可以省略：看到 <body> 就算 head 結束
            self.in_head = tag == "head"
        if tag in self.VOID:
            if tag in ("br", "hr") and not self.hide:
                self._emit("\n")
            return
        if tag in self.HIDE:
            self.hide += 1
        if self.hide:
            return
        if tag in self.NOISE:
            self.noise += 1
        if tag in self.MAIN:
            self.main += 1
        if tag == "pre":
            self.pre += 1
        if re.match(r"^h[1-6]$", tag):
            self._emit("\n\n" + "#" * int(tag[1]) + " ")
        elif tag in self.BLOCK:
            self._emit("\n")
        elif tag in ("td", "th"):
            self._emit(" ")

    def handle_endtag(self, tag):
        if tag == "title" and self.in_title:
            self.in_title, self.got_title = False, True
        if tag == "head":
            self.in_head = False
        if tag in self.VOID:
            return
        if tag in self.HIDE:
            self.hide = max(0, self.hide - 1)
            return
        if self.hide:
            return
        if tag in self.BLOCK or re.match(r"^h[1-6]$", tag):
            self._emit("\n")
        if tag in self.NOISE:
            self.noise = max(0, self.noise - 1)
        if tag in self.MAIN:
            self.main = max(0, self.main - 1)
        if tag == "pre":
            self.pre = max(0, self.pre - 1)

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
            return
        if self.hide or self.in_head:
            return
        self._emit(data if self.pre else re.sub(r"\s+", " ", data))


def _tidy(parts):
    lines = [re.sub(r"[ \t 　]+", " ", x).strip() for x in "".join(parts).split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _crude(src):
    src = re.sub(r"(?is)<(script|style|head)\b[^>]*>.*?</\1\s*>", " ", src)
    return _tidy([html.unescape(re.sub(r"(?s)<[^>]*>", " ", src))])


def html_text(src):
    """回傳 (標題, 正文)。有 <main>／<article> 而且夠長就只用它；否則去掉選單、頁尾；太短再退回整頁。"""
    p = _Text()
    try:
        p.feed(src)
        p.close()
    except Exception:          # HTMLParser 很寬容，真的壞到讀不了就退回粗略的去標籤
        return "", _crude(src)
    title = re.sub(r"\s+", " ", "".join(p.title)).strip()
    body, clean = _tidy(p.body), _tidy(p.clean)
    if len(body) >= 500:
        return title, body
    best = clean if len(clean) >= 200 else _tidy(p.all)
    if len(best) < 200:                # 沒關好的 <svg>、<select> 會把後面整段吃掉：真的太短就用粗略去標籤的結果
        crude = _crude(src)
        if len(crude) > 2 * len(best):
            best = crude
    return title, best


def to_text(data, ctype, max_text=MAX_TEXT, cut=False):
    media = ctype.split(";")[0].strip().lower()
    head = data[:1024].lstrip().lower()
    is_html = media in HTML_TYPES or (not media and (head.startswith(b"<!doctype html") or head.startswith(b"<html")))
    if not is_html and not media.startswith(TEXT_TYPES) and not media.endswith(("+json", "+xml")):
        raise WebError("這個網址不是網頁或文字（%s），讀不了" % (media or "不明類型"), 415)
    src = _decode(data, ctype, is_html)
    title, text = html_text(src) if is_html else ("", _tidy([src]))
    if len(text) > max_text:
        text, cut = text[:max_text], True
    return {"title": title[:300], "text": text, "truncated": cut}
