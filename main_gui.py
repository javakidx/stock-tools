#!/usr/bin/env python3
"""
台股相關性分析 GUI 主程式
使用 Tkinter 建立圖形化介面
"""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import sqlite3
import threading
from datetime import datetime
from database import StockDatabase
from correlation_engine import CorrelationEngine
from data_updater import DataUpdater
from tpex_updater import TPEXUpdater
from stock_list import get_sample_stocks
import nq_min_k


class CustomButton(tk.Frame):
    """自訂按鈕類別，支援自訂背景色"""

    def __init__(self, parent, text, command, bg="#2c3e50", fg="white", **kwargs):
        super().__init__(parent, bg=bg, **kwargs)

        self.command = command
        self.bg_normal = bg
        self.bg_hover = "#34495e"
        self.bg_active = "#1a252f"
        self.fg = fg

        # 建立按鈕標籤
        self.label = tk.Label(
            self,
            text=text,
            bg=bg,
            fg=fg,
            font=("Arial", 11, "bold"),
            padx=20,
            pady=8,
            cursor="hand2"
        )
        self.label.pack()

        # 綁定事件
        self.label.bind("<Button-1>", self._on_click)
        self.label.bind("<Enter>", self._on_enter)
        self.label.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)

    def _on_click(self, event):
        """點擊事件"""
        self.label.config(bg=self.bg_active)
        self.config(bg=self.bg_active)
        self.after(100, lambda: self._reset_color())
        if self.command:
            self.command()

    def _on_enter(self, event):
        """滑鼠進入"""
        self.label.config(bg=self.bg_hover)
        self.config(bg=self.bg_hover)

    def _on_leave(self, event):
        """滑鼠離開"""
        self._reset_color()

    def _reset_color(self):
        """重置顏色"""
        self.label.config(bg=self.bg_normal)
        self.config(bg=self.bg_normal)

    def config_state(self, state):
        """設定按鈕狀態"""
        if state == tk.DISABLED:
            self.label.config(bg="#95a5a6", cursor="arrow")
            self.config(bg="#95a5a6")
            self.label.unbind("<Button-1>")
            self.unbind("<Button-1>")
        else:
            self.label.config(bg=self.bg_normal, cursor="hand2")
            self.config(bg=self.bg_normal)
            self.label.bind("<Button-1>", self._on_click)
            self.bind("<Button-1>", self._on_click)


class StockCorrelationApp:
    """股票相關性分析應用程式"""

    def __init__(self, root):
        """初始化應用程式"""
        self.root = root
        self.root.title("台股相關性分析系統")
        self.root.geometry("1000x800")

        # 初始化資料庫
        self.db = StockDatabase()
        self.updater = DataUpdater(self.db)
        self.engine = CorrelationEngine(self.db, self.updater)
        self.tpex_updater = TPEXUpdater(self.db)

        # NQ 分頁用：圖表畫布與目前資料
        self.nq_canvas = None
        self.nq_df = None
        self.nq_interval = nq_min_k.DEFAULT_INTERVAL

        # 建立 UI
        self.create_widgets()

    def create_widgets(self):
        """建立 UI 元件"""
        # 標題
        title_frame = tk.Frame(self.root, bg="#2c3e50", height=60)
        title_frame.pack(fill=tk.X)

        title_label = tk.Label(
            title_frame,
            text="台股相關性分析系統",
            font=("Arial", 20, "bold"),
            bg="#2c3e50",
            fg="white"
        )
        title_label.pack(pady=15)

        # 分頁容器
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill=tk.BOTH, expand=True)

        corr_tab = tk.Frame(self.notebook)
        nq_tab = tk.Frame(self.notebook)
        self.notebook.add(corr_tab, text="相關性分析")
        self.notebook.add(nq_tab, text="NQ 分K")

        # 狀態列
        self.status_label = tk.Label(
            self.root,
            text="就緒",
            font=("Arial", 9),
            bg="#ecf0f1",
            anchor=tk.W,
            padx=10
        )
        self.status_label.pack(side=tk.BOTTOM, fill=tk.X)

        self._build_correlation_tab(corr_tab)
        self._build_nq_tab(nq_tab)

        # 啟動時預設顯示 NQ 分K 分頁
        self.notebook.select(nq_tab)

    def _build_correlation_tab(self, parent):
        """建立『相關性分析』分頁"""
        # 主要內容區
        main_frame = tk.Frame(parent, padx=20, pady=20)
        main_frame.pack(fill=tk.BOTH, expand=True)

        # 查詢區
        query_frame = tk.LabelFrame(main_frame, text="相關性查詢", padx=10, pady=10)
        query_frame.pack(fill=tk.X, pady=(0, 10))

        # 股票代碼輸入
        input_frame = tk.Frame(query_frame)
        input_frame.pack(fill=tk.X, pady=5)

        tk.Label(
            input_frame,
            text="股票代碼 1:",
            font=("Arial", 11)
        ).pack(side=tk.LEFT, padx=5)

        self.symbol1_entry = tk.Entry(input_frame, font=("Arial", 11), width=12)
        self.symbol1_entry.pack(side=tk.LEFT, padx=5)

        tk.Label(
            input_frame,
            text="股票代碼 2:",
            font=("Arial", 11)
        ).pack(side=tk.LEFT, padx=15)

        self.symbol2_entry = tk.Entry(input_frame, font=("Arial", 11), width=12)
        self.symbol2_entry.pack(side=tk.LEFT, padx=5)

        tk.Label(
            input_frame,
            text="(例如: 2330, 2317)",
            font=("Arial", 9),
            fg="gray"
        ).pack(side=tk.LEFT, padx=5)

        self.analyze_btn = CustomButton(
            input_frame,
            text="計算相關係數",
            command=self.analyze_correlation,
            bg="#2c3e50",
            fg="white"
        )
        self.analyze_btn.pack(side=tk.LEFT, padx=10)

        # 結果顯示區
        result_frame = tk.LabelFrame(main_frame, text="分析結果", padx=10, pady=10)
        result_frame.pack(fill=tk.BOTH, expand=True)

        # 建立結果顯示標籤
        self.result_text = tk.Text(
            result_frame,
            font=("Courier New", 12),
            height=15,
            wrap=tk.WORD,
            state=tk.DISABLED
        )
        self.result_text.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

    def _build_nq_tab(self, parent):
        """建立『NQ 15分K』分頁"""
        main_frame = tk.Frame(parent, padx=20, pady=20)
        main_frame.pack(fill=tk.BOTH, expand=True)

        # 查詢區
        query_frame = tk.LabelFrame(main_frame, text="小那 (NQ) 15 分K 查詢",
                                    padx=10, pady=10)
        query_frame.pack(fill=tk.X, pady=(0, 10))

        input_frame = tk.Frame(query_frame)
        input_frame.pack(fill=tk.X, pady=5)

        tk.Label(input_frame, text="交易日期:",
                 font=("Arial", 11)).pack(side=tk.LEFT, padx=5)

        self.nq_date_entry = tk.Entry(input_frame, font=("Arial", 11), width=12)
        self.nq_date_entry.insert(0, datetime.now().strftime("%Y-%m-%d"))
        self.nq_date_entry.pack(side=tk.LEFT, padx=5)

        tk.Label(input_frame, text="週期:",
                 font=("Arial", 11)).pack(side=tk.LEFT, padx=(15, 5))

        self.nq_interval_combo = ttk.Combobox(
            input_frame, font=("Arial", 11), width=8, state="readonly",
            values=["1分K", "5分K", "15分K", "30分K", "60分K"],
        )
        self.nq_interval_combo.set("15分K")
        self.nq_interval_combo.pack(side=tk.LEFT, padx=5)

        tk.Label(input_frame, text="時區:",
                 font=("Arial", 11)).pack(side=tk.LEFT, padx=(15, 5))

        self.nq_tz_combo = ttk.Combobox(
            input_frame, font=("Arial", 11), width=18, state="readonly",
            values=["Asia/Taipei", "America/New_York", "America/Chicago", "UTC"],
        )
        self.nq_tz_combo.set("Asia/Taipei")
        self.nq_tz_combo.pack(side=tk.LEFT, padx=5)

        tk.Label(input_frame, text="(YYYY-MM-DD，近約60天)",
                 font=("Arial", 9), fg="gray").pack(side=tk.LEFT, padx=5)

        self.nq_fetch_btn = CustomButton(
            input_frame,
            text="抓取並繪圖",
            command=self.fetch_nq_chart,
            bg="#16a085",
            fg="white",
        )
        self.nq_fetch_btn.pack(side=tk.LEFT, padx=10)

        # 第二排：顯示時間區間（當地時區）
        time_frame = tk.Frame(query_frame)
        time_frame.pack(fill=tk.X, pady=5)

        tk.Label(time_frame, text="時間區間:",
                 font=("Arial", 11)).pack(side=tk.LEFT, padx=5)

        self.nq_start_entry = tk.Entry(time_frame, font=("Arial", 11), width=7)
        self.nq_start_entry.insert(0, nq_min_k.DEFAULT_START_TIME)
        self.nq_start_entry.pack(side=tk.LEFT, padx=2)

        tk.Label(time_frame, text="～", font=("Arial", 11)).pack(side=tk.LEFT)

        self.nq_end_entry = tk.Entry(time_frame, font=("Arial", 11), width=7)
        self.nq_end_entry.insert(0, nq_min_k.DEFAULT_END_TIME)
        self.nq_end_entry.pack(side=tk.LEFT, padx=2)

        self.nq_allday_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            time_frame, text="整日 (忽略區間)",
            variable=self.nq_allday_var, font=("Arial", 10),
        ).pack(side=tk.LEFT, padx=10)

        tk.Label(time_frame, text="(HH:MM，當地時區，預設台灣晚上 7~11 點)",
                 font=("Arial", 9), fg="gray").pack(side=tk.LEFT, padx=5)

        # 第三排：顏色慣例與標註選項
        option_frame = tk.Frame(query_frame)
        option_frame.pack(fill=tk.X, pady=5)

        tk.Label(option_frame, text="顏色慣例:",
                 font=("Arial", 11)).pack(side=tk.LEFT, padx=5)

        self.nq_color_combo = ttk.Combobox(
            option_frame, font=("Arial", 11), width=20, state="readonly",
            values=["台灣 (漲紅跌綠)", "國際 (漲綠跌紅)"],
        )
        self.nq_color_combo.set("台灣 (漲紅跌綠)")
        self.nq_color_combo.pack(side=tk.LEFT, padx=5)

        self.nq_annotate_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            option_frame, text="標註每根開/高/低/收 (亮橘色)",
            variable=self.nq_annotate_var, font=("Arial", 10),
        ).pack(side=tk.LEFT, padx=15)

        self.nq_adjust_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            option_frame, text="自動避讓標籤 (adjustText，較慢)",
            variable=self.nq_adjust_var, font=("Arial", 10),
        ).pack(side=tk.LEFT, padx=5)

        # 重畫鈕：改了顏色/標註後不必重抓，直接用現有資料重繪
        self.nq_redraw_btn = CustomButton(
            option_frame, text="套用設定重畫",
            command=self.redraw_nq_chart, bg="#2c3e50", fg="white",
        )
        self.nq_redraw_btn.pack(side=tk.LEFT, padx=10)

        # 匯出目前圖檔
        self.nq_export_btn = CustomButton(
            option_frame, text="匯出圖檔",
            command=self.export_nq_chart, bg="#8e44ad", fg="white",
        )
        self.nq_export_btn.pack(side=tk.LEFT, padx=5)

        # OHLC 摘要列
        self.nq_summary_label = tk.Label(
            main_frame, text="尚未查詢", font=("Courier New", 12),
            anchor=tk.W, justify=tk.LEFT,
        )
        self.nq_summary_label.pack(fill=tk.X, pady=(0, 10))

        # 圖表容器（可捲動：圖變寬時用捲軸左右/上下平移檢視）
        chart_outer = tk.LabelFrame(main_frame, text="K 線圖", bg="#131722")
        chart_outer.pack(fill=tk.BOTH, expand=True)

        self.nq_scroll_canvas = tk.Canvas(chart_outer, bg="#131722",
                                          highlightthickness=0)
        nq_hbar = ttk.Scrollbar(chart_outer, orient=tk.HORIZONTAL,
                                command=self.nq_scroll_canvas.xview)
        nq_vbar = ttk.Scrollbar(chart_outer, orient=tk.VERTICAL,
                                command=self.nq_scroll_canvas.yview)
        self.nq_scroll_canvas.configure(xscrollcommand=nq_hbar.set,
                                        yscrollcommand=nq_vbar.set)
        nq_hbar.pack(side=tk.BOTTOM, fill=tk.X)
        nq_vbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.nq_scroll_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.nq_chart_frame = self.nq_scroll_canvas  # 圖表內嵌的母容器
        self.nq_chart_window = None

    def fetch_nq_chart(self):
        """抓取 NQ K 線並在分頁中繪製 K 線圖"""
        date_str = self.nq_date_entry.get().strip()
        tz = self.nq_tz_combo.get().strip() or nq_min_k.DEFAULT_TZ
        interval = self._nq_interval()
        label = nq_min_k.interval_label(interval)

        try:
            datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            messagebox.showwarning("警告", "日期格式錯誤，請用 YYYY-MM-DD")
            return

        def fetch_thread():
            try:
                self.status_label.config(text=f"正在抓取 NQ {date_str} 的 {label}...")
                self.root.update()

                conn = sqlite3.connect(nq_min_k.DB_PATH)
                nq_min_k.init_intraday_table(conn)
                df = nq_min_k.fetch_intraday(date_str, tz, interval)
                if df is None or df.empty:
                    conn.close()
                    self.status_label.config(text="查無資料")
                    messagebox.showinfo(
                        "查無資料",
                        f"抓不到 {date_str} 的{label}資料。\n"
                        "可能為週末/假日，或超過 yfinance 可取得的歷史範圍。",
                    )
                    return
                n = nq_min_k.save_to_db(conn, df, interval)
                conn.close()

                self.nq_df = df
                self.nq_interval = interval
                self.root.after(0, lambda: self._render_nq_chart(df, date_str, tz, n))
            except Exception as e:
                self.status_label.config(text=f"抓取失敗: {e}")
                self.root.after(0, lambda: messagebox.showerror("錯誤", f"抓取失敗: {e}"))
            finally:
                self.root.after(0, lambda: self.nq_fetch_btn.config_state(tk.NORMAL))

        self.nq_fetch_btn.config_state(tk.DISABLED)
        threading.Thread(target=fetch_thread, daemon=True).start()

    def _nq_color_scheme(self):
        """把下拉選單的顯示文字轉成 nq_min_k 用的 color_scheme 值。"""
        return "western" if self.nq_color_combo.get().startswith("國際") else "taiwan"

    def _nq_time_range(self):
        """回傳要顯示的時間區間 (start, end)；勾選『整日』則回傳 ('','')。"""
        if self.nq_allday_var.get():
            return "", ""
        return self.nq_start_entry.get().strip(), self.nq_end_entry.get().strip()

    def _nq_interval(self):
        """把週期下拉選單轉成 yfinance 代號，例如 '15分K'->'15m'。"""
        text = self.nq_interval_combo.get()
        for code, label in nq_min_k.SUPPORTED_INTERVALS.items():
            if text == label:
                return code
        return nq_min_k.DEFAULT_INTERVAL

    def redraw_nq_chart(self):
        """用目前已抓的資料 + 最新顏色/標註設定重畫（不重新連網抓取）。"""
        if self.nq_df is None:
            messagebox.showinfo("提示", "請先按『抓取並繪圖』取得資料。")
            return
        date_str = self.nq_date_entry.get().strip()
        tz = self.nq_tz_combo.get().strip() or nq_min_k.DEFAULT_TZ
        self._render_nq_chart(self.nq_df, date_str, tz, saved_count=None)

    def export_nq_chart(self):
        """把目前畫面上的 K 線圖匯出成圖檔（PNG/PDF/SVG）。"""
        if self.nq_canvas is None:
            messagebox.showinfo("提示", "請先按『抓取並繪圖』產生圖表再匯出。")
            return

        date_str = self.nq_date_entry.get().strip()
        k = nq_min_k.interval_short(self.nq_interval)   # 15K / 60K
        default_name = f"NQ_{k}_{date_str}.png" if date_str else f"NQ_{k}.png"
        path = filedialog.asksaveasfilename(
            title="匯出圖檔",
            initialfile=default_name,
            defaultextension=".png",
            filetypes=[("PNG 圖檔", "*.png"), ("PDF 文件", "*.pdf"),
                       ("SVG 向量圖", "*.svg"), ("所有檔案", "*.*")],
        )
        if not path:   # 使用者取消
            return

        try:
            self.nq_canvas.figure.savefig(
                path, dpi=150, facecolor="#131722", bbox_inches="tight"
            )
            self.status_label.config(text=f"已匯出圖檔：{path}")
            messagebox.showinfo("匯出完成", f"圖檔已存到：\n{path}")
        except Exception as e:
            self.status_label.config(text=f"匯出失敗: {e}")
            messagebox.showerror("錯誤", f"匯出失敗: {e}")

    def _render_nq_chart(self, df, date_str, tz, saved_count):
        """把圖表畫到分頁（需在主執行緒呼叫）"""
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

        # 依使用者選的時間區間過濾（self.nq_df 永遠是整日資料，僅顯示時篩選）
        start, end = self._nq_time_range()
        # 60分K 等週期一律顯示整日（忽略時間區間）
        if nq_min_k.forces_all_day(self.nq_interval):
            start, end = "", ""
        if start and end:
            try:
                plot_df = nq_min_k.filter_time_range(df, start, end)
            except Exception:
                messagebox.showwarning("警告", "時間格式錯誤，請用 HH:MM，例如 19:00")
                return
            if plot_df is None or plot_df.empty:
                self.status_label.config(text="此時間區間無資料")
                messagebox.showinfo(
                    "提示", f"時間區間 {start}～{end} 內沒有 K 棒，請放寬區間。")
                return
        else:
            plot_df = df
        df = plot_df

        s = nq_min_k.day_ohlc(df)
        rng = "整日" if not (start and end) else f"{start}～{end}"
        self.nq_summary_label.config(
            text=(f"{rng}  共 {s['bars']} 根  |  開 {s['open']:,.2f}   "
                  f"高 {s['high']:,.2f}   低 {s['low']:,.2f}   "
                  f"收 {s['close']:,.2f}")
        )

        # 移除舊圖
        if self.nq_canvas is not None:
            self.nq_canvas.get_tk_widget().destroy()
            self.nq_canvas = None
        if self.nq_chart_window is not None:
            self.nq_scroll_canvas.delete(self.nq_chart_window)
            self.nq_chart_window = None

        fig = nq_min_k.build_figure(
            df, date_str, tz,
            color_scheme=self._nq_color_scheme(),
            annotate=self.nq_annotate_var.get(),
            use_adjust=self.nq_adjust_var.get(),
            interval=self.nq_interval,
        )
        self.nq_canvas = FigureCanvasTkAgg(fig, master=self.nq_scroll_canvas)
        self.nq_canvas.draw()
        widget = self.nq_canvas.get_tk_widget()
        # 把圖嵌進捲動畫布；圖比視窗寬/高時可用捲軸平移
        self.nq_chart_window = self.nq_scroll_canvas.create_window(
            (0, 0), window=widget, anchor="nw")
        widget.update_idletasks()
        self.nq_scroll_canvas.configure(
            scrollregion=self.nq_scroll_canvas.bbox("all"))

        if saved_count is None:
            self.status_label.config(text="已套用新設定重畫")
        else:
            self.status_label.config(text=f"完成！已存入資料庫 {saved_count} 筆")

    def analyze_correlation(self):
        """分析股票相關性"""
        symbol1 = self.symbol1_entry.get().strip()
        symbol2 = self.symbol2_entry.get().strip()

        if not symbol1 or not symbol2:
            messagebox.showwarning("警告", "請輸入兩個股票代碼")
            return

        if symbol1 == symbol2:
            messagebox.showwarning("警告", "兩個股票代碼不能相同")
            return

        def analyze_thread():
            try:
                self.status_label.config(text=f"正在計算 {symbol1} 與 {symbol2} 的相關係數...")
                self.root.update()

                # 執行相關性分析
                result = self.engine.calculate_two_stocks_correlation(symbol1, symbol2)

                # 顯示結果
                self.display_result(result)

                self.status_label.config(text="計算完成！")

            except ValueError as e:
                self.status_label.config(text=f"錯誤: {str(e)}")
                messagebox.showerror("錯誤", str(e))

            except Exception as e:
                self.status_label.config(text=f"計算失敗: {str(e)}")
                messagebox.showerror("錯誤", f"計算失敗: {str(e)}")
            finally:
                self.analyze_btn.config_state(tk.NORMAL)

        self.analyze_btn.config_state(tk.DISABLED)

        thread = threading.Thread(target=analyze_thread, daemon=True)
        thread.start()

    def display_result(self, result):
        """顯示分析結果"""
        self.result_text.config(state=tk.NORMAL)
        self.result_text.delete(1.0, tk.END)

        # 標題
        self.result_text.insert(tk.END, "=" * 60 + "\n")
        self.result_text.insert(tk.END, "          台股相關性分析結果\n")
        self.result_text.insert(tk.END, "=" * 60 + "\n\n")

        # 股票資訊
        self.result_text.insert(tk.END, "股票資訊\n")
        self.result_text.insert(tk.END, "-" * 60 + "\n")
        self.result_text.insert(tk.END, f"股票 1: {result['symbol1']}")
        if result['name1']:
            self.result_text.insert(tk.END, f" ({result['name1']})")
        self.result_text.insert(tk.END, "\n")

        self.result_text.insert(tk.END, f"股票 2: {result['symbol2']}")
        if result['name2']:
            self.result_text.insert(tk.END, f" ({result['name2']})")
        self.result_text.insert(tk.END, "\n\n")

        # 相關係數
        self.result_text.insert(tk.END, "相關係數\n")
        self.result_text.insert(tk.END, "-" * 60 + "\n")
        self.result_text.insert(tk.END, f"120 日相關係數: {result['corr_120']:>8.4f}\n")
        self.result_text.insert(tk.END, f" 60 日相關係數: {result['corr_60']:>8.4f}\n")
        self.result_text.insert(tk.END, f" 20 日相關係數: {result['corr_20']:>8.4f}\n\n")

        # 相關性說明
        self.result_text.insert(tk.END, "相關性說明\n")
        self.result_text.insert(tk.END, "-" * 60 + "\n")

        corr_120_strength = self.engine.format_correlation_strength(result['corr_120'])
        corr_60_strength = self.engine.format_correlation_strength(result['corr_60'])
        corr_20_strength = self.engine.format_correlation_strength(result['corr_20'])

        self.result_text.insert(tk.END, f"120 日: {corr_120_strength}\n")
        self.result_text.insert(tk.END, f" 60 日: {corr_60_strength}\n")
        self.result_text.insert(tk.END, f" 20 日: {corr_20_strength}\n\n")

        # 說明
        self.result_text.insert(tk.END, "=" * 60 + "\n")
        self.result_text.insert(tk.END, "註:\n")
        self.result_text.insert(tk.END, "  1.0 = 完全正相關\n")
        self.result_text.insert(tk.END, "  0.0 = 無相關\n")
        self.result_text.insert(tk.END, " -1.0 = 完全負相關\n")
        self.result_text.insert(tk.END, "=" * 60 + "\n")

        self.result_text.config(state=tk.DISABLED)

    def on_closing(self):
        """視窗關閉時的處理"""
        self.db.close()
        self.root.destroy()


def main():
    """主程式入口"""
    root = tk.Tk()
    app = StockCorrelationApp(root)
    root.protocol("WM_DELETE_WINDOW", app.on_closing)
    root.mainloop()


if __name__ == "__main__":
    main()
