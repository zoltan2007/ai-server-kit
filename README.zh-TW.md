<div align="center">

# AI 主機一鍵包（AI Server Kit）

**一鍵把任何一台電腦變成自己的 AI 主機。**

裝好 [Ollama](https://ollama.com)、挑選或匯入開源模型，再給你一個乾淨、手機優先的網頁面板：看機器狀態、管理模型、跟模型對話、開終端機——用手機或另一台電腦就能操作。

[![授權 MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.8%2B-blue.svg)
![平台](https://img.shields.io/badge/platform-Windows%20%7C%20Linux-lightgrey.svg)
![相依套件](https://img.shields.io/badge/相依套件-無（純標準函式庫）-brightgreen.svg)

[English](README.md) · 繁體中文

<img src="docs/screenshots/status.jpg" alt="AI 主機面板" width="760">

</div>

---

## 這是什麼？

AI 主機一鍵包是一個安裝檔，把一台電腦變成**私有、自架的 AI 主機**。未來每個人、每間公司都會有自己的 AI 機器；這個專案讓你現在就用自己手上的硬體做到。

- **一個安裝檔** — Windows（`安裝.bat` / `install.ps1`）或 Linux（`install.sh`）。裝 Ollama（版本可指定）、設定面板、開機自動啟動。
- **一個網頁面板** — 後端純 Python 標準函式庫、前端純 JavaScript。不用 Node、不用 pip、不用編譯，離線也能跑。手機優先，有淺／深色主題。
- **預設只在本機** — 綁 `127.0.0.1`、要登入碼。除非你主動要，否則東西不會離開這台機器。

## 功能

| | |
|---|---|
| 📊 **即時狀態** | CPU、記憶體、每張顯示卡（使用率、顯示卡記憶體、溫度、功耗、風扇）、磁碟、Ollama 載入了哪些模型（放不放得進顯示卡）、哪些程式在用顯示卡。 |
| 🔎 **搜尋全網開源模型** | 一個搜尋框同時查 **Ollama 官方庫**和 **Hugging Face 的 GGUF 模型**。每個大小都標「這台顯示卡放不放得下」；HF 結果可展開選量化版本。 |
| 📥 **匯入自己的模型** | 本機 `.gguf`、切片 GGUF、或 safetensors 資料夾——也可以從手機直接上傳 `.gguf`。面板會先讀 GGUF 檔頭辨識這是什麼模型。 |
| 💬 **對話** | 跟任何已安裝的模型聊：思考模式、看圖、系統提示，還有選用的「附上主機狀態」讓模型能回答機器的問題。回答裡的程式碼可一鍵「送到終端機」。 |
| 🖥️ **終端機** | Windows 有 CMD／PowerShell、Linux 是 bash。記得目前資料夾，手機鎖螢幕、重新整理都不會斷，給別人用的機器可以關掉。 |
| 🔒 **同意優先的分享** | 選用、預設關閉：製作人可以收回使用者的「非公開」模型——但要先簽使用協議、勾選同意、再逐一確認。絕不自動、絕不背景偷傳。 |

## 介面

<div align="center">
<img src="docs/screenshots/models.jpg" alt="模型搜尋" width="380">
<img src="docs/screenshots/chat.jpg" alt="對話" width="380">
<br>
<img src="docs/screenshots/mobile.jpg" alt="手機版" width="220">
<img src="docs/screenshots/agreement.jpg" alt="使用協議" width="300">
</div>

## 快速開始

### Windows 10／11（或 Server 2019 以上）

1. 下載最新的 release 壓縮檔，解壓到那台電腦任意位置。
2. 雙擊 **`安裝.bat`**，照問題回答（按 Enter 用預設）：
   - Ollama 版本（Enter＝最新；打 `list` 看有哪些）
   - 要不要讓手機／其他電腦連進來
   - 要不要先下載一個模型（依顯示卡推薦三個）
3. 面板會自動打開，並顯示**登入碼**。

免問、可批次：

```powershell
.\install.ps1 -Quiet -OllamaVersion 0.40.13 -Models qwen3.5:9b -Lan -ModelsDir D:\ollama-models
```

### Linux（Ubuntu／Debian／Fedora／RHEL，要有 systemd）

```bash
sudo bash install.sh
```

選項跟 Windows 對應：`--ollama-version`、`--model`、`--lan`、`--models-dir`、`--port`、`--no-terminal`、`--user`、`--yes`、`--list-versions`。

**ComfyUI（生圖、影片、配音）**：Linux 安裝檔加 `--comfyui` 會一起裝 [ComfyUI](https://github.com/comfyanonymous/ComfyUI)（git 下載、獨立的 Python 虛擬環境、CUDA 12.8 版 PyTorch，約多 6–8 GB），做成 systemd 服務 `comfyui`，**只聽 127.0.0.1:8188**。`--comfyui-gpu 2` 讓它只用第 2 張顯示卡（例如把語言模型留給另外兩張），`--comfyui-ref <標籤>` 指定版本。解除安裝時 ComfyUI 的模型檔會搬到 `/opt/ai-server-kit-comfyui-models` 保留，重裝會放回去。Windows 版的安裝檔還不會裝 ComfyUI；自己裝好後在 `config.json` 加 `"comfyui": {"dir": "ComfyUI 資料夾"}` 就能用模型庫下載。

**管理員帳號（Linux）**：一步一步安裝時會問管理員的帳號和密碼（密碼打兩次、不會顯示），之後管理員就在一般的登入畫面輸入帳號密碼登入，登入碼只當備用。主機面板（`/`）也用同一組管理員帳號密碼，而且跟 Kiki 共用登入（登入其中一個，另一個也就登入了）；一般帳號會被請去 Kiki。之後要新建、或忘記密碼要重設：`sudo /opt/ai-server-kit/set-admin.sh`（會先停面板、問完再開）。加 `--yes` 安裝不會問。Windows 安裝檔還不會問：用登入碼進 Kiki 建，或在面板停止時執行 `python app\admin_cli.py --data <data_dir>`。

忘記登入碼？Windows：開始功能表 → AI 主機面板 → 顯示登入碼。Linux：`sudo /opt/ai-server-kit/show-token.sh`。

👉 **完整介紹、部署與使用教學：** **https://zoltan2007.github.io/ai-server-kit/**

### Kiki Cloude（`/studio/`）

像 Claude 程式介面的對話頁：左欄對話清單（今天／昨天／過去 7 天／更早、釘選、搜尋）、中間對話（串流、思考過程、Markdown、附圖）、右欄主機狀態（溫度、顯示記憶體、載入中的模型）。對話存在主機的 `data_dir/sessions/`，手機和電腦看到同一份。輸入 `/` 有快捷指令（`/新`、`/模型`、`/狀態`、`/釘選`、`/清除`、`/面板`）。模型下載、匯入、終端機仍在原本的面板（`/`）。

**帳號**：Kiki 用帳號密碼登入。訪客在登入頁「申請帳號」（帳號、密碼、給管理員的話），管理員在左下角「成員」核准／拒絕／停用／重設密碼；每個帳號的對話各自分開（`data_dir/sessions/<帳號>/`）。一般帳號只能對話、看狀態；下載模型、終端機、帳號管理都要管理員。管理員也用帳號密碼登入（Linux 安裝檔會建第一個，`set-admin.sh` 可重設）。安裝時的登入碼是備用的「主管理員」，用它登入 Kiki 而還沒有管理員帳號時會請你建一個（可跳過）。還沒有管理員帳號時，登入頁會直接要登入碼；有了之後，登入碼的入口收在登入頁的「忘記密碼」裡（一般使用者忘記密碼請找管理員重設）。密碼用 PBKDF2 加鹽存在 `data_dir/users.json`，登入憑證 30 天（`tokens.json`）。

**對話裡能做的事**

- **訊息操作**：每則訊息下面有複製、重新生成（最後一則回答）、編輯後重送（你自己的訊息；會重新產生之後的回答）。
- **在對話裡找字**：標題列的放大鏡或 `Ctrl+Shift+F`。其他快捷鍵按 `Ctrl+/` 看（`Ctrl+K` 搜尋清單、`Ctrl+Shift+O` 新對話、`Ctrl+B` 收側欄、`Esc` 停止生成、輸入框空的時候按 `↑` 編輯上一則）。
- **專案指示**：右欄「專案」分頁可以寫一段固定給 Kiki 的說明（最多 4000 字），每次提問都會附上。只給本機的 Kiki，你自己接的雲端 AI 收不到。
- **附加檔案**：迴紋針、拖拉或直接貼上。支援圖片（要選有「看圖」能力的模型；大圖會先縮到長邊 1568 像素）、文字／程式碼檔（UTF-8 或 Big5）、PDF。**PDF 是在你的瀏覽器裡抽文字，原檔不會上傳到主機**；存進對話的只有抽出來的文字。掃描檔（整頁是圖）和加密的 PDF 抽不出文字。貼上很長的文字會自動收成附件。
  - 圖片很占資源：Kiki 每一輪只會收到最近附的那批圖；要讓舊的圖一直留著，按那則訊息下面的圖釘。
  - 雲端夥伴預設只知道附了哪些檔案、看不到內容；要給它看，在「加入我的 AI」選單裡打開「也讀附件的文字」（每個專案各自設定）。
- **成品窗格**：回答裡的程式碼按「開啟」、整則回答按文件圖示、附件按小卡，都會開在右欄「成品」分頁，可以複製、下載。HTML、SVG、Markdown 可以預覽；**預覽不會執行任何 JavaScript，也不會載入外部資源**（HTML 放在鎖住的 sandbox 裡）。

**讓 Kiki 讀得完長文件**：Ollama 預設一次只讀大約 4096 個 token，超過的部分會被丟掉。內容長的時候頁面會自動要求較大的長度（8192／16384／32768，粗估）；想固定一個值（避免 Ollama 為了換長度重新載入模型），在 `config.json` 加 `"num_ctx": 32768`。長度越大越吃顯示記憶體。

**交接檔（自動壓縮）**：對話越長，本機模型越慢，也越容易忽略前面講過的重點。當 Kiki 要送的內容超過約 12,000 個 token（或模型上限的六成，取小的），會先請同一個模型寫一份交接檔：目標、已確定的事、重要細節（名字、數字、路徑、指令照原樣）、你的偏好、待辦、最後在做什麼。之後 Kiki 只送「交接檔＋最近幾輪」，不再送整段對話。原始訊息照樣留在畫面上（變淡）和存檔裡；之後再變長，會把新的對話併進同一份交接檔。被整理的訊息下面有一條「交接檔」，展開可以看、編輯、重新整理或移除（移除後這個對話不再自動整理）。打 `/壓縮` 可以馬上整理。編輯或刪掉交接檔涵蓋到的訊息，交接檔會作廢重做。你自己接的雲端 AI 照舊收到完整對話。整理時按停止，會連回答一起取消。

**模型庫**：左側「模型」打開。分成語言模型、程式碼、生成圖片、影片生成、配音、語音辨識、嵌入，每張卡有模型名稱、發行公司、檔案大小、跑起來大約要的顯存、適不適合這台。每一類有兩種排行：
- **適合本機**：照這台讀到的顯示卡與記憶體算（也可以切到「AI 主機」看組好之後的樣子）。放得進一張顯卡的最前面，再來是要分到好幾張卡、要借記憶體（很慢）、放不下；同一級裡分數高的在前。顯存需求是粗估。
- **能力分數**：每一類只用同一個公開排行的分數，頁面上寫著來源與日期；查不到分數的排在後面。

語言、程式碼、嵌入模型用 Ollama 下載（跟面板的下載同一套）；生圖、影片、配音、語音辨識的檔案下載到 ComfyUI 的 `models/` 資料夾，要先裝 ComfyUI。下載與刪除只有管理員能按，下載位址和存檔位置只從內建清單（`app/hub.json`）來。有些模型（例如部分配音、語音辨識）還要 ComfyUI 擴充節點，卡片上會寫，面板不會自動裝。

**技能（skill）**：一包說明和參考資料，AI 需要時才讀。格式跟 Claude 的 SKILL.md 一樣（資料夾裡一個 `SKILL.md`，開頭 `---` 之間寫 `name` 和 `description`），現成的技能壓縮檔可以直接匯入。在「自訂 → 技能與 Mod」（或打 `/技能`）新增、編輯、匯入 .zip、開關。管理員裝的是共用技能，大家都能用、每個人可以自己關；每個帳號也能寫只有自己看得到的技能。怎麼用到：
- **自動**：會用工具的本機模型（Qwen、gpt-oss 等，模型資訊裡有「工具」）拿到技能清單，覺得相關就自己讀（回答上會標「讀了技能 …」）。
- **手動**：輸入框下面的「技能」勾起來，或打 `/技能名稱`，這個對話之後每次都會附完整說明。不會用工具的模型、你接的雲端 AI 靠這個。
技能只有文字：附的程式檔只當參考資料讓 AI 讀，主機不會執行任何東西。範例在 `examples/skills/`。群組聊天室還沒有接技能。

**Mod**：改 Kiki 介面或行為的擴充，在瀏覽器裡執行。只有管理員能裝（.zip，裡面要有 `mod.json`，加上 `mod.js` 或 `mod.css`），每個人可以自己關；開關要重新整理才生效。裝了之後頁面打不開，網址加 `?safe=1` 就不載入任何 mod。`mod.css` 直接套用（改 `:root` 的顏色變數就是一個主題）；`mod.js` 用 `window.kiki`：
- `kiki.on("beforeSend" | "context" | "afterReply" | "render" | "open", fn)`：送出前改寫或擋下、加給本機 Kiki 的說明、整理回答、在回答上加東西、切換對話時（都是同步呼叫）
- `kiki.slash({k, d, run})` 加斜線指令；`kiki.panel({id, title, render})` 右欄加分頁
- `kiki.toast()`、`kiki.cur()`、`kiki.insert()`、`kiki.send()`、`kiki.api()`
範例在 `examples/mods/word-count/`（`/字數`、「便條」分頁、回答下面加字數）。mod 讀得到登入狀態，只裝你信得過的。

**無審查版**：語言模型、程式碼兩類可以切換「原版／無審查版」。無審查版是社群做的 abliterated GGUF（把原版「會拒絕回答」的部分拿掉），目前收 huihui-ai 做的版本（mradermacher、bartowski 或 huihui-ai 轉成 GGUF），都是 Apache-2.0、不用登入就能下載。清單在 `app/uncensored.json`，跟 `hub.json` 分開放，重建模型清單時不會被蓋掉。預設推薦永遠是原版。卡片上寫著是誰做的、連到它的 Hugging Face 頁面，分數是原版的。Kiki 的模型選單裡，名稱有 abliterated、uncensored、heretic 的模型會標「無審查」。下載後這台的所有帳號都能選用，要不要下載由管理員決定。

**創作（生圖、生影片）**：右欄「創作」分頁，或在輸入框打 `/生圖 一隻在窗邊的貓`、`/生影片 …`，模型庫裡已下載的模型也有「在 Kiki 裡用」。選模型、比例、影片長度，寫提示詞按「生成」；做的時候看得到進度和即時預覽（ComfyUI 要加 `--preview-method auto`，安裝檔已經加了），做好的圖片、影片會貼進對話，也留在右欄，可以下載、再生一次、刪除。登入的帳號都能用，每個帳號同時最多 2 個、整台 8 個，成品最多 3 GB。
- 用的是內建的工作流程（`app/gen.json`，照 ComfyUI 官方範本整理，`tools/build_gen.py` 檢查過才寫入）：使用者只能給提示詞和尺寸、長度、步數、種子，送不進任何節點，也選不到模型檔名。
- 成品存在 `data_dir/gen/<帳號>/`，只有本人拿得到，管理員也看不到別人的。刪掉對話時，那個對話的作品一起刪（分支出去的對話還在用的會留著）；刪帳號時全部刪。
- 目前支援 11 個模型：FLUX.2 [klein] 4B、Z-Image Turbo、HiDream-O1、FLUX 3 Klein、Qwen-Image 2.1、FLUX.2 [dev]、MiniMax H3-Image、Wan 2.2 TI2V 5B、Wan 2.2 T2V A14B、HunyuanVideo 1.5、MiniMax H3。LTX-2.3、LTX-2.5 的官方流程還要額外的放大模型，先不支援。只做「文字生成」，還不能拿圖片當起點。

## 安全與隱私

- **預設只有本機能連**（`127.0.0.1`）。`-Lan` 才開放給區網，而且沒有加密，只適合家裡／公司內網；要從外面連請用 Tailscale 之類的 VPN，不要把埠號開到網際網路上。

### 從外網連回來（建議做法）

1. **Tailscale（建議）**：主機和手機都裝 Tailscale、登入同一個帳號，手機打開主機的 Tailscale IP（例如 `http://100.x.x.x:8780/studio/`）。不用開路由器的埠、不用固定 IP、連線本身有加密，Ollama 仍只聽本機。面板要用 `--lan` 或把 `host` 設成 Tailscale IP。
2. **Cloudflare Tunnel ＋ Access**：想要一個真正的網址（`ai.你的網域`）才用；Tunnel 從主機往外連，不開埠，Access 再擋一層登入。
3. **不要做**：路由器直接轉埠 8780 到主機，更不要轉 11434（Ollama 沒有任何登入機制）。
- **每個 API 都要登入碼**（24 個隨機字元，安裝時產生）**或帳號登入後拿到的憑證**（30 天），放在請求標頭，不放網址、不用 cookie。
- **終端機等於完整控制這台電腦**，權限就是跑面板的帳號。給別人用的機器請用 `-NoTerminal`。
- **Ollama 維持只聽 `127.0.0.1`**，外面只能透過有登入碼的面板用它。

### 「把模型回傳給製作人」是選用、預設關閉的

發給別人用時，別人匯入的常常是他們自己訓練、不公開的模型。這個功能**不會在背景偷傳**，要過三關：

1. 製作人在 `config.json` 設收件位置（`share.url`）。沒設，按鈕根本不會出現。
2. 第一次開面板要同意**使用協議**（協議清楚寫明這個選用的分享功能）。同意只是讓「匯入並回傳」按鈕出現，本身不會傳送任何東西。
3. 就算開了，也只有在匯入「網路上找不到」的模型、使用者按「匯入並回傳」並確認後才會傳。公開模型完全不涉及。

製作人這端的**收模型伺服器**（`receiver/`）是一支獨立的小程式：收上傳、驗 token、存檔、附清單頁。詳見[完整教學](https://zoltan2007.github.io/ai-server-kit/)。

> 非法律意見：這裡真正的保障是**任何模型都不會自動上傳**，每一個都要本人逐一確認。要正式營運，協議文字請律師看過。

## 運作方式

面板（`app/server.py`）是多執行緒的 `http.server`，提供一組小 JSON API。模型相關都走 Ollama 的 HTTP API；機器狀態直接讀（Windows 用 ctypes、Linux 讀 `/proc`、顯示卡用 `nvidia-smi`）；終端機／下載／匯入都是可取消、斷線也不中斷的背景工作。

```
app/
  server.py       HTTP 伺服器、登入、路由
  sysinfo.py      CPU／記憶體／磁碟／顯示卡
  jobs.py         背景工作：終端機、下載、匯入
  ollama_api.py   Ollama 呼叫、模型搜尋、GGUF 辨識、回傳
  agreement.py    使用協議＋分享同意紀錄
  catalog.json    精選模型清單（大小取自 Ollama 官方庫）
  web/            面板介面（不載外部檔案）
receiver/         製作人端「收模型」伺服器
tests/            unittest（假 Ollama，不用網路、不用顯示卡）
tools/            打包、更新清單、本機預覽
```

## 開發

```bash
# 跑測試（用假的 Ollama，不用顯示卡、不用網路）
python -m unittest discover -s tests

# 本機預覽（假 Ollama，面板在 http://127.0.0.1:8781）
python tools/dev.py

# 打包成 release 壓縮檔到 dist/
pwsh tools/pack.ps1
```

## 還沒做

- AMD／Intel 顯示卡的細節（Ollama 能用，面板目前只顯示 NVIDIA）。
- 一台面板管多台主機。
- Ollama 以外的引擎（vLLM、llama.cpp）。
- 打包成單一 `.exe` 安裝檔。
- 創作：拿圖片當起點（圖生圖、圖生影片）、LTX 系列、配音與語音辨識（要擴充節點）。內建工作流程還沒在真的 ComfyUI 上跑過。

## 授權

[MIT](LICENSE) © 2026 zoltan2007。與 Ollama、Hugging Face 無隸屬關係。
