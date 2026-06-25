"""
S3 同步：把本機 SQLite 資料庫與 S3 物件雙向同步。

設計重點（安全性優先）：
- 認證一律走 boto3 預設憑證鏈（在 AWS 上即 IAM instance role），
  程式與設定檔「絕不」寫入任何 access key / secret，金鑰不進版控。
- 上傳前先用 SQLite Online Backup API 複製出一份「一致快照」再上傳，
  避免把寫入中的半成品（含 WAL 未 checkpoint 的狀態）傳上去。
- 純由環境變數設定；未設定 S3_BUCKET 時所有操作變成 no-op，
  方便本機開發時不依賴 S3。

環境變數：
  S3_BUCKET   目標 bucket 名稱；未設定時停用同步（no-op）。
  S3_DB_KEY   物件 key，預設 "stock_data.db"。
  DB_PATH     本機資料庫路徑，預設 "stock_data.db"。
  S3_SSE      伺服器端加密演算法，預設 "AES256"（設為空字串可停用）。

CLI（供 Beanstalk prestop hook / 排程使用）：
  python s3_sync.py download   # 啟動時把 S3 的 db 抓下來
  python s3_sync.py upload     # 結束/部署前把本機 db 傳上去
"""

import os
import sqlite3
import sys
import tempfile
import threading

DEFAULT_DB_KEY = "stock_data.db"
DEFAULT_DB_PATH = "stock_data.db"
DEFAULT_SSE = "AES256"
DEFAULT_FLUSH_INTERVAL = 1800   # 背景定時上傳間隔（秒）；預設 30 分鐘


def _config():
    """讀取環境設定。未設定 S3_BUCKET 回傳 None（代表停用同步）。"""
    bucket = os.environ.get("S3_BUCKET", "").strip()
    if not bucket:
        return None
    return {
        "bucket": bucket,
        "key": os.environ.get("S3_DB_KEY", DEFAULT_DB_KEY).strip() or DEFAULT_DB_KEY,
        "db_path": os.environ.get("DB_PATH", DEFAULT_DB_PATH).strip() or DEFAULT_DB_PATH,
        "sse": os.environ.get("S3_SSE", DEFAULT_SSE).strip(),
    }


def is_enabled() -> bool:
    """是否已設定 S3 同步。"""
    return _config() is not None


def _client():
    """建立 S3 client（憑證走 IAM role / 預設憑證鏈）。"""
    import boto3  # 延遲匯入：本機未裝 boto3 也能在停用同步時正常啟動
    return boto3.client("s3")


def download_db() -> bool:
    """從 S3 下載資料庫覆蓋本機檔。

    成功回傳 True；未啟用同步或 S3 上尚無此物件（首次部署）回傳 False，
    讓應用程式以本機既有或全新的空資料庫啟動。
    """
    cfg = _config()
    if cfg is None:
        print("[s3_sync] 未設定 S3_BUCKET，略過下載（使用本機資料庫）。")
        return False

    from botocore.exceptions import ClientError

    client = _client()
    # 先下載到同目錄暫存檔再原子性 rename，避免下載中斷留下半截檔案
    db_path = cfg["db_path"]
    db_dir = os.path.dirname(os.path.abspath(db_path)) or "."
    fd, tmp_path = tempfile.mkstemp(dir=db_dir, suffix=".s3dl")
    os.close(fd)
    try:
        client.download_file(cfg["bucket"], cfg["key"], tmp_path)
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code", "")
        os.remove(tmp_path)
        if code in ("404", "NoSuchKey", "NoSuchBucket"):
            print(f"[s3_sync] S3 尚無 {cfg['key']}，以本機資料庫啟動。")
            return False
        raise
    os.replace(tmp_path, db_path)
    print(f"[s3_sync] 已從 s3://{cfg['bucket']}/{cfg['key']} 下載到 {db_path}")
    return True


def _make_snapshot(src_path: str, dst_path: str) -> bool:
    """用 SQLite Online Backup API 把 src 複製成一致快照 dst。

    回傳是否成功（來源檔不存在時回傳 False）。
    """
    if not os.path.exists(src_path):
        return False
    src = sqlite3.connect(src_path)
    dst = sqlite3.connect(dst_path)
    try:
        src.backup(dst)            # 取得一致快照（會處理鎖與 WAL）
    finally:
        dst.close()
        src.close()
    return True


def upload_db() -> bool:
    """把本機資料庫的一致快照上傳到 S3。

    成功回傳 True；未啟用同步或本機無資料庫檔回傳 False。
    """
    cfg = _config()
    if cfg is None:
        print("[s3_sync] 未設定 S3_BUCKET，略過上傳。")
        return False

    db_path = cfg["db_path"]
    if not os.path.exists(db_path):
        print(f"[s3_sync] 本機無 {db_path}，略過上傳。")
        return False

    db_dir = os.path.dirname(os.path.abspath(db_path)) or "."
    fd, snap_path = tempfile.mkstemp(dir=db_dir, suffix=".s3snap")
    os.close(fd)
    try:
        if not _make_snapshot(db_path, snap_path):
            print(f"[s3_sync] 無法建立 {db_path} 的快照，略過上傳。")
            return False
        extra = {}
        if cfg["sse"]:
            extra["ServerSideEncryption"] = cfg["sse"]
        client = _client()
        # use_threads=False：在呼叫端執行緒同步上傳，不開執行緒池。
        # 這讓「程序結束時(atexit)上傳」也能運作——此時直譯器已在關閉，
        # 無法再排程新的執行緒(否則會 cannot schedule new futures)。
        from boto3.s3.transfer import TransferConfig
        client.upload_file(snap_path, cfg["bucket"], cfg["key"], ExtraArgs=extra,
                           Config=TransferConfig(use_threads=False))
    finally:
        if os.path.exists(snap_path):
            os.remove(snap_path)
    print(f"[s3_sync] 已上傳 {db_path} 至 s3://{cfg['bucket']}/{cfg['key']}")
    return True


# ---------------------------------------------------------------------------
# 背景定時 flush：把「請求路徑上的上傳」改成非同步，避免拖慢使用者回應。
#
# 設計：請求寫入資料庫後呼叫 mark_dirty() 只設旗標（極快、不碰網路）；
# 另一條背景執行緒每 interval 秒檢查一次，有 dirty 才上傳。如此使用者的
# 回應時間完全不含 S3 上傳。應用程式結束時再用 flush_now_if_dirty() 做
# 「最後一次 flush」，補上自上次定時上傳後不到一個間隔的新資料。
# ---------------------------------------------------------------------------
_dirty = threading.Event()
_flush_stop = threading.Event()
_flush_thread = None
_flush_lock = threading.Lock()   # 確保同一時間只有一個上傳在進行


def mark_dirty() -> None:
    """標記資料庫有未上傳的變更（請求寫入 DB 後呼叫，極快）。"""
    _dirty.set()


def flush_now_if_dirty() -> bool:
    """若有未上傳的變更則立即上傳一次；回傳是否實際上傳。

    先清旗標再上傳：上傳期間若有新寫入會重新設 dirty，留待下次處理，
    避免漏傳。上傳失敗則把 dirty 設回去，下個週期重試。
    """
    if not is_enabled() or not _dirty.is_set():
        return False
    with _flush_lock:
        _dirty.clear()
        try:
            return upload_db()
        except Exception as exc:           # 上傳失敗：保留 dirty 待重試
            _dirty.set()
            print(f"[s3_sync] 定時上傳失敗（將於下個週期重試）：{exc}")
            return False


def _flush_loop(interval: float) -> None:
    # 用 Event.wait 當可中斷的 sleep；停止旗標一設立即醒來
    while not _flush_stop.wait(interval):
        flush_now_if_dirty()


def start_background_flush(interval: float = None) -> bool:
    """啟動背景定時 flush 執行緒（daemon）。未啟用 S3 時不啟動。"""
    global _flush_thread
    if not is_enabled():
        return False
    if _flush_thread is not None and _flush_thread.is_alive():
        return True
    if interval is None:
        interval = float(os.environ.get("S3_FLUSH_INTERVAL", DEFAULT_FLUSH_INTERVAL))
    _flush_stop.clear()
    _flush_thread = threading.Thread(
        target=_flush_loop, args=(interval,), name="s3-flush", daemon=True
    )
    _flush_thread.start()
    print(f"[s3_sync] 背景定時 flush 已啟動（每 {interval:g} 秒，有變更才上傳）")
    return True


def stop_background_flush() -> None:
    """停止背景 flush 執行緒（測試或手動關閉用）。"""
    _flush_stop.set()


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    action = argv[0] if argv else ""
    if action == "download":
        download_db()
    elif action == "upload":
        upload_db()
    else:
        print(__doc__)
        print("用法： python s3_sync.py [download|upload]", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
