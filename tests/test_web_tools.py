"""網路搜尋與讀網頁：SearXNG 結果格式、網頁轉文字、轉址、SSRF 防護（本機、私有網段、IPv6、file://、其他埠、
轉址到內網）、API 權限與頻率限制、不會把使用者的登入標頭往外送。不連網：SearXNG 和網頁都是測試裡的假伺服器。

    python -m unittest discover -s ai-server-kit/tests -p "test_web_tools.py" -v
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "app"))
sys.path.insert(0, HERE)

import fake_ollama  # noqa: E402
import server  # noqa: E402
import webtools  # noqa: E402

TOKEN = "test-token-web-0123456789"
ARTICLE = "台積電今天公布十月營收，比去年同期成長三成。" * 30
PAGE = ("<!doctype html><html><head><title>測試新聞 | 範例</title><style>.x{color:red}</style>"
        "<script>window.secret = 'SCRIPT_TEXT';</script></head><body>"
        "<nav><a href='/'>首頁</a> NAV_TEXT</nav><article><h1>十月營收</h1><p>%s</p>"
        "<p>第二段&amp;結尾</p></article><footer>FOOTER_TEXT</footer></body></html>") % ARTICLE


class Fake:
    seen = []          # 假伺服器收到的 (路徑, 標頭, 查詢參數)
    searx_status = 200


class FakeWeb(BaseHTTPRequestHandler):
    """假的 SearXNG（/search）＋假網頁。"""
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="text/html; charset=utf-8", extra=None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        q = urllib.parse.parse_qs(u.query)
        Fake.seen.append((u.path, dict(self.headers), {k: v[0] for k, v in q.items()}))
        if u.path == "/search":
            if Fake.searx_status != 200:
                return self.send(Fake.searx_status, "forbidden", "text/plain")
            results = [{"title": "結果 %d <b>粗體</b>" % i, "url": "https://example.com/%d" % i, "content": "摘要 %d &amp; 更多" % i}
                       for i in range(8)]
            results.insert(1, {"title": "壞的", "url": "javascript:alert(1)", "content": "x"})
            results.insert(2, dict(results[0]))      # 重複的網址
            return self.send(200, json.dumps({"query": q.get("q", [""])[0], "results": results}), "application/json")
        if u.path == "/page":
            return self.send(200, PAGE)
        if u.path == "/plain":
            return self.send(200, "第一行\n\n\n\n第二行   有空白", "text/plain; charset=utf-8")
        if u.path == "/big5":
            return self.send(200, ("<html><body><p>%s</p></body></html>" % ("繁體中文網頁" * 50)).encode("cp950"), "text/html; charset=big5")
        if u.path == "/slow":           # 標頭很快，內容一個位元組一個位元組慢慢送（slowloris）
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", "1000")
            self.end_headers()
            try:
                for _ in range(100):
                    self.wfile.write(b"a")
                    self.wfile.flush()
                    time.sleep(0.2)
            except OSError:
                pass
            return
        if u.path == "/stall":          # 連標頭都不送
            time.sleep(6)
            return
        if u.path == "/image":
            return self.send(200, b"\x89PNG....", "image/png")
        if u.path == "/huge":
            return self.send(200, "<html><body><p>%s</p></body></html>" % ("很長" * 200000))
        redirects = {"/go-ok": "/page", "/go-private": "http://10.10.10.1/admin", "/go-lan": "http://192.168.1.50:80/",
                     "/go-file": "file:///etc/passwd", "/go-port": "http://127.0.0.1:8080/", "/loop": "/loop"}
        if u.path in redirects:
            return self.send(302, "", "text/plain", {"Location": redirects[u.path]})
        self.send(404, "not found", "text/plain")


def serve_fake():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeWeb)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class LocalPageMixin:
    """讀網頁只准公開網路的 80／443 埠；測試的假網頁在 127.0.0.1 的隨機埠，所以只對這一個位址、這一個埠放行。"""

    def allow_test_server(self):
        real = webtools.addr_ok
        port = self.web.server_address[1]
        return mock.patch.multiple(webtools, ALLOWED_PORTS=(None, 80, 443, port),
                                   addr_ok=lambda ip: ip == "127.0.0.1" or real(ip))


class SearchTest(unittest.TestCase, LocalPageMixin):
    @classmethod
    def setUpClass(cls):
        cls.web = serve_fake()
        cls.searx = "http://127.0.0.1:%d" % cls.web.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.web.shutdown()

    def setUp(self):
        Fake.seen.clear()
        Fake.searx_status = 200

    def test_search_shape(self):
        out = webtools.search(self.searx, "台積電  營收")
        self.assertEqual(len(out), webtools.MAX_RESULTS)
        self.assertEqual(set(out[0]), {"title", "url", "snippet"})
        self.assertEqual(out[0], {"title": "結果 0 粗體", "url": "https://example.com/0", "snippet": "摘要 0 & 更多"})
        urls = [r["url"] for r in out]
        self.assertEqual(len(urls), len(set(urls)))                          # 重複的拿掉
        self.assertTrue(all(u.startswith("https://") for u in urls))         # javascript: 拿掉
        path, headers, params = Fake.seen[-1]
        self.assertEqual((path, params), ("/search", {"q": "台積電 營收", "format": "json", "language": "zh-TW"}))
        self.assertNotIn("Authorization", headers)

    def test_search_params_and_errors(self):
        webtools.search(self.searx + "/", "測試")
        self.assertEqual(Fake.seen[-1][0], "/search")                         # 結尾多一個 / 也可以
        self.assertEqual(len(webtools.search(self.searx, "測試", n=3)), 3)
        for bad in ("", "   ", "字" * 400):
            with self.assertRaises(webtools.WebError):
                webtools.search(self.searx, bad)
        Fake.searx_status = 403
        with self.assertRaises(webtools.WebError) as ctx:
            webtools.search(self.searx, "測試")
        self.assertIn("settings.yml", str(ctx.exception))
        with self.assertRaises(webtools.WebError) as ctx:
            webtools.search("http://127.0.0.1:9", "測試")                     # 沒有在跑的 SearXNG
        self.assertIn("SearXNG", str(ctx.exception))


class FetchTest(unittest.TestCase, LocalPageMixin):
    @classmethod
    def setUpClass(cls):
        cls.web = serve_fake()
        cls.base = "http://127.0.0.1:%d" % cls.web.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.web.shutdown()

    def test_html_to_readable_text(self):
        with self.allow_test_server():
            r = webtools.fetch(self.base + "/page")
        self.assertEqual(r["title"], "測試新聞 | 範例")
        self.assertIn("# 十月營收", r["text"])
        self.assertIn("台積電今天公布十月營收", r["text"])
        self.assertIn("第二段&結尾", r["text"])
        for junk in ("SCRIPT_TEXT", "color:red", "NAV_TEXT", "FOOTER_TEXT"):
            self.assertNotIn(junk, r["text"])
        self.assertFalse(r["truncated"])
        self.assertEqual(r["url"], self.base + "/page")

    def test_plain_big5_huge_and_types(self):
        with self.allow_test_server():
            self.assertEqual(webtools.fetch(self.base + "/plain")["text"], "第一行\n\n第二行 有空白")
            self.assertIn("繁體中文網頁", webtools.fetch(self.base + "/big5")["text"])
            r = webtools.fetch(self.base + "/huge")
            self.assertTrue(r["truncated"])
            self.assertEqual(len(r["text"]), webtools.MAX_TEXT)
            with self.assertRaises(webtools.WebError) as ctx:
                webtools.fetch(self.base + "/image")
            self.assertEqual(ctx.exception.code, 415)
            with self.assertRaises(webtools.WebError):
                webtools.fetch(self.base + "/nope")                           # 404

    def test_redirects_are_rechecked(self):
        with self.allow_test_server():
            self.assertEqual(webtools.fetch(self.base + "/go-ok")["url"], self.base + "/page")
            for path in ("/go-private", "/go-lan", "/go-file", "/go-port"):
                with self.assertRaises(webtools.WebError, msg=path) as ctx:
                    webtools.fetch(self.base + path)
                self.assertEqual(ctx.exception.code, 400, (path, str(ctx.exception)))     # 被規則擋下，不是連不到
            with self.assertRaises(webtools.WebError) as ctx:
                webtools.fetch(self.base + "/loop")
            self.assertIn("轉址太多次", str(ctx.exception))
        hits = [p for p, _, _ in Fake.seen if p == "/loop"]
        self.assertEqual(len(hits), webtools.MAX_REDIRECTS + 1)               # 最多跟 3 次轉址

    def test_ssrf_rejected_without_connecting(self):
        bad = ["http://127.0.0.1/", "http://localhost/", "http://LOCALHOST./admin", "http://foo.localhost/",
               "http://10.10.10.1/", "http://192.168.1.50/", "http://192.168.1.50:80/", "http://172.16.0.5/",
               "http://[::1]/", "http://[::ffff:127.0.0.1]/", "http://[fe80::1]/", "http://[fc00::1]/",
               "http://169.254.169.254/latest/meta-data/", "http://100.100.100.100/", "http://0.0.0.0/", "http://224.0.0.1/",
               "file:///etc/passwd", "ftp://example.com/", "javascript:alert(1)", "gopher://example.com/",
               "http://example.com:8080/", "https://example.com:8443/", "http://example.com:0/",
               "http://user:pw@example.com/", "http://@example.com/", "http://nas/", "http://printer.local/",
               "http://exa mple.com/", "http://example.com/\r\nX: y", "", "x" * 3000, None, 123]
        with mock.patch("socket.create_connection", side_effect=AssertionError("不該連線")) as conn:
            for url in bad:
                with self.assertRaises(webtools.WebError, msg=repr(url)[:60]):
                    webtools.fetch(url)
            conn.assert_not_called()

    def test_addr_ok(self):
        for ip in ("8.8.8.8", "1.1.1.1", "2606:4700:4700::1111"):
            self.assertTrue(webtools.addr_ok(ip), ip)
        for ip in ("127.0.0.1", "127.1.2.3", "10.10.10.1", "192.168.1.1", "172.31.255.255", "100.64.0.1", "169.254.1.1",
                   "0.0.0.0", "255.255.255.255", "224.0.0.251", "240.0.0.1", "::", "::1", "::ffff:10.0.0.1", "fe80::1%3",
                   "fd12:3456::1", "fec0::1", "ff02::1", "2002:c0a8:0101::1", "64:ff9b::7f00:1", "2001:db8::1", "not-an-ip"):
            self.assertFalse(webtools.addr_ok(ip), ip)

    def test_dns_answer_with_private_address_rejected(self):
        """DNS 把公開的名字解到內網（DNS rebinding）也要擋：任何一個位址不是公開的就不連。"""
        fake = [(2, 1, 6, "", ("93.184.216.34", 80)), (2, 1, 6, "", ("192.168.1.50", 80))]
        with mock.patch("socket.getaddrinfo", return_value=fake), \
                mock.patch("socket.create_connection", side_effect=AssertionError("不該連線")):
            with self.assertRaises(webtools.WebError) as ctx:
                webtools.fetch("http://rebind.example.com/")
        self.assertEqual(str(ctx.exception), webtools.BLOCKED)                # 不寫解析出來的內網 IP
        with mock.patch("socket.getaddrinfo", side_effect=OSError("NXDOMAIN")):
            with self.assertRaises(webtools.WebError) as nx:
                webtools.fetch("http://no-such-host.example.com/")
        self.assertEqual((str(nx.exception), nx.exception.code), (webtools.BLOCKED, ctx.exception.code))   # 查不到跟被擋分不出來

    def test_slow_server_is_cut_at_deadline(self):
        """伺服器慢慢送（每個位元組都在逾時內）也不能卡住超過時限。"""
        with self.allow_test_server():
            t0 = time.monotonic()
            r = webtools.fetch(self.base + "/slow", timeout=1.5)
            self.assertLess(time.monotonic() - t0, 4)
            self.assertTrue(r["truncated"])
            self.assertTrue(r["text"].startswith("a"))
            t0 = time.monotonic()
            with self.assertRaises(webtools.WebError) as ctx:
                webtools.fetch(self.base + "/stall", timeout=1.5)
            self.assertLess(time.monotonic() - t0, 4)
            self.assertEqual(ctx.exception.code, 504)


class ToolsApiTest(unittest.TestCase, LocalPageMixin):
    @classmethod
    def setUpClass(cls):
        cls.web = serve_fake()
        cls.base = "http://127.0.0.1:%d" % cls.web.server_address[1]
        cls.ol = fake_ollama.serve()
        cls.tmp = tempfile.mkdtemp(prefix="aisk-web-")
        cfg = {"host": "127.0.0.1", "port": 0, "token": TOKEN, "terminal": False, "data_dir": cls.tmp,
               "ollama": "http://127.0.0.1:%d" % cls.ol.server_address[1], "searxng": cls.base}
        cls.srv = server.make_server(cfg)
        cls.panel = "http://127.0.0.1:%d" % cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.app = server.Handler.app
        cls.app.users.create("amy", "amy-password-1", role="user", status="active", verified=True)
        cls.amy = cls.app.users.issue("amy")

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.ol.shutdown()
        cls.web.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        server.Handler.app = self.app
        self.app.cfg["searxng"] = self.base
        self.app.guard.hits.clear()
        Fake.seen.clear()

    def req(self, path, body=None, token=None):
        token = self.amy if token is None else token
        h = {"Authorization": "Bearer " + token} if token else {}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        r = urllib.request.Request(self.panel + path, data=data, headers=h)
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_info_and_search(self):
        self.assertEqual(self.req("/api/tools/info")[1]["web"], True)
        code, r = self.req("/api/tools/web_search", {"q": "台積電"})
        self.assertEqual(code, 200, r)
        self.assertEqual((r["q"], len(r["results"])), ("台積電", webtools.MAX_RESULTS))
        self.assertNotIn("Authorization", Fake.seen[-1][1])                   # 使用者的登入標頭不會往外送
        self.assertEqual(self.req("/api/tools/web_search", {"q": ""})[0], 400)
        self.assertEqual(self.req("/api/tools/web_search", {"q": "x"}, token="")[0], 401)

    def test_fetch_through_api(self):
        with self.allow_test_server():
            code, r = self.req("/api/tools/fetch", {"url": self.base + "/page"})
        self.assertEqual(code, 200, r)
        self.assertIn("台積電今天公布十月營收", r["text"])
        path, headers, _ = Fake.seen[-1]
        self.assertEqual(path, "/page")
        self.assertFalse({k.lower() for k in headers} & {"authorization", "cookie"}, headers)
        for url in ("http://127.0.0.1:%d/page" % self.web.server_address[1], "http://10.10.10.1/", "http://[::1]/", "file:///c:/windows/win.ini"):
            code, r = self.req("/api/tools/fetch", {"url": url})
            self.assertEqual(code, 400, (url, r))
            self.assertIn("error", r)

    def test_feature_off_without_searxng(self):
        self.app.cfg["searxng"] = ""
        self.assertEqual(self.req("/api/tools/info")[1]["web"], False)
        self.assertEqual(self.req("/api/tools/web_search", {"q": "x"})[0], 403)
        self.assertEqual(self.req("/api/tools/fetch", {"url": "https://example.com/"})[0], 403)

    def test_rate_limited(self):
        codes = [self.req("/api/tools/fetch", {"url": "http://10.10.10.1/"})[0] for _ in range(31)]
        self.assertEqual(codes[:30], [400] * 30)
        self.assertEqual(codes[30], 429)


if __name__ == "__main__":
    unittest.main()
