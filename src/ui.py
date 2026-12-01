"""tkinter 置顶悬浮字幕窗（深/浅色可切换，四层布局，可拖动，Esc 退出）。

四层布局（自上而下）：
  1. 状态条   —— 采集状态、语种方向、翻译徽标、降级徽标、主题切换
  2. 设置条   —— 音频源 / 引擎 / 翻译开关 / 重识别 / 目录 / 清屏 / 开始
  3. 字幕区   —— 中间结果行 + 原文/译文正文（中央「开始」引导层盖在其上）
  4. 底栏     —— 会话输出目录 + 操作提示

翻译开启时原文/译文成对显示；按需翻译关闭时只显示识别原文。
主题通过状态条右侧按钮热切换，无需重启；配色取自模块级 THEMES。
"""
from __future__ import annotations

import os
import queue as queue_mod
import re
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from .capture import SOURCES, SOURCE_LABELS
from .transcriber import MeetingTranscriber

# 提示里的 JSON 错误体（火山方舟等会回一整段）在界面上一律折叠掉
_JSON_BLOB = re.compile(r"\{[^{}]*\}")

# ---------------- 主题配色 ----------------
# dark = GitHub Dark 系；light = GitHub Light 系。键在两套里必须一一对应，
# _apply_theme() 按键全量重刷控件，缺键会在切换时报 KeyError。
THEMES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#17191d",          # 窗口底色（字幕区）
        "surface": "#1f2328",     # 状态条 / 设置条
        "surface2": "#24292f",    # 底栏、输入控件
        "border": "#30363d",      # 分隔线 / 描边
        "fg": "#e6edf3",          # 主文本（原文）
        "fg_dim": "#8b949e",      # 次要文本（中间结果）
        "fg_muted": "#6e7681",    # 弱化文本（底栏提示）
        "accent": "#58a6ff",
        "trans": "#f0f6fc",       # 译文（加粗）
        "success": "#3fb950",
        "warn": "#d29922",
        "err": "#f85149",
        "btn_bg": "#2d333b",
        "btn_fg": "#c9d1d9",
        "btn_active": "#373f47",
        "primary": "#238636",     # 开始 / 翻译开
        "primary_active": "#2ea043",
        "stop": "#da3633",        # 停止
    },
    "light": {
        "bg": "#f6f8fa",
        "surface": "#ffffff",
        "surface2": "#eef1f4",
        "border": "#d7dde3",
        "fg": "#1f2328",
        "fg_dim": "#59636e",
        "fg_muted": "#8c959f",
        "accent": "#0969da",
        "trans": "#0550ae",
        "success": "#1a7f37",
        "warn": "#9a6700",
        "err": "#cf222e",
        "btn_bg": "#eaeef2",
        "btn_fg": "#1f2328",
        "btn_active": "#dde3e9",
        "primary": "#1f883d",
        "primary_active": "#1a7f37",
        "stop": "#cf222e",
    },
}

FONT = "Microsoft YaHei"
FONT_MONO = "Consolas"


def _brief_msg(text: str, limit: int = 90) -> str:
    """压掉错误 JSON、合并空白并截断，保证提示条最多一行多。"""
    s = _JSON_BLOB.sub("", text or "")
    s = " ".join(s.split())
    s = s.replace("：；", "；").replace("（）", "")
    return s if len(s) <= limit else s[:limit] + "…"

# 引擎展示信息：键=引擎名，值=(按钮文案, 菜单说明)
ENGINES: dict[str, tuple[str, str]] = {
    "vosk": ("Vosk", "流式逐词 · 轻量 · 无 ABI 约束"),
    "sensevoice": ("SenseVoice", "块级整句 · 更准 · 停顿即断句"),
}

# 音频源展示标签（键与 capture.SOURCES 一致）
SOURCE_OPTIONS: dict[str, str] = {
    "loopback": "系统声音",
    "microphone": "麦克风",
    "both": "系统+麦克风",
}


class SubtitleWindow:
    def __init__(self, cfg, transcriber: MeetingTranscriber):
        self.cfg = cfg
        self.t = transcriber
        self._partial = ""
        self._drag = {"x": 0, "y": 0}
        self._anchors: dict[int, str] = {}
        self._cleared = 0
        self._started_once = False     # 是否已经开过一场（决定中央提示是否还显示）
        self._last_state = "init"      # 主题切换时按最后状态重刷按钮/徽标
        # 引擎切换结果队列：后台线程投递，UI 主线程消费（tkinter 非线程安全）
        self._engine_result: "queue_mod.Queue[tuple]" = queue_mod.Queue()
        # 音频源切换结果队列（设备枚举可能耗时，同样放后台线程）
        self._source_result: "queue_mod.Queue[tuple]" = queue_mod.Queue()
        # 翻译后端可用性（预检结果到达前先乐观显示为可用）
        self._tr_ok = True
        self._source_switching = False

        theme = getattr(cfg.ui, "theme", "dark")
        self._theme_name = theme if theme in THEMES else "dark"

        self.root = tk.Tk()
        self.root.title("会议实时字幕")
        self.root.geometry(f"{cfg.ui.width}x{cfg.ui.height}+80+120")
        self.root.minsize(720, 240)
        self.root.attributes("-topmost", bool(cfg.ui.always_on_top))
        self.root.attributes("-alpha", float(cfg.ui.opacity))
        self.root.configure(bg=self._p()["bg"])
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Escape>", lambda e: self._on_close())
        self._build()
        self._apply_theme()
        # 不自动开始：等用户点「开始」才采集系统音频
        if getattr(cfg.ui, "autostart", False):
            self.root.after(150, self._toggle)
        self.root.after(80, self._poll)

    # ---------------- 主题 ----------------

    def _p(self) -> dict[str, str]:
        """当前主题色板。"""
        return THEMES[self._theme_name]

    def _toggle_theme(self) -> None:
        """深 / 浅色热切换：重建配色并全量重刷控件，不中断采集。"""
        self._theme_name = "light" if self._theme_name == "dark" else "dark"
        self._apply_theme()

    def _style_comboboxes(self) -> None:
        """下拉框是 ttk 控件，配色走 Style；弹出列表用 option_add 传色。"""
        p = self._p()
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:  # noqa: BLE001
            pass
        style.configure(
            "TCombobox",
            fieldbackground=p["surface2"], background=p["btn_bg"],
            foreground=p["fg"], arrowcolor=p["fg_dim"],
            bordercolor=p["border"], lightcolor=p["surface2"],
            darkcolor=p["surface2"], borderwidth=1, padding=2)
        style.map(
            "TCombobox",
            fieldbackground=[("disabled", p["surface"]), ("readonly", p["surface2"])],
            foreground=[("disabled", p["fg_muted"])],
            arrowcolor=[("disabled", p["fg_muted"])])
        self.root.option_add("*TCombobox*Listbox.background", p["surface2"])
        self.root.option_add("*TCombobox*Listbox.foreground", p["fg"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", p["primary"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
        self.root.option_add("*TCombobox*Listbox.font", (FONT, 9))

    def _apply_theme(self) -> None:
        """把当前色板刷到全部控件上（构建后首次调用 + 每次主题切换）。"""
        p = self._p()
        self.root.configure(bg=p["bg"])
        # 状态条
        for w in (self.bar, self.status, self.lang_lbl, self.tr_lbl,
                  self.degrade_lbl):
            try:
                w.configure(bg=p["surface"])
            except Exception:  # noqa: BLE001
                pass
        self.status.configure(fg=p["fg_dim"])
        self.lang_lbl.configure(fg=p["accent"])
        self.theme_btn.configure(
            text="🌙 深色" if self._theme_name == "dark" else "☀ 浅色",
            bg=p["surface"], fg=p["fg_dim"], activebackground=p["btn_active"])
        self._refresh_tr_badge()
        # 分隔线
        for sep in (self.sep1, self.sep2, self.sep3):
            sep.configure(bg=p["border"])
        # 设置条
        for w in (self.bar2, self.src_cap, self.eng_cap, self.hint_lbl):
            try:
                w.configure(bg=p["surface"])
            except Exception:  # noqa: BLE001
                pass
        self.src_cap.configure(fg=p["fg_muted"])
        self.eng_cap.configure(fg=p["fg_muted"])
        self.hint_lbl.configure(fg=p["fg_dim"])
        for b in (self.clear_btn, self.dir_btn, self.rs_btn):
            b.configure(bg=p["btn_bg"], fg=p["btn_fg"],
                        activebackground=p["btn_active"], activeforeground=p["btn_fg"])
        self._style_comboboxes()
        self._refresh_tr_button()
        self._set_state(self._last_state)
        # 字幕区
        self.partial_lbl.configure(bg=p["bg"], fg=p["fg_dim"])
        self.text.configure(bg=p["bg"], fg=p["fg"])
        self.text.tag_config("orig", foreground=p["fg"])
        self.text.tag_config("trans", foreground=p["trans"])
        self.text.tag_config("err", foreground=p["err"])
        self.text.tag_config("note", foreground=p["warn"])
        # 中央引导层
        for w in (self.start_overlay, self.start_tip):
            w.configure(bg=p["bg"])
        self.start_tip.configure(fg=p["fg_dim"])
        self.start_big.config(bg=p["primary"], activebackground=p["primary_active"])
        # 底栏
        self.bottom.configure(bg=p["surface2"])
        self.session_lbl.configure(bg=p["surface2"], fg=p["fg_muted"])
        self.tip_lbl.configure(bg=p["surface2"], fg=p["fg_muted"])

    # ---------------- 界面构建 ----------------

    def _build(self) -> None:
        p = self._p()

        # ---- 第 1 层：状态条 ----
        self.bar = tk.Frame(self.root, bg=p["surface"])
        self.bar.pack(fill="x", side="top")
        self.status = tk.Label(self.bar, text="● 待开始", fg=p["fg_dim"], bg=p["surface"],
                               font=(FONT, 10, "bold"))
        self.status.pack(side="left", padx=(12, 4), pady=6)
        self.lang_lbl = tk.Label(
            self.bar,
            text=f"AUTO → {self.cfg.translate.target_lang.upper()}",
            fg=p["accent"], bg=p["surface"], font=(FONT_MONO, 9))
        self.lang_lbl.pack(side="left", padx=8)
        # 翻译后端状态徽标（预检结果在启动后异步到达，这里先显示占位）
        tr_ok = self.t.translator.enabled and self.t.translate_on
        self.tr_lbl = tk.Label(
            self.bar,
            text=("翻译已就绪" if tr_ok else "仅转写"),
            fg=(p["success"] if tr_ok else p["warn"]), bg=p["surface"],
            font=(FONT, 9))
        self.tr_lbl.pack(side="left", padx=2)
        # 降级徽标：仅在翻译路线偏离首选时出现，常驻显示当前后端/模型。
        self.degrade_lbl = tk.Label(self.bar, text="", fg=p["warn"], bg=p["surface"],
                                    font=(FONT, 9))
        self.degrade_lbl.pack(side="left", padx=2)
        # 主题切换：状态条右侧，深/浅一键互换
        self.theme_btn = tk.Label(self.bar, text="🌙 深色", fg=p["fg_dim"], bg=p["surface"],
                                  font=(FONT, 9), cursor="hand2", padx=10)
        self.theme_btn.pack(side="right", padx=8)
        self.theme_btn.bind("<Button-1>", lambda e: self._toggle_theme())
        for w in (self.bar, self.status, self.lang_lbl, self.tr_lbl, self.degrade_lbl):
            w.bind("<ButtonPress-1>", self._press)
            w.bind("<B1-Motion>", self._motion)

        self.sep1 = tk.Frame(self.root, height=1, bg=p["border"])
        self.sep1.pack(fill="x", side="top")

        # ---- 第 2 层：设置条 ----
        self.bar2 = tk.Frame(self.root, bg=p["surface"])
        self.bar2.pack(fill="x", side="top")
        self.src_cap = tk.Label(self.bar2, text="音源", fg=p["fg_muted"], bg=p["surface"],
                                font=(FONT, 9))
        self.src_cap.pack(side="left", padx=(12, 2))
        self._source_label_by_name = {s: SOURCE_OPTIONS.get(s, SOURCE_LABELS[s])
                                      for s in SOURCES}
        self._source_name_by_label = {v: k for k, v in
                                      self._source_label_by_name.items()}
        self.source_var = tk.StringVar(
            value=self._source_label_by_name.get(self.t.audio_source,
                                                 self.t.audio_source))
        self.source_btn = ttk.Combobox(
            self.bar2, textvariable=self.source_var, state="readonly", width=13,
            values=[self._source_label_by_name[s] for s in SOURCES],
            font=(FONT, 9))
        self.source_btn.pack(side="left", padx=2, pady=4)
        self.source_btn.bind("<<ComboboxSelected>>", self._on_source_pick)
        self.eng_cap = tk.Label(self.bar2, text="引擎", fg=p["fg_muted"], bg=p["surface"],
                                font=(FONT, 9))
        self.eng_cap.pack(side="left", padx=(10, 2))
        # 识别引擎切换：下拉菜单，常驻显示当前引擎。
        # 采集中禁用（识别器正被采集线程调用，换掉会撕裂状态）。
        # 注意：下拉框的值是**展示标签**（Vosk / SenseVoice），
        # 与内部引擎名（vosk / sensevoice）一一映射，绝不能混用——
        # 混用会让初值不在选项列表里，tkinter 下拉框会显示成空。
        self.engine_var = tk.StringVar(
            value=ENGINES.get(self.t.engine, (self.t.engine, ""))[0])
        self.engine_btn = ttk.Combobox(
            self.bar2, textvariable=self.engine_var, state="readonly", width=12,
            values=[ENGINES.get(e, (e, ""))[0] for e in ENGINES],
            font=(FONT, 9))
        self.engine_btn.pack(side="left", padx=2, pady=4)
        self.engine_btn.bind("<<ComboboxSelected>>", self._on_engine_pick)
        self._engine_name_by_label = {
            ENGINES[e][0]: e for e in ENGINES
        }
        self._engine_label_by_name = {e: ENGINES[e][0] for e in ENGINES}
        self.hint_lbl = tk.Label(self.bar2, text="", fg=p["fg_dim"], bg=p["surface"],
                                 font=(FONT, 9))
        self.hint_lbl.pack(side="left", padx=10)
        # 右侧操作区：翻译开关 → 重识别 → 打开目录 → 清屏 → 开始/停止
        self.tr_btn = tk.Button(self.bar2, text="", command=self._toggle_translate,
                                relief="flat", font=(FONT, 9, "bold"),
                                padx=12, cursor="hand2")
        self.tr_btn.pack(side="right", padx=(4, 12), pady=3)
        self.rs_btn = tk.Button(self.bar2, text="重识别", command=self._rescore,
                                bg=p["btn_bg"], fg=p["btn_fg"], relief="flat",
                                font=(FONT, 9, "italic"), cursor="hand2")
        self.rs_btn.pack(side="right", padx=3, pady=4)
        self.dir_btn = tk.Button(self.bar2, text="打开目录", command=self._open_dir,
                                 bg=p["btn_bg"], fg=p["btn_fg"], relief="flat",
                                 font=(FONT, 9), cursor="hand2")
        self.dir_btn.pack(side="right", padx=3, pady=4)
        # 清屏：只清除界面显示，不影响已落盘的 MD 文档
        self.clear_btn = tk.Button(self.bar2, text="清屏", command=self._clear_screen,
                                   bg=p["btn_bg"], fg=p["btn_fg"], relief="flat",
                                   font=(FONT, 9), cursor="hand2")
        self.clear_btn.pack(side="right", padx=3, pady=4)
        self.btn = tk.Button(self.bar2, text="▶ 开始", command=self._toggle,
                             bg=p["primary"], fg="#ffffff", relief="flat",
                             font=(FONT, 10, "bold"), padx=14, cursor="hand2")
        self.btn.pack(side="right", padx=6, pady=4)
        self._refresh_tr_button()
        for w in (self.bar2, self.hint_lbl):
            w.bind("<ButtonPress-1>", self._press)
            w.bind("<B1-Motion>", self._motion)

        self.sep2 = tk.Frame(self.root, height=1, bg=p["border"])
        self.sep2.pack(fill="x", side="top")

        # ---- 第 3 层：字幕区 ----
        self.partial_lbl = tk.Label(self.root, text="", fg=p["fg_dim"], bg=p["bg"],
                                    font=(FONT, self.cfg.ui.font_size - 1, "italic"),
                                    anchor="w", padx=12)
        self.partial_lbl.pack(fill="x", side="top")

        self.text = tk.Text(self.root, bg=p["bg"], fg=p["fg"], bd=0, relief="flat",
                            font=(FONT, self.cfg.ui.font_size),
                            wrap="word", state="disabled", padx=12, pady=4,
                            spacing1=2, spacing3=3)
        self.text.pack(fill="both", expand=True, side="top")
        self.text.tag_config("orig", foreground=p["fg"])
        self.text.tag_config("trans", foreground=p["trans"],
                             font=(FONT, self.cfg.ui.font_size, "bold"))
        self.text.tag_config("err", foreground=p["err"])
        self.text.tag_config("note", foreground=p["warn"])

        # 中央「开始」引导层：未点击开始前盖在字幕区上方，明确告知需手动启动
        self.start_overlay = tk.Frame(self.root, bg=p["bg"])
        self.start_overlay.place(relx=0.5, rely=0.5, anchor="center")
        self.start_tip = tk.Label(self.start_overlay, text="点击「开始」后开始监听音频",
                                  fg=p["fg_dim"], bg=p["bg"], font=(FONT, 10))
        self.start_tip.pack(pady=(0, 8))
        self.start_big = tk.Button(self.start_overlay, text="▶  开始", command=self._toggle,
                                   bg=p["primary"], fg="#ffffff", relief="flat",
                                   activebackground=p["primary_active"],
                                   font=(FONT, 13, "bold"), padx=30, pady=10,
                                   cursor="hand2")
        self.start_big.pack()

        # side="bottom" 时先 pack 的贴最底边：底栏最底、分隔线压在其上方
        self.bottom = tk.Frame(self.root, bg=p["surface2"], height=24)
        self.bottom.pack(fill="x", side="bottom")
        self.bottom.pack_propagate(False)
        self.session_lbl = tk.Label(self.bottom, text="", fg=p["fg_muted"],
                                    bg=p["surface2"], font=(FONT_MONO, 8), anchor="w")
        self.session_lbl.pack(side="left", padx=10)
        self.tip_lbl = tk.Label(self.bottom, text="Esc 退出 · 拖动顶栏移动窗口",
                                fg=p["fg_muted"], bg=p["surface2"], font=(FONT, 8))
        self.tip_lbl.pack(side="right", padx=10)

        self.sep3 = tk.Frame(self.root, height=1, bg=p["border"])
        self.sep3.pack(fill="x", side="bottom")

    # ---------------- 交互 ----------------

    def _press(self, e) -> None:
        self._drag = {"x": e.x, "y": e.y}

    def _motion(self, e) -> None:
        x = self.root.winfo_x() + e.x - self._drag["x"]
        y = self.root.winfo_y() + e.y - self._drag["y"]
        self.root.geometry(f"+{x}+{y}")

    def _on_engine_pick(self, _event=None) -> None:
        """引擎下拉框选中 → 切换识别引擎。

        SenseVoice 首次加载要读模型（数秒），必须放后台线程，否则窗口会假死。
        切换成功后同步更新下拉框显示；失败则回滚到原引擎并把原因写入提示区。
        """
        label = self.engine_var.get()
        engine = self._engine_name_by_label.get(label)
        if engine is None or engine == self.t.engine:
            return
        if self.t.running:
            self._append("采集中无法切换引擎，请先停止采集", "note")
            self.engine_var.set(self._engine_label_by_name.get(self.t.engine, self.t.engine))
            return
        self.engine_btn.config(state="disabled")
        self._append(f"正在切换到 {engine} 引擎…", "note")

        def work() -> None:
            ok, msg = self.t.switch_engine(engine)
            # 结果经队列回主线程——**不能**在工作线程里直接调 root.after：
            # tkinter 不是线程安全的，跨线程注册 after 会抛
            # "main thread is not in main loop"，且在部分场景下直接崩进程。
            self._engine_result.put((engine, ok, msg))

        import threading as _threading

        _threading.Thread(target=work, daemon=True).start()

    def _engine_switch_done(self, engine: str, ok: bool, msg: str) -> None:
        """引擎切换完成（已在 UI 主线程）。"""
        try:
            self.engine_btn.config(state="readonly")
        except Exception:  # noqa: BLE001
            pass
        # 无论成功失败，下拉框都回填为**当前真实引擎**的展示标签，
        # 绝不能让显示值与转写器实际状态不一致。
        self.engine_var.set(self._engine_label_by_name.get(self.t.engine, self.t.engine))
        if ok:
            self._append(f"✓ {msg}", "note")
        else:
            self._append(f"✗ {msg}", "err")

    def _set_engine_selectable(self, selectable: bool) -> None:
        """采集中禁用引擎下拉框，停止后恢复。"""
        try:
            self.engine_btn.config(state="readonly" if selectable else "disabled")
        except Exception:  # noqa: BLE001
            pass

    # ---------------- 按需翻译开关 ----------------

    def _refresh_tr_button(self) -> None:
        """按钮与徽标严格反映当前开关状态，不留显示/实际不一致的中间态。"""
        on = bool(self.t.translate_on)
        p = self._p()
        try:
            self.tr_btn.config(
                text="翻译：开" if on else "翻译：关",
                bg=p["primary"] if on else p["btn_bg"],
                fg="#ffffff" if on else p["btn_fg"],
                activebackground=p["primary_active"] if on else p["btn_active"])
            self.hint_lbl.config(
                text=("实时翻译已开启" if on else "仅显示识别文字，不发送翻译请求"))
        except Exception:  # noqa: BLE001
            pass
        self._refresh_tr_badge()

    def _refresh_tr_badge(self) -> None:
        """后端可用性 + 用户开关 两个维度合成顶部徽标。"""
        p = self._p()
        on = bool(self.t.translate_on) and self._tr_ok and self.t.translator.enabled
        try:
            self.tr_lbl.config(text="翻译已就绪" if on else "仅转写",
                               fg=p["success"] if on else p["warn"])
        except Exception:  # noqa: BLE001
            pass

    def _toggle_translate(self) -> None:
        """用户点「翻译」按钮：会议中途也能开/关，不重启、不影响已落盘内容。"""
        want = not self.t.translate_on
        ok, msg = self.t.set_translate(want)
        self._refresh_tr_button()
        self._append(f"{'✓' if ok else '✗'} {msg}", "note" if ok else "err")

    # ---------------- 音频源切换 ----------------

    def _set_source_selectable(self, selectable: bool) -> None:
        try:
            self.source_btn.config(state="readonly" if selectable else "disabled")
        except Exception:  # noqa: BLE001
            pass

    def _on_source_pick(self, _event=None) -> None:
        """选择音频源 → 后台线程解析设备 → 结果经队列回主线程。"""
        label = self.source_var.get()
        source = self._source_name_by_label.get(label)
        if source is None or source == self.t.audio_source:
            return
        if self.t.running:
            self._append("采集中无法切换音频源，请先停止采集", "note")
            self.source_var.set(self._source_label_by_name.get(
                self.t.audio_source, self.t.audio_source))
            return
        if self._source_switching:
            return
        self._source_switching = True
        self._set_source_selectable(False)
        self._append(f"正在切换到 {label}…", "note")

        import threading as _threading

        def work() -> None:
            ok, msg = self.t.switch_source(source)
            self._source_result.put((source, ok, msg))

        _threading.Thread(target=work, daemon=True).start()

    def _source_switch_done(self, source: str, ok: bool, msg: str) -> None:
        """音频源切换完成（已在 UI 主线程）。"""
        self._source_switching = False
        self._set_source_selectable(not self.t.running)
        # 无论成功失败都回填为真实音源，避免显示与实际不符
        self.source_var.set(self._source_label_by_name.get(
            self.t.audio_source, self.t.audio_source))
        self._append(f"{'✓' if ok else '✗'} {msg}", "note" if ok else "err")

    def _drain_source_results(self) -> None:
        try:
            while True:
                source, ok, msg = self._source_result.get_nowait()
                self._source_switch_done(source, ok, msg)
        except queue_mod.Empty:
            pass

    def _toggle(self) -> None:
        """开始 / 停止 采集。

        只有用户显式点击才会启动采集——程序启动后不碰系统音频设备。
        """
        if self.t.running:
            self.t.stop()
            self._set_state("stopped")
        else:
            self.t.start()
            self._started_once = True
            self._hide_start_overlay()
            self._set_state("running")
            self._refresh_session_label()

    def _refresh_session_label(self) -> None:
        """底栏显示本场会话的输出目录（录音/纪要落在这里）。"""
        sd = self.t.session_dir
        try:
            self.session_lbl.config(text=f"📁 {sd}" if sd else "")
        except Exception:  # noqa: BLE001
            pass

    def _hide_start_overlay(self) -> None:
        try:
            self.start_overlay.place_forget()
        except Exception:  # noqa: BLE001
            pass

    def _set_state(self, state: str) -> None:
        """统一刷新状态标签与按钮文案。"""
        self._last_state = state
        p = self._p()
        # 采集中禁止切换识别引擎与音频源（都在被采集线程占用）
        selectable = state != "running"
        self._set_engine_selectable(selectable)
        if not self._source_switching:
            self._set_source_selectable(selectable)
        try:
            if state == "running":
                self.status.config(text="● 采集中", fg=p["success"])
                self.btn.config(text="■ 停止", bg=p["stop"],
                                activebackground=p["stop"])
            elif state == "summarizing":
                self.status.config(text="● 总结中…", fg=p["warn"])
                self.btn.config(text="▶ 开始", bg=p["primary"],
                                activebackground=p["primary_active"])
            else:
                # init（尚未开过场）与 stopped 用不同色阶区分
                if state == "init":
                    self.status.config(text="● 待开始", fg=p["fg_dim"])
                else:
                    self.status.config(text="● 已停止", fg=p["err"])
                self.btn.config(text="▶ 开始", bg=p["primary"],
                                activebackground=p["primary_active"])
        except Exception:  # noqa: BLE001
            pass

    def _clear_screen(self) -> None:
        """清屏：只清除字幕窗内的显示内容。

        已落盘的 transcript.md / summary.md / meeting.wav 完全不受影响——
        文字记录仍完整保存在磁盘上。
        """
        self.text.config(state="normal")
        self.text.delete("1.0", "end")
        self.text.config(state="disabled")
        self.partial_lbl.config(text="")
        self._partial = ""
        # 锚点保留：已识别句的译文若稍后到达，仍能定位（找不到时退化为独立行显示）
        self._cleared += 1

    def _open_dir(self) -> None:
        if self.t.session_dir and self.t.session_dir.exists():
            os.startfile(str(self.t.session_dir))  # noqa: S606

    def _rescore(self) -> None:
        """一键离线重识别：whisper 重转写本次会议 WAV，产出 transcript_whisper.md。

        后台线程跑子进程，避免卡住 tkinter 主循环；运行中按钮置禁用。
        """
        import threading as _threading

        cfg = self.cfg
        if not getattr(cfg, "rescore", None) or not cfg.rescore.enabled:
            self._append("重识别未启用（config [rescore] enabled=false）", "note")
            return
        if self.t.session_dir is None or not (self.t.session_dir / "meeting.wav").is_file():
            self._append("本次会话没有录音文件（可能未开启 save_audio）", "err")
            return
        wav = self.t.session_dir / "meeting.wav"
        if getattr(self, "_rescoring", False):
            return
        self._rescoring = True
        self.rs_btn.config(text="识别中…", state="disabled")

        def work() -> None:
            import subprocess
            import sys as _sys

            script = Path(__file__).resolve().parent.parent / "scripts" / "rescore_whisper.py"
            cmd = [_sys.executable, str(script), str(wav)]
            if cfg.rescore.lang:
                cmd += ["--lang", cfg.rescore.lang]
            try:
                r = subprocess.run(cmd, capture_output=True, encoding="utf-8",
                                   errors="replace", timeout=3600)
                out = (r.stdout or "") + (r.stderr or "")
                # 事件进轮询队列，避免跨线程直接动 UI 控件
                self.t.events.put(("note", f"重识别完成：transcript_whisper.md（whisper）"
                                           f"{'；脚本提示：' + out.strip()[-160:] if r.returncode else ''}"))
            except Exception as e:  # noqa: BLE001
                self.t.events.put(("error", f"重识别失败：{e}"))
            finally:
                self._rescoring = False
                try:
                    self.root.after(0, lambda: self.rs_btn.config(
                        text="重识别", state="normal"))
                except Exception:  # noqa: BLE001
                    pass

        self._append("已启动 whisper 离线重识别（产出 transcript_whisper.md，完成后在界面提示）…", "note")
        _threading.Thread(target=work, daemon=True).start()

    def _on_close(self) -> None:
        """退出：必须等总结落盘后再销毁窗口。

        总结跑在守护线程里，若先 destroy 再退出进程，线程会被中途杀掉、
        summary 丢失。退出前同步等待（stop(wait_summary=True)）。
        另处理"已点停止但总结仍在跑"的情况。
        """
        if self.t.running:
            self.status.config(text="● 总结中…", fg=self._p()["warn"])
            self.root.update_idletasks()
            self.root.update()
            self.t.stop(wait_summary=True)
        else:
            # 已停止但总结线程可能仍在跑（守护线程会随进程被杀）
            if not self.t.wait_for_summary():
                self.status.config(text="● 等待总结…", fg=self._p()["warn"])
                self.root.update_idletasks()
                self.root.update()
                self.t.wait_for_summary()
        self.root.destroy()

    # ---------------- 总结预览窗口 ----------------
    def _show_summary(self, md: str) -> None:
        p = self._p()
        win = tk.Toplevel(self.root)
        win.title("会议总结")
        win.geometry("760x620+140+80")
        win.configure(bg=p["surface"])
        win.transient(self.root)

        head = tk.Frame(win, bg=p["surface"])
        head.pack(fill="x", side="top", padx=10, pady=(8, 4))
        tk.Label(head, text="会议总结（已写入 transcript.md）", fg=p["accent"],
                 bg=p["surface"], font=(FONT, 11, "bold")).pack(side="left")
        tk.Button(head, text="复制全文", command=lambda: self._copy(md, win),
                  bg=p["btn_bg"], fg=p["btn_fg"], relief="flat",
                  font=(FONT, 9), cursor="hand2").pack(side="right", padx=3)
        tk.Button(head, text="打开目录", command=self._open_dir, bg=p["btn_bg"],
                  fg=p["btn_fg"], relief="flat",
                  font=(FONT, 9), cursor="hand2").pack(side="right", padx=3)

        box = tk.Text(win, bg=p["surface"], fg=p["fg"], bd=0, relief="flat",
                      font=(FONT, 11), wrap="word", padx=12, pady=8,
                      spacing1=3, spacing3=3)
        sb = tk.Scrollbar(win, orient="vertical", command=box.yview)
        box.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        box.pack(fill="both", expand=True, side="top")
        box.insert("1.0", md)
        box.config(state="disabled")

    def _copy(self, text: str, win: tk.Toplevel) -> None:
        win.clipboard_clear()
        win.clipboard_append(text)
        self._append("（总结已复制到剪贴板）", "err")

    # ---------------- 事件轮询 ----------------

    def _append(self, line: str, tag: str) -> None:
        self.text.config(state="normal")
        self.text.insert("end", line + "\n", tag)
        if float(self.text.index("end-1c").split(".")[0]) > 220:
            self.text.delete("1.0", "30.0")
        self.text.see("end")
        self.text.config(state="disabled")

    def _find_anchor(self, anchor_line: str) -> str:
        """定位原文行；清屏后返回空串。"""
        return self.text.search(anchor_line, "1.0", stopindex="end")

    def _insert_after(self, anchor_line: str, line: str, tag: str) -> None:
        """把译文插入到对应原文句的正下方，保持原文—译文配对可见。"""
        self.text.config(state="normal")
        idx = self._find_anchor(anchor_line)
        if not idx:
            self.text.insert("end", line + "\n", tag)
        else:
            end_of_line = f"{idx}+1line"
            self.text.insert(end_of_line, line + "\n", tag)
        if float(self.text.index("end-1c").split(".")[0]) > 220:
            self.text.delete("1.0", "30.0")
        self.text.see("end")
        self.text.config(state="disabled")

    def _poll(self) -> None:
        try:
            while True:
                ev = self.t.events.get_nowait()
                kind = ev[0]
                if kind == "status":
                    self._set_state(ev[1])
                elif kind == "final":
                    _, ts, orig, seq = ev
                    self._partial = ""
                    self.partial_lbl.config(text="")
                    self._anchors[seq] = f"[{ts}] {orig}"
                    self._append(f"[{ts}] {orig}", "orig")
                elif kind == "trans":
                    _, ts, trans, seq = ev
                    anchor = self._anchors.get(seq)
                    if anchor and self._find_anchor(anchor):
                        self._insert_after(anchor, f"      → {trans}", "trans")
                    else:
                        # 原文已被清屏移除，译文独立成行显示
                        self._append(f"      → {trans}", "trans")
                elif kind == "summary":
                    md = ev[1]
                    self._set_state("stopped")
                    self._show_summary(md)
                elif kind == "partial":
                    self._partial = ev[1]
                    self.partial_lbl.config(text="… " + self._partial[-70:])
                elif kind == "error":
                    self._append(ev[1], "err")
                elif kind == "note":
                    # 第三位为 True 表示「只进日志、不进正文」（降级/限流细节），
                    # 正文区保持干净，状态看顶部常驻徽标即可。
                    silent = len(ev) > 2 and bool(ev[2])
                    if not silent:
                        self._append(ev[1], "note")
                elif kind == "route":
                    # 生效路线变化 → 刷新常驻降级徽标（不刷屏）
                    _, degraded, backend, model = ev
                    if degraded:
                        self.degrade_lbl.config(text=f"⚠ 降级 {backend}/{model}")
                    else:
                        self.degrade_lbl.config(text="")
                elif kind == "trstatus":
                    # 翻译被停用 → 徽标转为「仅转写」
                    _, ok, _reason = ev
                    if not ok:
                        self._tr_ok = False
                        self._refresh_tr_badge()
                elif kind == "trswitch":
                    # 翻译开关变化（也可能来自控制台/脚本）→ 同步按钮与徽标
                    self._refresh_tr_button()
                elif kind == "lang":
                    # 自动识别到本句语种 → 刷新顶部语种方向徽标
                    _, _det, _tgt, det_label, tgt_label = ev
                    self.lang_lbl.config(text=f"{det_label} → {tgt_label}")
                elif kind == "source":
                    # 音频源切换成功 → 同步下拉框与提示
                    _, src, name = ev
                    self.source_var.set(self._source_label_by_name.get(src, src))
                    self.hint_lbl.config(text=f"当前设备：{name}")
                elif kind == "preflight":
                    # 后台预检完成 → 刷新翻译徽标
                    _, ok, msg = ev
                    self._tr_ok = bool(ok)
                    self._refresh_tr_badge()
                    # 用户没开翻译时不该拿后端预检失败去打扰他
                    if not ok and self.t.translate_on:
                        self._append(f"翻译后端未就绪：{_brief_msg(msg)}", "note")
        except queue_mod.Empty:
            pass
        self._drain_engine_results()
        self._drain_source_results()
        self.root.after(80, self._poll)

    def _drain_engine_results(self) -> None:
        """消费后台线程投递的引擎切换结果（UI 主线程执行）。"""
        try:
            while True:
                engine, ok, msg = self._engine_result.get_nowait()
                self._engine_switch_done(engine, ok, msg)
        except queue_mod.Empty:
            pass

    def run(self) -> None:
        self.root.mainloop()
