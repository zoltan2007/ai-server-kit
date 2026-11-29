"""知識庫：切段、上傳／列出／刪除、權限（我的／共用）、總量上限、搜尋排名、嵌入模型沒下載的錯誤、API（NDJSON 進度）。
用假 Ollama 的 /api/embed（字的雜湊向量），不用顯示卡、不用網路。

    python -m unittest discover -s ai-server-kit/tests -p "test_kb.py" -v
"""
import array
import json
import math
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "app"))
sys.path.insert(0, HERE)

import fake_ollama  # noqa: E402
import kb  # noqa: E402
import ollama_api  # noqa: E402
import server  # noqa: E402
import users_api  # noqa: E402

TOKEN = "test-token-kb-0123456789"
COFFEE = "咖啡機保養：每天下班前把咖啡機的蒸氣管擦乾淨，每週用除垢劑清一次咖啡機水箱。咖啡豆放在密封罐，磨豆機每月清理。\n\n"
LEAVE = "特休假規定：員工到職滿半年有三天特休假。特休假要在三天前提出申請，主管核准後才算數；特休假沒休完可以換成薪資。\n\n"
TRAVEL = "出差報帳：高鐵票、計程車收據要在回來一週內交給會計，住宿每晚上限三千元，超過要附說明。\n\n"
HANDBOOK = COFFEE * 12 + TRAVEL * 12 + LEAVE * 12 + COFFEE * 6


class ChunkTest(unittest.TestCase):
    def test_chunks_cover_text_with_small_overlap(self):
        spans = kb.chunk(HANDBOOK)
        self.assertGreater(len(spans), 3)
        self.assertEqual(spans[0][0], 0)
        self.assertEqual(spans[-1][1], len(HANDBOOK.rstrip()))
        for (s1, e1), (s2, e2) in zip(spans, spans[1:]):
            self.assertLessEqual(e1 - s1, kb.CHUNK)
            self.assertGreater(s2, s1)
            self.assertLessEqual(e1 - s2, kb.OVERLAP)            # 重疊不超過 100 字
            self.assertLessEqual(s2, e1 + 2)                     # 中間沒有漏掉內容（最多跳過換行）
        # 有段落換行就在段落切：每段結尾都是一個段落的結尾
        self.assertTrue(all(HANDBOOK[e - 1] == "。" for _, e in spans), [HANDBOOK[e - 5:e] for _, e in spans])

    def test_no_breaks_and_tiny_text(self):
        spans = kb.chunk("a" * 2500)
        self.assertEqual([e - s for s, e in spans], [800, 800, 800, 400])
        self.assertEqual(kb.chunk("短短一句"), [(0, 4)])
        self.assertEqual(kb.chunk("   \n\n  "), [])


class KbStoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ol_srv = fake_ollama.serve()
        cls.ol = ollama_api.Ollama("http://127.0.0.1:%d" % cls.ol_srv.server_address[1])

    @classmethod
    def tearDownClass(cls):
        cls.ol_srv.shutdown()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aisk-kb-")
        self.st = kb.KnowledgeBase(self.tmp, self.ol)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_add_list_delete_and_scopes(self):
        d = self.st.add("amy", "me", "員工手冊.txt", HANDBOOK)
        self.assertEqual((d["scope"], d["name"], d["replaced"]), ("me", "員工手冊.txt", False))
        self.assertEqual(d["chunks"], len(kb.chunk(HANDBOOK)))
        self.assertTrue(d["id"].startswith("me:"))
        with self.assertRaises(kb.KbError):
            self.st.add("amy", "shared", "共用.txt", TRAVEL, is_admin=False)      # 共用的只有管理員能放
        s = self.st.add("admin", "shared", "公司規章.md", TRAVEL * 3, is_admin=True)
        self.assertEqual({r["id"] for r in self.st.list("amy")}, {d["id"], s["id"]})
        self.assertEqual([r["id"] for r in self.st.list("bob")], [s["id"]])        # 別人看不到 amy 的
        self.assertEqual(self.st.count("amy"), 2)
        with self.assertRaises(kb.KbError):
            self.st.delete("amy", s["id"])                                           # 一般帳號不能刪共用的
        with self.assertRaises(kb.KbError):
            self.st.delete("bob", d["id"])                                           # bob 的範圍裡沒有這份
        # 同名再放一次＝取代
        d2 = self.st.add("amy", "me", "員工手冊.txt", LEAVE * 2)
        self.assertTrue(d2["replaced"])
        mine = [r for r in self.st.list("amy") if r["scope"] == "me"]
        self.assertEqual([r["id"] for r in mine], [d2["id"]])
        self.assertTrue(self.st.delete("amy", d2["id"]))
        self.assertTrue(self.st.delete("admin", s["id"], is_admin=True))
        self.assertEqual(self.st.list("amy"), [])
        self.assertEqual(os.listdir(os.path.join(self.tmp, "kb", "users", "amy")), [])    # .txt／.vec／.json 都刪了
        for bad in ("me:../x", "me:ZZZZZZZZZZZZ", "other:0123456789ab", "", None):
            with self.assertRaises(kb.KbError):
                self.st.delete("amy", bad)

    def test_search_ranks_relevant_chunk_first(self):
        self.st.add("amy", "me", "員工手冊.txt", HANDBOOK)
        self.st.add("admin", "shared", "咖啡.txt", COFFEE * 3, is_admin=True)
        self.st.add("bob", "me", "bob 的秘密.txt", LEAVE * 3)                         # bob 的文件 amy 查不到
        r = self.st.search("amy", "特休假要提前幾天申請？")
        self.assertEqual(r["docs"], 2)
        top = r["results"][0]
        self.assertEqual(top["doc"], "員工手冊.txt")
        self.assertIn("特休假", top["text"])
        self.assertLessEqual(len(r["results"]), kb.TOP_K)
        self.assertNotIn("bob 的秘密.txt", [x["doc"] for x in r["results"]])
        scores = [x["score"] for x in r["results"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        r = self.st.search("amy", "咖啡機的蒸氣管怎麼清")
        self.assertIn("咖啡", r["results"][0]["text"])
        with self.assertRaises(kb.KbError):
            self.st.search("amy", "   ")
        before = fake_ollama.S.embed_calls
        empty = kb.KnowledgeBase(os.path.join(self.tmp, "empty"), self.ol)
        self.assertEqual(empty.search("amy", "特休"), {"results": [], "docs": 0, "stale": 0})
        self.assertEqual(fake_ollama.S.embed_calls, before)                          # 沒有文件就不算向量，直接回空的

    def test_vectors_are_normalised_and_batched(self):
        before = fake_ollama.S.embed_calls
        d = self.st.add("amy", "me", "長文件.txt", HANDBOOK * 5)
        self.assertEqual(fake_ollama.S.embed_calls - before, math.ceil(d["chunks"] / kb.BATCH))
        hexid = d["id"].split(":")[1]
        arr = array.array("f")
        with open(os.path.join(self.tmp, "kb", "users", "amy", hexid + ".vec"), "rb") as f:
            arr.frombytes(f.read())
        dim = fake_ollama.EMBED_DIM
        self.assertEqual(len(arr), d["chunks"] * dim)
        for i in range(d["chunks"]):
            self.assertAlmostEqual(math.sqrt(sum(x * x for x in arr[i * dim:(i + 1) * dim])), 1.0, places=4)
        with open(os.path.join(self.tmp, "kb", "users", "amy", hexid + ".txt"), "rb") as f:
            self.assertEqual(f.read().decode("utf-8"), HANDBOOK * 5)                  # 換行沒有被改成 \r\n

    def test_validation_and_quota(self):
        for bad in ("", "nul.txt", "CON", "a/b.txt", "..\\x.txt", "a:b", ".hidden", "x" * 200, "結尾是點."):
            with self.assertRaises(kb.KbError, msg=bad):
                self.st.add("amy", "me", bad, "內容")
        for bad in ("", "   \n ", None):
            with self.assertRaises(kb.KbError):
                self.st.add("amy", "me", "空的.txt", bad)
        with self.assertRaises(kb.KbError):
            self.st.add("amy", "me", "太大.txt", "字" * (kb.MAX_TEXT // 3 + 10))       # 超過 2 MB（UTF-8）
        with self.assertRaises(kb.KbError):
            self.st.add("a b", "me", "x.txt", "內容")                                  # 帳號名稱不對
        vec = fake_ollama.EMBED_DIM * 4                                                # 一段的向量占幾個位元組
        old = kb.MAX_USER_BYTES, kb.MAX_DOCS_USER
        kb.MAX_USER_BYTES, kb.MAX_DOCS_USER = 1500, 2
        try:
            a = self.st.add("amy", "me", "a.txt", "甲" * 200)                          # 文字 600 位元組＋向量
            self.assertEqual(a["disk"], 600 + vec)
            self.assertEqual(self.st.used("amy"), 600 + vec)                           # 用量算文字＋向量
            with self.assertRaises(kb.KbError) as ctx:
                self.st.add("amy", "me", "b.txt", "乙" * 200)                          # 兩份 2×(600＋向量) 超過
            self.assertIn("MB", str(ctx.exception))
            self.st.add("amy", "me", "a.txt", "甲" * 300)                              # 取代自己不算兩份
            self.st.add("amy", "me", "c.txt", "丙" * 10)
            with self.assertRaises(kb.KbError):
                self.st.add("amy", "me", "d.txt", "丁")                                # 份數上限
        finally:
            kb.MAX_USER_BYTES, kb.MAX_DOCS_USER = old

    def test_embed_model_missing_or_wrong(self):
        st = kb.KnowledgeBase(self.tmp, self.ol, "nomic-embed-text:latest")
        with self.assertRaises(kb.KbError) as ctx:
            st.add("amy", "me", "x.txt", "內容")
        msg = str(ctx.exception)
        self.assertIn("nomic-embed-text:latest", msg)
        self.assertIn("下載", msg)
        self.assertEqual(st.list("amy"), [])                                           # 失敗就什麼都不存
        st = kb.KnowledgeBase(self.tmp, self.ol, "qwen3.5:4b")                          # 聊天模型不能算向量
        with self.assertRaises(kb.KbError) as ctx:
            st.add("amy", "me", "x.txt", "內容")
        self.assertIn("不是嵌入模型", str(ctx.exception))
        self.assertEqual(kb.KnowledgeBase(self.tmp, self.ol).model, kb.DEFAULT_MODEL)

    def test_model_change_marks_docs_stale(self):
        self.st.add("amy", "me", "員工手冊.txt", HANDBOOK)
        fake_ollama.S.embed_models.add("other-embed:1b")
        try:
            st2 = kb.KnowledgeBase(self.tmp, self.ol, "other-embed:1b")
            self.assertTrue(st2.list("amy")[0]["stale"])
            self.assertEqual(st2.count("amy"), 0)
            r = st2.search("amy", "特休")
            self.assertEqual((r["results"], r["stale"]), ([], 1))
        finally:
            fake_ollama.S.embed_models.discard("other-embed:1b")

    def test_purge_user(self):
        self.st.add("amy", "me", "x.txt", "內容")
        self.st.purge_user("amy")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "kb", "users", "amy")))
        self.st.purge_user("../..")                 # 名稱不對就什麼都不做
        self.assertTrue(os.path.isdir(self.tmp))


class KbApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ol = fake_ollama.serve()
        cls.tmp = tempfile.mkdtemp(prefix="aisk-kbapi-")
        cfg = {"host": "127.0.0.1", "port": 0, "token": TOKEN, "terminal": False, "data_dir": cls.tmp,
               "ollama": "http://127.0.0.1:%d" % cls.ol.server_address[1]}
        cls.srv = server.make_server(cfg)
        cls.base = "http://127.0.0.1:%d" % cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.app = server.Handler.app
        for name in ("amy", "bob"):
            cls.app.users.create(name, name + "-password-1", role="user", status="active", verified=True)
        cls.amy, cls.bob = cls.app.users.issue("amy"), cls.app.users.issue("bob")

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.ol.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        server.Handler.app = self.app
        self.app.guard.hits.clear()

    def req(self, path, body=None, token=TOKEN):
        h = {"Authorization": "Bearer " + token} if token else {}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        r = urllib.request.Request(self.base + path, data=data, headers=h)
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                raw = resp.read()
                ctype = resp.headers.get_content_type()
                if ctype == "application/x-ndjson":
                    return resp.status, [json.loads(x) for x in raw.decode("utf-8").splitlines() if x.strip()]
                return resp.status, json.loads(raw)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def upload(self, name, text, scope="me", token=TOKEN):
        return self.req("/api/kb/upload", {"scope": scope, "name": name, "text": text}, token)

    def test_upload_streams_progress_then_doc(self):
        code, evs = self.upload("員工手冊.txt", HANDBOOK * 3, token=self.amy)
        self.assertEqual(code, 200, evs)
        self.assertTrue(all(e["t"] == "p" for e in evs[:-1]) and len(evs) >= 2, evs)
        self.assertEqual(evs[-2]["done"], evs[-2]["total"])
        self.assertEqual(evs[-1]["t"], "end")
        doc = evs[-1]["doc"]
        code, r = self.req("/api/kb", token=self.amy)
        self.assertEqual([d["id"] for d in r["docs"]], [doc["id"]])
        self.assertEqual((r["admin"], r["model"]), (False, kb.DEFAULT_MODEL))
        self.assertEqual(r["used"], len((HANDBOOK * 3).encode("utf-8")) + doc["chunks"] * fake_ollama.EMBED_DIM * 4)
        self.assertEqual(self.req("/api/tools/info", token=self.amy)[1], {"web": False, "kb": {"docs": 1, "model": kb.DEFAULT_MODEL}})
        self.assertEqual(self.req("/api/tools/info", token=self.bob)[1]["kb"]["docs"], 0)
        code, r = self.req("/api/kb/search", {"q": "特休假怎麼申請"}, token=self.amy)
        self.assertEqual(code, 200, r)
        self.assertEqual(r["results"][0]["doc"], "員工手冊.txt")
        self.assertIn("特休假", r["results"][0]["text"])
        self.assertEqual(self.req("/api/kb/search", {"q": "特休假怎麼申請"}, token=self.bob)[1]["results"], [])
        self.assertEqual(self.req("/api/kb/delete", {"id": doc["id"]}, token=self.bob)[0], 400)
        self.assertEqual(self.req("/api/kb/delete", {"id": doc["id"]}, token=self.amy), (200, {"ok": True}))

    def test_shared_permissions(self):
        code, r = self.upload("共用.txt", TRAVEL, scope="shared", token=self.amy)
        self.assertEqual(code, 400)
        self.assertIn("管理員", r["error"])
        code, evs = self.upload("共用規章.txt", TRAVEL, scope="shared")       # 管理員（登入碼）
        self.assertEqual((code, evs[-1]["t"]), (200, "end"), evs)
        sid = evs[-1]["doc"]["id"]
        self.assertIn(sid, [d["id"] for d in self.req("/api/kb", token=self.bob)[1]["docs"]])
        self.assertEqual(self.req("/api/kb/search", {"q": "出差住宿上限"}, token=self.bob)[1]["results"][0]["doc"], "共用規章.txt")
        self.assertEqual(self.req("/api/kb/delete", {"id": sid}, token=self.amy)[0], 400)
        self.assertEqual(self.req("/api/kb/delete", {"id": sid})[1], {"ok": True})

    def test_errors_are_plain_json(self):
        old = self.app.kb.model
        self.app.kb.model = "bge-m3:latest"
        try:
            code, r = self.upload("x.txt", "內容", token=self.amy)
            self.assertEqual(code, 400)
            self.assertIn("bge-m3:latest", r["error"])
        finally:
            self.app.kb.model = old
        self.assertEqual(self.upload("nul", "內容", token=self.amy)[0], 400)
        self.assertEqual(self.upload("x.txt", "", token=self.amy)[0], 400)
        self.assertEqual(self.req("/api/kb/search", {"q": ""}, token=self.amy)[0], 400)
        self.assertEqual(self.req("/api/kb", token="")[0], 401)

    def test_delete_account_purges_kb(self):
        self.app.users.create("carl", "carl-password-1", role="user", status="active", verified=True)
        carl = self.app.users.issue("carl")
        self.assertEqual(self.upload("x.txt", "內容", token=carl)[0], 200)
        users_api.delete_account(self.app, "carl")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "kb", "users", "carl")))


if __name__ == "__main__":
    unittest.main()
