"""
小那 (NQ, E-mini Nasdaq-100 期貨) 分K（1/5/15/30/60）抓取、儲存與繪圖工具

資料來源：yfinance（代號 NQ=F）
流程：輸入日期與週期 -> 抓取該交易日的 OHLCV -> 存入 SQLite -> 繪製 TradingView 風格 K 線圖

注意事項：
- yfinance 的分鐘級資料有歷史長度限制：1m 約 7 天、5/15/30m 約 60 天、60m 約 730 天，超過範圍會抓不到。
- NQ 期貨近乎 24 小時交易，這裡把「一個日期」定義為「該日期在指定時區(預設台北)的所有 K 棒」。
"""

import argparse
import os
import sqlite3
from datetime import datetime

import pandas as pd
import yfinance as yf

DB_PATH = "stock_data.db"
SYMBOL = "NQ=F"          # yfinance 上的 E-mini Nasdaq-100 期貨連續合約
DEFAULT_INTERVAL = "15m"
INTERVAL = DEFAULT_INTERVAL  # 向後相容用，預設 15 分K
# 支援的 K 線週期：yfinance 代號 -> 中文標籤
SUPPORTED_INTERVALS = {
    "1m": "1分K",
    "5m": "5分K",
    "15m": "15分K",
    "30m": "30分K",
    "60m": "60分K",
}
# 各週期在 yfinance 的歷史可取得範圍（用於錯誤提示）
INTERVAL_HISTORY_LIMIT = {
    "1m": "約 7 天",
    "5m": "約 60 天",
    "15m": "約 60 天",
    "30m": "約 60 天",
    "60m": "約 730 天",
}
SOURCE = "yfinance"
DEFAULT_TZ = "Asia/Taipei"
# 預設只看的時間區間（當地時區）：台灣晚上 7 點到 11 點
DEFAULT_START_TIME = "19:00"
DEFAULT_END_TIME = "23:00"
# 這些週期一律顯示整日資料（忽略時間區間）：60分K 一天才約 23 根，看整日才完整
ALL_DAY_INTERVALS = {"60m"}


def forces_all_day(interval: str) -> bool:
    """該週期是否一律顯示整日（忽略時間區間）。"""
    return interval in ALL_DAY_INTERVALS


def filter_time_range(df: pd.DataFrame,
                      start_time: str = DEFAULT_START_TIME,
                      end_time: str = DEFAULT_END_TIME) -> pd.DataFrame:
    """只保留每天 start_time~end_time（含端點）之間的 K 棒。

    時間以 DataFrame index 的當地時區判讀。start_time/end_time 為空字串時
    代表不過濾。若 start_time > end_time（如 22:00~02:00）會自動跨午夜處理。
    """
    if df is None or df.empty or not start_time or not end_time:
        return df
    return df.between_time(start_time, end_time)


def interval_label(interval: str) -> str:
    """回傳中文標籤，例如 '15m' -> '15分K'。"""
    return SUPPORTED_INTERVALS.get(interval, interval)


def interval_short(interval: str) -> str:
    """回傳圖表用短標籤，例如 '15m' -> '15K'。"""
    return interval.replace("m", "") + "K"

# ── 顏色設定（可自訂）──────────────────────────────────────────────
# 紅綠在不同市場意義相反：
#   "western" 國際慣例：漲=綠、跌=紅
#   "taiwan"  台灣慣例：漲=紅、跌=綠
DEFAULT_COLOR_SCHEME = "taiwan"
COLOR_GREEN = "#26a69a"
COLOR_RED = "#ef5350"

# 是否在每根 K 棒標註開/高/低/收，以及標註顏色（亮橘色）與字體大小
DEFAULT_ANNOTATE = True
ANNOTATE_COLOR = "#ff9800"
ANNOTATE_FONTSIZE = 6          # 標註字體大小（橫式顯示）
# 是否用 adjustText 自動避讓標籤（預設開啟；需安裝 adjustText，未裝會自動退回規則式）
DEFAULT_USE_ADJUSTTEXT = True


def get_candle_colors(color_scheme: str = DEFAULT_COLOR_SCHEME) -> tuple[str, str]:
    """依市場慣例回傳 (上漲色, 下跌色)。"""
    if color_scheme == "taiwan":      # 台灣：漲紅跌綠
        return COLOR_RED, COLOR_GREEN
    return COLOR_GREEN, COLOR_RED     # 國際：漲綠跌紅

# 候選中文字型（找到第一個存在的就用，找不到則退回英文標籤避免方框）
CJK_FONT_CANDIDATES = [
    os.path.expanduser("~/.fonts/msjh.ttc"),
    "/mnt/c/Windows/Fonts/msjh.ttc",      # 微軟正黑體
    "/mnt/c/Windows/Fonts/msyh.ttc",      # 微軟雅黑
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
]


def _setup_cjk_font() -> str | None:
    """嘗試註冊中文字型給 matplotlib，成功回傳字型名稱，失敗回傳 None。"""
    import matplotlib
    from matplotlib import font_manager

    for path in CJK_FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                font_manager.fontManager.addfont(path)
                name = font_manager.FontProperties(fname=path).get_name()
                matplotlib.rcParams["font.sans-serif"] = [name, "DejaVu Sans"]
                matplotlib.rcParams["axes.unicode_minus"] = False
                return name
            except Exception:
                continue
    return None


# ---------------------------------------------------------------------------
# 資料庫
# ---------------------------------------------------------------------------
def init_intraday_table(conn: sqlite3.Connection) -> None:
    """建立 intraday_prices 表（若不存在）。不影響原本的 stock_prices 表。"""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS intraday_prices (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol     TEXT NOT NULL,
            interval   TEXT NOT NULL,
            datetime   TEXT NOT NULL,          -- 當地時區 ISO 字串 (含時區位移)
            open       REAL,
            high       REAL,
            low        REAL,
            close      REAL,
            volume     REAL,
            source     TEXT DEFAULT 'yfinance',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(symbol, interval, datetime)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_intraday "
        "ON intraday_prices(symbol, interval, datetime)"
    )
    conn.commit()


def save_to_db(conn: sqlite3.Connection, df: pd.DataFrame,
               interval: str = DEFAULT_INTERVAL) -> int:
    """把 OHLCV DataFrame 存入資料庫，回傳寫入筆數。"""
    rows = 0
    for ts, row in df.iterrows():
        conn.execute(
            """
            INSERT OR REPLACE INTO intraday_prices
                (symbol, interval, datetime, open, high, low, close, volume, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                SYMBOL,
                interval,
                ts.isoformat(),
                float(row["Open"]),
                float(row["High"]),
                float(row["Low"]),
                float(row["Close"]),
                float(row["Volume"]),
                SOURCE,
            ),
        )
        rows += 1
    conn.commit()
    return rows


def load_from_db(conn: sqlite3.Connection, date_str: str, tz: str,
                 interval: str = DEFAULT_INTERVAL) -> pd.DataFrame:
    """從資料庫讀取指定日期(該時區)的 K 線，回傳適合繪圖的 DataFrame。"""
    target = pd.Timestamp(date_str).date()
    query = (
        "SELECT datetime, open, high, low, close, volume "
        "FROM intraday_prices WHERE symbol = ? AND interval = ? ORDER BY datetime"
    )
    df = pd.read_sql_query(query, conn, params=(SYMBOL, interval))
    if df.empty:
        return df
    df["datetime"] = pd.to_datetime(df["datetime"], utc=True).dt.tz_convert(tz)
    df = df.set_index("datetime")
    df = df[df.index.date == target]
    df.columns = ["Open", "High", "Low", "Close", "Volume"]
    return df


# ---------------------------------------------------------------------------
# 抓取
# ---------------------------------------------------------------------------
def fetch_intraday(date_str: str, tz: str = DEFAULT_TZ,
                   interval: str = DEFAULT_INTERVAL) -> pd.DataFrame:
    """
    抓取指定日期(該時區)的 NQ K 線（interval 例如 '15m'、'60m'）。

    回傳 index 為當地時間、欄位為 Open/High/Low/Close/Volume 的 DataFrame。
    """
    target = pd.Timestamp(date_str).date()
    # 前後各留緩衝，避免時區換算後漏掉跨日的 K 棒
    start = (pd.Timestamp(date_str) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    end = (pd.Timestamp(date_str) + pd.Timedelta(days=2)).strftime("%Y-%m-%d")

    df = yf.download(
        SYMBOL,
        interval=interval,
        start=start,
        end=end,
        progress=False,
        auto_adjust=False,
    )

    if df.empty:
        return df

    # yfinance 新版回傳 MultiIndex 欄位 (Price, Ticker)，先攤平
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    # 時區處理：yfinance intraday index 為 UTC，轉成目標時區後再依日期過濾
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    df.index = df.index.tz_convert(tz)
    df = df[df.index.date == target]

    cols = ["Open", "High", "Low", "Close", "Volume"]
    return df[cols]


# ---------------------------------------------------------------------------
# 繪圖（TradingView 深色風格）
# ---------------------------------------------------------------------------
def plot_candles(df: pd.DataFrame, date_str: str, tz: str,
                 savefig: str | None = None, show: bool = True,
                 color_scheme: str = DEFAULT_COLOR_SCHEME,
                 annotate: bool = DEFAULT_ANNOTATE,
                 use_adjust: bool = DEFAULT_USE_ADJUSTTEXT,
                 interval: str = DEFAULT_INTERVAL) -> None:
    """用 mplfinance 畫出深色 K 線圖，風格參考 templates/tv_15k.png。"""
    fig = build_figure(df, date_str, tz, color_scheme=color_scheme,
                       annotate=annotate, use_adjust=use_adjust,
                       interval=interval)
    if savefig:
        fig.savefig(savefig, dpi=150, facecolor="#131722", bbox_inches="tight")
        print(f"已輸出圖檔：{savefig}")
    if show:
        import matplotlib.pyplot as plt
        plt.show()


def _build_plot_kwargs(date_str: str, tz: str,
                       color_scheme: str = DEFAULT_COLOR_SCHEME,
                       interval: str = DEFAULT_INTERVAL) -> dict:
    """建立 mplfinance 繪圖參數（含深色風格與中文字型），供繪圖/內嵌共用。"""
    import mplfinance as mpf

    cjk_font = _setup_cjk_font()
    ylabel = "價格" if cjk_font else "Price"

    up_color, down_color = get_candle_colors(color_scheme)
    market_colors = mpf.make_marketcolors(
        up=up_color,
        down=down_color,
        edge="inherit",
        wick="inherit",
        volume={"up": up_color, "down": down_color},
    )
    style = mpf.make_mpf_style(
        base_mpf_style="nightclouds",
        marketcolors=market_colors,
        facecolor="#131722",     # TradingView 圖表底色
        figcolor="#131722",
        edgecolor="#2a2e39",
        gridcolor="#2a2e39",
        gridstyle="--",
        rc={"axes.labelcolor": "#d1d4dc", "xtick.color": "#d1d4dc",
            "ytick.color": "#d1d4dc", "axes.edgecolor": "#2a2e39",
            "font.sans-serif": [cjk_font, "DejaVu Sans"] if cjk_font
            else ["DejaVu Sans"],
            "font.family": "sans-serif", "axes.unicode_minus": False},
    )

    return dict(
        type="candle",
        style=style,
        volume=False,
        ylabel=ylabel,
        datetime_format="%H:%M",
        xrotation=0,
        figratio=(16, 9),
        figscale=1.2,
        tight_layout=True,
        warn_too_much_data=10_000,
    )


def _title_text(date_str: str, tz: str, interval: str) -> str:
    """組出圖表標題文字（有中文字型才顯示「小那」）。"""
    k = interval_short(interval)   # 例如 15K / 60K
    if _setup_cjk_font():
        return f"NQ (小那)  {k}  {date_str}  ({tz})"
    return f"NQ  {k}  {date_str}  ({tz})"


def _label_mod(interval: str) -> int:
    """標籤要保留的整數位數對應的取模值。

    1 分K 數字最密，只留後 2 位整數（mod 100）；其餘留後 3 位（mod 1000）。
    """
    return 100 if interval == "1m" else 1000


def _ohlc_label(v: float, mod: int = 1000) -> str:
    """取後 N 位整數 + 1 位小數，例如 mod=1000: 30412.0->412.0、mod=100: ->12.0。"""
    return f"{v % mod:.1f}"


def _annotate_ohlc(ax, df: pd.DataFrame, color: str = ANNOTATE_COLOR,
                   fontsize: int = ANNOTATE_FONTSIZE,
                   use_adjust: bool = DEFAULT_USE_ADJUSTTEXT,
                   interval: str = DEFAULT_INTERVAL) -> None:
    """在每根 K 棒以橫式標出開/高/低/收（亮橘色）。

    1 分K 只顯示後 2 位整數，其餘後 3 位。use_adjust=True 時用 adjustText
    自動避讓（較慢，需安裝 adjustText；未安裝則自動退回規則式排版）。
    """
    mod = _label_mod(interval)
    if use_adjust:
        try:
            from adjustText import adjust_text
        except ImportError:
            print("未安裝 adjustText，改用規則式標註。可執行 pip install adjustText")
            use_adjust = False

    if use_adjust:
        _annotate_ohlc_adjust(ax, df, adjust_text, color, fontsize, mod)
    else:
        _annotate_ohlc_rule(ax, df, color, fontsize, mod)


def _annotate_ohlc_rule(ax, df: pd.DataFrame, color: str, fontsize: int,
                        mod: int = 1000) -> None:
    """規則式排版（不需額外套件）：

      1. 開/收標籤拉回各自棒體那一側（不落在兩棒中點）。
      2. 收盤往上、開盤往下錯開，使 收盤[i] 與 開盤[i+1] 垂直分離。
      3. 最高/最低標籤逐根交錯高度，相鄰者不在同一水平線。
    """
    rng = float(df["High"].max() - df["Low"].min()) or 1.0
    pad = rng * 0.012        # 基本垂直間距
    nudge = rng * 0.010      # 開/收上下錯開量

    for i, (_, row) in enumerate(df.iterrows()):
        o, h, l, c = (float(row["Open"]), float(row["High"]),
                      float(row["Low"]), float(row["Close"]))
        tier = 1.0 + 1.8 * (i % 2)  # 交錯高度

        ax.annotate(_ohlc_label(h, mod), (i, h + pad * tier), color=color,
                    fontsize=fontsize, ha="center", va="bottom")
        ax.annotate(_ohlc_label(l, mod), (i, l - pad * tier), color=color,
                    fontsize=fontsize, ha="center", va="top")
        ax.annotate(_ohlc_label(o, mod), (i - 0.38, o - nudge), color=color,
                    fontsize=fontsize, ha="right", va="top")
        ax.annotate(_ohlc_label(c, mod), (i + 0.38, c + nudge), color=color,
                    fontsize=fontsize, ha="left", va="bottom")


def _annotate_ohlc_adjust(ax, df: pd.DataFrame, adjust_text, color: str,
                          fontsize: int, mod: int = 1000) -> None:
    """用 adjustText 自動避讓：先把標籤放在各 OHLC 點，再讓演算法分散，
    並以細線連回原始價位。"""
    texts = []
    for i, (_, row) in enumerate(df.iterrows()):
        for v in (float(row["High"]), float(row["Low"]),
                  float(row["Open"]), float(row["Close"])):
            texts.append(ax.text(i, v, _ohlc_label(v, mod), color=color,
                                 fontsize=fontsize, ha="center", va="center"))
    adjust_text(
        texts, ax=ax,
        arrowprops=dict(arrowstyle="-", color=color, lw=0.4, alpha=0.6),
        expand=(1.15, 1.3),
        only_move={"text": "xy", "static": "xy", "explode": "xy"},
        force_text=(0.3, 0.5),
    )


# 圖表尺寸：每根 K 棒給固定水平空間，根數越多整張圖越寬，
# 讓 K 棒間距與標籤數字都有餘裕、不致擠在一起。
FIG_INCH_PER_BAR = 0.34
FIG_MIN_WIDTH = 12.0
FIG_MAX_WIDTH = 360.0     # 上限：避免 1 分K 整日上千根時圖檔過大
FIG_HEIGHT = 9.0

# 各週期的時間軸刻度間隔（分鐘）；查無對應者維持 mplfinance 預設
#   1分K→15分、5分K→30分、15分K→1.5小時、60分K→6小時
XTICK_STEP_MINUTES = {"1m": 15, "5m": 30, "15m": 90, "60m": 360}


def figure_size(n_bars: int) -> tuple:
    """依 K 棒根數決定圖的寬度（吋）。根數多 → 圖變寬，間距變大。"""
    width = min(max(n_bars * FIG_INCH_PER_BAR, FIG_MIN_WIDTH), FIG_MAX_WIDTH)
    return width, FIG_HEIGHT


def _apply_time_xticks(fig, axes, df: pd.DataFrame,
                       step_minutes: int = 15) -> None:
    """把 x 軸時間刻度改成每 step_minutes 分鐘一格，避免時間軸過於擁擠。

    K 棒在 mplfinance 是 0..n-1 的整數位置，這裡以「當日累計分鐘」對 step_minutes
    取模挑出落點（自午夜起算，故 15→整點/15/30/45 分、90→1.5 小時、360→6 小時）。
    先讓圖畫一次以得知 mplfinance 把時間文字放在哪個軸，只覆寫底部那個軸的文字。
    """
    positions, labels = [], []
    for i, ts in enumerate(df.index):
        minute_of_day = ts.hour * 60 + ts.minute
        if minute_of_day % step_minutes == 0 and ts.second == 0:
            positions.append(i)
            labels.append(ts.strftime("%H:%M"))
    if not positions:
        return

    # 先畫一次，mplfinance 才會把刻度材料化（也才能正確讀到各軸位置）
    fig.canvas.draw()
    # 最底部的面板（量能軸）才是顯示時間文字的地方
    y0_min = min(ax.get_position().y0 for ax in axes)
    for ax in axes:
        ax.set_xticks(positions)                       # 對齊格線到刻度位置
        if abs(ax.get_position().y0 - y0_min) < 1e-6:  # 底部面板：標時間
            ax.set_xticklabels(labels, rotation=0)


def build_figure(df: pd.DataFrame, date_str: str, tz: str,
                 color_scheme: str = DEFAULT_COLOR_SCHEME,
                 annotate: bool = DEFAULT_ANNOTATE,
                 use_adjust: bool = DEFAULT_USE_ADJUSTTEXT,
                 interval: str = DEFAULT_INTERVAL):
    """回傳 matplotlib Figure（不顯示），供 GUI 內嵌與存檔共用。"""
    import mplfinance as mpf

    kwargs = _build_plot_kwargs(date_str, tz, color_scheme=color_scheme,
                                interval=interval)
    fig, axes = mpf.plot(df, **kwargs, returnfig=True)
    # 依根數放大圖面寬度（標註前先定尺寸，adjustText 才能依正確座標避讓）
    fig.set_size_inches(*figure_size(len(df)), forward=True)
    # 標題放在繪圖區左上方、字級縮小，且位於 K 棒區域上方，避免遮到 K 棒
    axes[0].set_title(_title_text(date_str, tz, interval), loc="left",
                      fontsize=9, color="#d1d4dc", pad=6)
    # 價格刻度左右兩側都顯示（TradingView 風格），方便對照
    axes[0].yaxis.set_tick_params(left=True, right=True,
                                  labelleft=True, labelright=True)
    # 左右各留約 1 根空間，避免最邊的 K 棒 OHLC 標註壓到兩側價格刻度
    x0, x1 = axes[0].get_xlim()
    axes[0].set_xlim(x0 - 0.9, x1 + 1.1)
    # 細週期：把下方時間刻度改成較大的間隔，避免時間軸過於擁擠
    #   1分K -> 每 15 分鐘一格、5分K -> 每 30 分鐘一格
    step = XTICK_STEP_MINUTES.get(interval)
    if step:
        _apply_time_xticks(fig, axes, df, step_minutes=step)
    if annotate:
        _annotate_ohlc(axes[0], df, use_adjust=use_adjust, interval=interval)
    return fig


# ---------------------------------------------------------------------------
# 主程式
# ---------------------------------------------------------------------------
def day_ohlc(df: pd.DataFrame) -> dict:
    """回傳當日整體 OHLC（開=首根開盤、收=末根收盤、高/低=全日極值）。"""
    return {
        "bars": len(df),
        "open": float(df["Open"].iloc[0]),
        "high": float(df["High"].max()),
        "low": float(df["Low"].min()),
        "close": float(df["Close"].iloc[-1]),
    }


def print_ohlc_summary(df: pd.DataFrame, interval: str = DEFAULT_INTERVAL) -> None:
    """印出當日整體 OHLC 摘要。"""
    s = day_ohlc(df)
    print("─" * 40)
    print(f"共 {s['bars']} 根 {interval_label(interval)}")
    print(f"開盤 Open : {s['open']:,.2f}")
    print(f"最高 High : {s['high']:,.2f}")
    print(f"最低 Low  : {s['low']:,.2f}")
    print(f"收盤 Close: {s['close']:,.2f}")
    print("─" * 40)


def run(date_str: str, tz: str, savefig: str | None, show: bool,
        from_db: bool, color_scheme: str = DEFAULT_COLOR_SCHEME,
        annotate: bool = DEFAULT_ANNOTATE,
        use_adjust: bool = DEFAULT_USE_ADJUSTTEXT,
        interval: str = DEFAULT_INTERVAL,
        start_time: str = DEFAULT_START_TIME,
        end_time: str = DEFAULT_END_TIME) -> None:
    conn = sqlite3.connect(DB_PATH)
    init_intraday_table(conn)
    label = interval_label(interval)

    if from_db:
        df = load_from_db(conn, date_str, tz, interval)
        if df.empty:
            print(f"資料庫中沒有 {date_str} 的{label}資料，請先不加 --from-db 抓取。")
            conn.close()
            return
        print(f"已從資料庫讀取 {date_str} 的 {label}（{len(df)} 筆）")
    else:
        print(f"從 yfinance 抓取 {SYMBOL} {date_str} 的 {label} …")
        df = fetch_intraday(date_str, tz, interval)
        if df.empty:
            limit = INTERVAL_HISTORY_LIMIT.get(interval, "可取得")
            print(
                f"抓不到 {date_str} 的資料。可能原因：\n"
                f"  1) 該日為週末或假日（NQ 無交易）。\n"
                f"  2) 日期超過 yfinance {interval} 約 {limit} 的可取得範圍。"
            )
            conn.close()
            return
        n = save_to_db(conn, df, interval)
        print(f"已存入資料庫 {n} 筆（表：intraday_prices, interval={interval}）")

    # 60分K 等週期一律顯示整日（忽略時間區間）
    if forces_all_day(interval):
        start_time = end_time = ""
        print(f"{interval_label(interval)}：顯示整日資料")

    # 依時間區間過濾（存進資料庫的是整日資料，僅顯示時才篩選）
    if start_time and end_time:
        before = len(df)
        df = filter_time_range(df, start_time, end_time)
        print(f"時間區間 {start_time}~{end_time}：保留 {len(df)}/{before} 根")
        if df.empty:
            print("此時間區間內沒有 K 棒，請放寬區間或確認交易時段。")
            conn.close()
            return

    print_ohlc_summary(df, interval)
    conn.close()

    if savefig or show:
        plot_candles(df, date_str, tz, savefig=savefig, show=show,
                     color_scheme=color_scheme, annotate=annotate,
                     use_adjust=use_adjust, interval=interval)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="抓取小那(NQ)15/60分K，存入SQLite並繪製K線圖"
    )
    parser.add_argument(
        "--date", help="交易日期 YYYY-MM-DD（不給則互動輸入）"
    )
    parser.add_argument(
        "--interval", choices=list(SUPPORTED_INTERVALS), default=DEFAULT_INTERVAL,
        help="K線週期：15m（預設）或 60m",
    )
    parser.add_argument("--tz", default=DEFAULT_TZ, help=f"時區（預設 {DEFAULT_TZ}）")
    parser.add_argument("--save", help="輸出圖檔路徑，例如 nq_min_k.png")
    parser.add_argument("--no-show", action="store_true", help="不開視窗顯示圖")
    parser.add_argument(
        "--from-db", action="store_true", help="只從資料庫讀取，不重新抓取"
    )
    parser.add_argument(
        "--colors", choices=["taiwan", "western"], default=DEFAULT_COLOR_SCHEME,
        help="顏色慣例：taiwan=漲紅跌綠（預設）, western=漲綠跌紅",
    )
    parser.add_argument(
        "--no-annotate", action="store_true",
        help="不在每根K棒標註開/高/低/收",
    )
    parser.add_argument(
        "--no-adjust-text", action="store_true",
        help="關閉 adjustText 自動避讓（預設開啟），改用較快的規則式排版",
    )
    parser.add_argument(
        "--start-time", default=DEFAULT_START_TIME,
        help=f"顯示時間區間起（當地時區，HH:MM，預設 {DEFAULT_START_TIME}）",
    )
    parser.add_argument(
        "--end-time", default=DEFAULT_END_TIME,
        help=f"顯示時間區間迄（當地時區，HH:MM，預設 {DEFAULT_END_TIME}）",
    )
    parser.add_argument(
        "--all-day", action="store_true",
        help="顯示整日全部 K 棒（忽略 --start-time/--end-time）",
    )
    args = parser.parse_args()

    date_str = args.date
    if not date_str:
        date_str = input("請輸入交易日期 (YYYY-MM-DD): ").strip()

    # 驗證日期格式
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        print("日期格式錯誤，請用 YYYY-MM-DD，例如 2026-06-19")
        return

    run(
        date_str=date_str,
        tz=args.tz,
        savefig=args.save,
        show=not args.no_show,
        from_db=args.from_db,
        color_scheme=args.colors,
        annotate=not args.no_annotate,
        use_adjust=not args.no_adjust_text,
        interval=args.interval,
        start_time="" if args.all_day else args.start_time,
        end_time="" if args.all_day else args.end_time,
    )


if __name__ == "__main__":
    main()
