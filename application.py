"""
Flask 入口（AWS Elastic Beanstalk Python 平台預設載入 application:application）。

方案 A：沿用既有 mplfinance 繪圖，後端把 K 線圖存成 PNG 以 <img> 回傳；
相關係數則回傳 JSON。所有商業邏輯重用既有模組（nq_min_k / correlation_engine）。

啟動流程：模組載入時先呼叫 s3_sync.download_db() 把 S3 上的資料庫抓下來，
之後所有讀寫都用本機這份。對應的「結束時上傳」由 Beanstalk 的
.platform/hooks/prestop 鉤子在實例停止前呼叫 s3_sync.upload_db()。
"""

import atexit
import io
import os
import sqlite3

# matplotlib 必須在無頭環境用 Agg backend，且設定可寫的設定目錄
os.environ.setdefault("MPLCONFIGDIR", "/tmp/mpl")
import matplotlib  # noqa: E402
matplotlib.use("Agg")

from flask import (  # noqa: E402
    Flask, jsonify, render_template, request, send_file,
)

import nq_min_k  # noqa: E402
import s3_sync   # noqa: E402

# ── 啟動：先把資料庫從 S3 下載到本機，再啟動背景定時 flush ──────────
# （Beanstalk 實例磁碟是短暫的，重新部署/縮容會消失，故每次啟動先還原）
try:
    s3_sync.download_db()
except Exception as exc:  # 下載失敗不阻擋啟動，退回本機/空資料庫
    print(f"[application] S3 下載失敗，改用本機資料庫：{exc}")
# 背景定時把有變更的資料庫上傳到 S3（不在請求路徑上，故不影響回應時間）
s3_sync.start_background_flush()

application = Flask(__name__)
app = application  # 慣用別名


# ── 結束：做「最後一次 flush」──────────────────────────────────────
# 背景定時 flush 已負責平時的上傳，這裡只在「自上次上傳後又有新資料」
# (dirty)時補傳最後不到一個間隔的變更；若定時 flush 已傳過則為 no-op，
# 不會重複上傳。本機 Ctrl+C(SIGINT)正常退出即觸發；gunicorn worker
# 結束時亦會觸發。（雲端 Beanstalk 另有 prestop hook 作為保險。）
def _upload_db_on_exit() -> None:
    if not s3_sync.is_enabled():
        return
    try:
        if s3_sync.flush_now_if_dirty():
            print("[application] 結束前已上傳最後變更到 S3")
    except Exception as exc:
        print(f"[application] 結束上傳失敗：{exc}")


atexit.register(_upload_db_on_exit)


# ---------------------------------------------------------------------------
# NQ 分K：產生 PNG
# ---------------------------------------------------------------------------
def _render_nq_figure(date_str, interval, start_time, end_time, color_scheme):
    """載入或抓取資料、過濾時間區間後回傳 matplotlib Figure；無資料回傳 None。"""
    conn = sqlite3.connect(nq_min_k.DB_PATH)
    try:
        nq_min_k.init_intraday_table(conn)
        df = nq_min_k.load_from_db(conn, date_str, nq_min_k.DEFAULT_TZ, interval)
        if df.empty:
            df = nq_min_k.fetch_intraday(date_str, nq_min_k.DEFAULT_TZ, interval)
            if df.empty:
                return None
            nq_min_k.save_to_db(conn, df, interval)
            s3_sync.mark_dirty()   # 寫入了新資料：標記待背景 flush（不在此處上傳）
    finally:
        conn.close()

    if nq_min_k.forces_all_day(interval):
        start_time = end_time = ""
    if start_time and end_time:
        df = nq_min_k.filter_time_range(df, start_time, end_time)
    if df.empty:
        return None

    return nq_min_k.build_figure(
        df, date_str, nq_min_k.DEFAULT_TZ,
        color_scheme=color_scheme, interval=interval,
    )


@app.route("/")
def index():
    return render_template(
        "index.html",
        intervals=nq_min_k.SUPPORTED_INTERVALS,
        default_interval=nq_min_k.DEFAULT_INTERVAL,
        default_start=nq_min_k.DEFAULT_START_TIME,
        default_end=nq_min_k.DEFAULT_END_TIME,
    )


@app.route("/nq.png")
def nq_png():
    date_str = request.args.get("date", "").strip()
    interval = request.args.get("interval", nq_min_k.DEFAULT_INTERVAL).strip()
    start_time = request.args.get("start", nq_min_k.DEFAULT_START_TIME).strip()
    end_time = request.args.get("end", nq_min_k.DEFAULT_END_TIME).strip()
    allday = request.args.get("allday", "").lower() in ("1", "true", "on", "yes")
    color_scheme = request.args.get("colors", nq_min_k.DEFAULT_COLOR_SCHEME).strip()

    if interval not in nq_min_k.SUPPORTED_INTERVALS:
        return _error_image("週期參數錯誤", 400)
    if allday:
        start_time = end_time = ""

    try:
        fig = _render_nq_figure(date_str, interval, start_time, end_time, color_scheme)
    except Exception as exc:
        return _error_image(f"產生圖表失敗：{exc}", 500)

    if fig is None:
        return _error_image(
            f"{date_str or '該日期'} 找不到 {interval} 資料（假日／超出 yfinance "
            f"{nq_min_k.INTERVAL_HISTORY_LIMIT.get(interval, '')}範圍／此區間無 K 棒）",
            404,
        )

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, facecolor="#131722", bbox_inches="tight")
    import matplotlib.pyplot as plt
    plt.close(fig)
    buf.seek(0)
    return send_file(buf, mimetype="image/png")


def _error_image(message: str, status: int):
    """把錯誤訊息畫成一張深色 PNG 回傳（方便直接放在 <img>）。"""
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(10, 2.4), facecolor="#131722")
    ax.set_facecolor("#131722")
    ax.axis("off")
    ax.text(0.5, 0.5, message, color="#ef5350", ha="center", va="center",
            wrap=True, fontsize=11)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=120, facecolor="#131722", bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    resp = send_file(buf, mimetype="image/png")
    resp.status_code = status
    return resp


# ---------------------------------------------------------------------------
# 相關係數查詢
# ---------------------------------------------------------------------------
@app.route("/api/correlation")
def api_correlation():
    symbol1 = request.args.get("symbol1", "").strip()
    symbol2 = request.args.get("symbol2", "").strip()
    if not symbol1 or not symbol2:
        return jsonify(error="請輸入兩檔股票代碼"), 400

    from database import StockDatabase
    from correlation_engine import CorrelationEngine
    from data_updater import DataUpdater

    try:
        with StockDatabase(nq_min_k.DB_PATH) as db:
            engine = CorrelationEngine(db, DataUpdater(db))
            result = engine.calculate_two_stocks_correlation(symbol1, symbol2)
            result["strength_120"] = engine.format_correlation_strength(result["corr_120"])
            result["strength_60"] = engine.format_correlation_strength(result["corr_60"])
            result["strength_20"] = engine.format_correlation_strength(result["corr_20"])
        s3_sync.mark_dirty()   # 計算過程可能抓取並寫入股價，標記待背景 flush
        return jsonify(result)
    except ValueError as exc:
        return jsonify(error=str(exc)), 404
    except Exception as exc:
        return jsonify(error=f"計算失敗：{exc}"), 500


@app.route("/healthz")
def healthz():
    """健康檢查（Beanstalk / Load Balancer 用）。"""
    return jsonify(status="ok", s3_sync=s3_sync.is_enabled())


if __name__ == "__main__":
    # 本機開發用；正式環境由 gunicorn 載入 application:application。
    # SIGTERM(kill)預設不會觸發 atexit，這裡轉成正常退出，讓結束上傳也會跑。
    import signal
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(SystemExit(0)))
    # 關閉自動重載(use_reloader=False)：避免改檔重載時重複觸發結束上傳。
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
        debug=True,
        use_reloader=False,
    )
