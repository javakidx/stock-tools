# 台股相關性分析系統

這是一個台灣股市股票相關性分析工具，可以計算兩檔股票之間的相關係數。

## 功能特色

- 計算兩檔股票在 120 日、60 日、20 日的相關係數
- 自動從 yfinance 抓取台股股價資料
- SQLite 資料庫儲存，支援增量更新
- 圖形化介面（Tkinter），操作簡便
- 支援範例股票快速測試
- 顯示相關性強度說明（極強/強/中等/弱/極弱）

## 系統需求

- Python 3.8 或以上版本
- 網路連線（用於抓取股價資料）

## 安裝步驟

1. 確保已啟用虛擬環境：

```bash
source .venv/bin/activate  # macOS/Linux
# 或
.venv\Scripts\activate  # Windows
```

2. 安裝所需套件：

```bash
uv pip install -r requirements.txt
```

或使用一般 pip：

```bash
pip install -r requirements.txt
```

## 使用方法

### GUI 圖形介面（推薦）

執行主程式：

```bash
python3 main_gui.py
```

程式介面說明：

1. **資料庫管理區**
   - 顯示目前資料庫中的股票數量和價格記錄數
   - 「更新範例股票資料」：更新 20 檔常見股票（台積電、鴻海等）
   - 「更新櫃買中心資料」：更新櫃買中心股票資料

2. **相關性查詢區**
   - 輸入兩個股票代碼（例如：2330 和 2317）
   - 點擊「計算相關係數」
   - 系統會計算並顯示這兩檔股票的相關係數

3. **分析結果區**
   - 顯示兩檔股票的詳細資訊
   - 顯示 120 日、60 日、20 日的相關係數
   - 顯示相關性強度說明

### 使用範例

#### 範例 1：首次使用

```bash
# 啟動 GUI
python3 main_gui.py

# 在 GUI 中：
# 1. 點擊「更新範例股票資料」（等待約 1-2 分鐘）
# 2. 輸入股票代碼 1：2330
# 3. 輸入股票代碼 2：2317
# 4. 點擊「計算相關係數」
# 5. 查看台積電與鴻海的相關係數
```

#### 範例 2：命令列測試

```bash
source .venv/bin/activate

python3 -c "
from database import StockDatabase
from correlation_engine import CorrelationEngine

db = StockDatabase()
engine = CorrelationEngine(db)

# 計算台積電和鴻海的相關係數
result = engine.calculate_two_stocks_correlation('2330', '2317')

print(f'股票 1: {result[\"symbol1\"]} ({result[\"name1\"]})')
print(f'股票 2: {result[\"symbol2\"]} ({result[\"name2\"]})')
print(f'120 日相關係數: {result[\"corr_120\"]:.4f}')
print(f' 60 日相關係數: {result[\"corr_60\"]:.4f}')
print(f' 20 日相關係數: {result[\"corr_20\"]:.4f}')

db.close()
"
```

---

## Web 應用程式（Flask）

除了桌面 GUI，本專案另提供 Flask 版的網頁介面（`application.py`），可在本機執行，也可部署到 **AWS Elastic Beanstalk**。網頁版功能：

- **NQ 分K**：輸入日期/週期（1/5/15/30/60 分K）/時間區間，後端用 mplfinance 繪圖並以 PNG 回傳。
- **相關係數**：輸入兩檔股票代碼，回傳 120/60/20 日相關係數（JSON）。

### 本機啟動

```bash
source .venv/bin/activate
pip install -r requirements.txt    # 需含 flask / gunicorn / boto3

# 方式一：開發伺服器（自動重載）
python application.py
#  → 開啟 http://localhost:5000

# 方式二：用 gunicorn（與正式環境一致）
gunicorn --workers 1 --threads 4 --timeout 120 --bind :8000 application:application
#  → 開啟 http://localhost:8000
```

> 本機測試**不需要** S3。未設定環境變數 `S3_BUCKET` 時，S3 同步會自動略過（no-op），直接讀寫本機的 `stock_data.db`。

### 本機測試 S3 同步（選用）

若想在本機先驗證 S3 上傳/下載流程（需已設定好 AWS 憑證，例如 `aws configure` 或 `AWS_PROFILE`，且帳號對該 bucket 有讀寫權限）：

1. 複製範本並填入你的實際值（`.env.local` 已被 `.gitignore` 排除，不會進版控）：

   ```bash
   cp .env.example .env.local
   # 編輯 .env.local，填入 S3_BUCKET、S3_DB_KEY、AWS_REGION
   ```

2. 載入環境變數並執行：

   ```bash
   source .env.local

   python s3_sync.py upload     # 把本機 stock_data.db 上傳到 S3
   python s3_sync.py download   # 從 S3 下載覆蓋本機（啟動時會自動做這步）
   ```

> ⚠️ 安全性：bucket 名稱常含 AWS 帳號 ID，且金鑰更不可外洩，因此**實際值一律放在 gitignored 的 `.env.local`**，**不要**寫進程式碼、`README` 或任何會 commit 的檔案。本機憑證用 `aws configure`；雲端用 IAM instance role（見下方）。`stock_data.db` 與 `.env*` 均已被 `.gitignore` 排除。

---

## 部署到 AWS Elastic Beanstalk

### 架構：SQLite ↔ S3 同步

Beanstalk 的 EC2 實例磁碟是**短暫的**（重新部署/縮容/故障時會消失）。本專案的做法是：

```
應用程式啟動  → s3_sync.download_db()  從 S3 下載 stock_data.db 到本機
執行期間      → 寫入 DB 後標記 dirty → 背景執行緒每 S3_FLUSH_INTERVAL 秒
                有變更才上傳（不在請求路徑上，故不影響回應時間）
部署 / 停止前 → prestop hook + 程序結束 flush  把最後變更上傳回 S3
```

- 一個 S3 物件即涵蓋所有資料（`stock_prices` + `intraday_prices`）。
- 上傳前用 SQLite Online Backup API 做「一致快照」，避免上傳到寫入中的半成品。
- 持久化以**背景定時 flush** 為主力（預設每 30 分鐘、有變更才傳）；結束上傳只補最後不到一個間隔的變更，因此優雅關閉不掉資料、即使實例被強制回收也最多損失一個間隔。
- 認證一律走 **IAM instance role**，程式內沒有任何金鑰。

> 🔒 **重要限制：此模型只在「單一實例」下安全**。多實例會各自往同一個 S3 key 上傳、互相覆蓋資料。`.ebextensions/01_single_instance.config` 已把環境鎖成單一實例。若未來要多實例，請改用 RDS。

### 部署相關檔案

| 檔案 | 作用 |
|------|------|
| `application.py` | Flask 入口（Beanstalk 預設載入 `application:application`），啟動時下載 DB |
| `s3_sync.py` | S3 上傳/下載（IAM role + 一致快照），含 `download`/`upload` CLI |
| `Procfile` | 以 gunicorn 啟動（**1 worker** 配合單實例同步） |
| `.platform/hooks/prestop/01_upload_db.sh` | 實例停止/部署前自動上傳 DB |
| `.ebextensions/01_single_instance.config` | 鎖單一實例 + 非機密預設環境變數 |

### 步驟 1：建立 S3 bucket

在 AWS Console 或 CLI 建立一個 **private** bucket（建議開啟預設加密 SSE-S3）：

```bash
aws s3api create-bucket \
  --bucket your-stock-tools-db \
  --region ap-northeast-1 \
  --create-bucket-configuration LocationConstraint=ap-northeast-1
```

### 步驟 2：給 EC2 instance profile S3 權限

Beanstalk 預設的 EC2 角色為 `aws-elasticbeanstalk-ec2-role`。替它加上一段只針對本 bucket 的政策（最小權限）：

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Action": ["s3:GetObject", "s3:PutObject"],
    "Resource": "arn:aws:s3:::your-stock-tools-db/*"
  }]
}
```

> 用 instance role 授權，**不需要**也**不應該**在環境變數放 AWS 金鑰。

### 步驟 3：設定環境屬性

只有 `S3_BUCKET` 一定要設（其餘已有預設值，見 `.ebextensions`）：

| 環境變數 | 必填 | 預設 | 說明 |
|----------|:----:|------|------|
| `S3_BUCKET` | ✅ | （無） | 目標 bucket 名稱 |
| `S3_DB_KEY` | | `stock_data.db` | S3 物件 key |
| `DB_PATH` | | `stock_data.db` | 本機 DB 路徑 |
| `S3_SSE` | | `AES256` | 伺服器端加密（空字串可停用） |
| `S3_FLUSH_INTERVAL` | | `1800` | 背景定時上傳間隔（秒），預設 30 分鐘 |

可在 Console「組態 → 環境屬性」設定，或部署後用 CLI：

```bash
eb setenv S3_BUCKET=your-stock-tools-db
```

### 步驟 4：初始化並部署

```bash
pip install awsebcli            # 若尚未安裝 EB CLI

eb init -p python-3.12 stock-tools --region ap-northeast-1
eb create stock-tools-env       # 首次建立環境（會套用 .ebextensions 的單實例設定）
eb setenv S3_BUCKET=your-stock-tools-db
eb deploy                       # 之後每次更新都用這個
eb open                         # 在瀏覽器開啟
```

### 步驟 5：驗證

- 開啟 `https://<你的環境網址>/healthz` 應回傳 `{"status":"ok","s3_sync":true}`（`s3_sync:true` 代表已讀到 `S3_BUCKET`）。
- 進首頁繪一張 NQ 分K，會把資料寫進本機 DB。
- 執行 `eb deploy` 重新部署，觀察 prestop 會先上傳、新實例啟動會下載，資料即不會遺失。

> 字型備註：AWS Linux 上沒有微軟正黑體，圖表中文標題會自動退回英文（K 線數字不受影響）。需要中文可把字型檔放進 repo 並加進 `nq_min_k.py` 的 `CJK_FONT_CANDIDATES`。

---

## 專案結構

```
stock-tools/
├── PRD.md                   # 產品需求文件
├── README.md                # 本文件
├── requirements.txt         # Python 套件依賴
│
├── main_gui.py              # GUI 主程式（Tkinter，桌面版）
│
├── application.py           # Flask 入口（網頁版 / Beanstalk）
├── s3_sync.py               # SQLite ↔ S3 同步（下載/上傳）
├── nq_min_k.py              # NQ 分K 抓取、儲存與繪圖
├── templates/index.html     # 網頁版前端頁面
│
├── database.py              # SQLite 資料庫管理模組
├── stock_list.py            # 台股代碼清單模組
├── data_updater.py          # 股價資料更新模組
├── correlation_engine.py    # 相關係數計算引擎
├── tpex_updater.py          # 櫃買中心資料更新模組
│
├── Procfile                 # gunicorn 啟動設定（Beanstalk）
├── .ebextensions/           # Beanstalk 環境設定（鎖單一實例等）
├── .platform/hooks/prestop/ # 部署/停止前上傳 DB 的鉤子
│
└── stock_data.db            # SQLite 資料庫檔案（自動產生，不進版控）
```

## 技術說明

### 相關係數計算

使用 Pandas 的 `corr()` 方法計算皮爾森相關係數（Pearson Correlation Coefficient）：

- **1.0**：完全正相關（兩股票完全同步上漲下跌）
- **0.7 ~ 0.9**：強正相關
- **0.4 ~ 0.7**：中等正相關
- **0.0 ~ 0.4**：弱正相關
- **0.0**：無相關
- **-0.4 ~ 0.0**：弱負相關
- **-0.7 ~ -0.4**：中等負相關
- **-0.9 ~ -0.7**：強負相關
- **-1.0**：完全負相關（一漲一跌）

### 計算週期

系統計算三個不同時間週期的相關係數：

- **120 日**：長期趨勢相關性（約 6 個月）
- **60 日**：中期趨勢相關性（約 3 個月）
- **20 日**：短期趨勢相關性（約 1 個月）

### 資料更新機制

- 採用增量更新策略
- 檢查資料庫中的最新日期
- 只抓取缺少的日期區間
- 避免重複下載，節省時間

### 資料來源

使用 yfinance 套件從 Yahoo Finance 取得台股資料：

- 上市股票代碼格式：`2330.TW`
- 上櫃股票代碼格式：`6488.TWO`

程式會自動為股票代碼添加正確的後綴。

## 常見問題

### Q: 為什麼某些股票找不到資料？

A: 可能原因：
1. 股票代碼錯誤
2. 該股票尚未加入資料庫（需先更新資料）
3. Yahoo Finance 無此股票資料

### Q: 更新資料需要多久時間？

A:
- 範例股票（20 檔）：約 1-2 分鐘
- 櫃買中心資料（30 天）：約 5-10 分鐘

### Q: 資料庫檔案會很大嗎？

A:
- 範例股票：約 1-2 MB
- 完整資料庫：約 100-200 MB

### Q: 相關係數為什麼會不同週期差異很大？

A: 這是正常現象。股票在不同時間週期可能展現不同的相關性：
- 長期（120日）可能因產業趨勢而相關
- 短期（20日）可能因個別事件而相關性降低

### Q: 兩個股票代碼可以相同嗎？

A: 不可以。系統會檢查並提示錯誤。一個股票與自己的相關係數永遠是 1.0。

## 注意事項

1. **網路連線**：需要穩定的網路連線來抓取股價資料
2. **API 限制**：Yahoo Finance 有速率限制，請勿過於頻繁請求
3. **資料延遲**：股價資料可能有延遲
4. **資料品質**：若某個週期的資料不足 70%，相關係數會顯示為 0.0
5. **免責聲明**：本系統僅供學習與研究使用，不構成投資建議

## 開發者資訊

### 測試資料庫模組

```bash
python3 -c "from database import StockDatabase; db = StockDatabase(); print(f'Stock count: {db.get_stocks_count()}'); db.close()"
```

### 測試資料更新

```bash
python3 -c "from database import StockDatabase; from data_updater import DataUpdater; db = StockDatabase(); updater = DataUpdater(db); updater.update_stock('2330.TW'); db.close()"
```

### 測試相關性計算

```bash
python3 -c "from database import StockDatabase; from correlation_engine import CorrelationEngine; db = StockDatabase(); engine = CorrelationEngine(db); result = engine.calculate_two_stocks_correlation('2330', '2317'); print(result); db.close()"
```

## API 說明

### CorrelationEngine.calculate_two_stocks_correlation()

計算兩檔股票之間的相關係數。

**參數**：
- `symbol1` (str): 第一檔股票代碼
- `symbol2` (str): 第二檔股票代碼

**返回值**：
```python
{
    'symbol1': str,      # 股票1代碼（含後綴）
    'symbol2': str,      # 股票2代碼（含後綴）
    'name1': str,        # 股票1名稱
    'name2': str,        # 股票2名稱
    'corr_120': float,   # 120日相關係數
    'corr_60': float,    # 60日相關係數
    'corr_20': float     # 20日相關係數
}
```

**錯誤處理**：
- 若股票資料不存在，拋出 `ValueError`

## 版本歷史

- **v3.0** - 2025-12-31
  - 完全重寫為符合 PRD 需求
  - 改為計算兩檔股票的相關係數
  - 計算週期改為 120 日、60 日、20 日
  - 簡化介面，專注於兩檔股票比較

- **v2.0** - 2025-12-25
  - 完整重寫，加入 SQLite 資料庫
  - 支援所有台股
  - 增量更新機制
  - Tkinter GUI 介面

- **v1.0** - 2025-12-25
  - 初始版本
  - 簡易的兩股相關性計算工具

## 授權

本專案僅供學習與研究使用。

---

**最後更新：2026-06-24**（新增 Flask 網頁版與 AWS Elastic Beanstalk 部署說明）
