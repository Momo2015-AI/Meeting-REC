"""meeting-listener 主入口：会议实时监听与翻译（本地管线）。

用法：
    python run.py                      # 悬浮字幕窗模式
    python run.py --no-ui              # 无界面模式（控制台输出）
    python run.py --no-ui --duration 60
    python run.py --source microphone  # 用麦克风采集（外部声音）
    python run.py --translate          # 启动即开启翻译（默认按需，启动不翻译）
    python run.py --list-devices       # 列出输出/环录/输入设备
"""
from __future__ import annotations

import argparse
import io
import os
import queue as queue_mod
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def _ensure_stdout() -> None:
    """保证 print() 不会因缺少控制台而崩溃。

    pythonw.exe 是 GUI 子系统程序，没有 stdout/stderr；此时 print() 会抛
    AttributeError 导致进程立刻退出（表现为"启动了但马上消失"）。
    这里把标准流替换为 devnull 句柄，使无控制台启动也能正常工作。
    """
    for name in ("stdout", "stderr"):
        if getattr(sys, name, None) is None:
            try:
                setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
            except Exception:  # noqa: BLE001
                setattr(sys, name, io.StringIO())


_ensure_stdout()

from src.config import load_config  # noqa: E402
from src.transcriber import MeetingTranscriber  # noqa: E402


def _resolve_config_path(explicit: str) -> Path:
    """选择要加载的配置文件。

    优先级：命令行显式指定 > 本机私有配置 config.local.toml > 通用模板 config.toml。
    config.local.toml 用于存放本机专有的端点/模型/密钥路径，不进入版本库。
    """
    if explicit:
        return Path(explicit).resolve()
    root = Path(__file__).resolve().parent
    local = root / "config.local.toml"
    if local.is_file():
        return local
    return root / "config.toml"


def main() -> int:
    ap = argparse.ArgumentParser(description="会议实时监听与翻译（本地管线）")
    ap.add_argument("--config", default="", help="配置文件路径（默认自动选择 config.local.toml > config.toml）")
    ap.add_argument("--no-ui", action="store_true", help="无界面模式（控制台输出）")
    ap.add_argument("--duration", type=float, default=0, help="运行秒数，0=持续直到 Ctrl+C")
    ap.add_argument("--list-devices", action="store_true", help="列出音频输出与输入设备")
    ap.add_argument("--source", default="", choices=("loopback", "microphone", "both"),
                    help="覆盖配置中的采集源：loopback=系统声音 / microphone=麦克风 / both=两者混音")
    ap.add_argument("--translate", dest="translate", action="store_true",
                    default=None, help="启动即开启翻译（覆盖 [translate] start_on）")
    ap.add_argument("--no-translate", dest="translate", action="store_false",
                    help="启动时不翻译，只显示识别文字（默认行为）")
    args = ap.parse_args()

    if args.list_devices:
        from src.capture import list_devices

        info = list_devices()
        print("== 输出设备（环录来源） ==")
        for name, _id in info["speakers"]:
            print(f"  [输出] {name}")
        print("== Loopback 环录设备 ==")
        for name, _id in info["loopbacks"]:
            print(f"  [环录] {name}")
        print("== 输入设备（麦克风） ==")
        for name, _id in info["microphones"]:
            print(f"  [麦克风] {name}")
        return 0

    cfg = load_config(_resolve_config_path(args.config))
    if args.source:
        cfg.audio.source = args.source
    if args.translate is not None:
        cfg.translate.start_on = args.translate
    print(f"[init] 配置文件：{_resolve_config_path(args.config).name}")
    print(f"[init] 识别模型：{cfg.asr.model_dir}")
    print(f"[init] 语种方向：{cfg.asr.source_lang.upper()} → {cfg.translate.target_lang.upper()}"
          f"（自动中英识别：{'开' if cfg.asr.auto_lang else '关'}）")
    print(f"[init] 音频来源：{cfg.audio.source}")
    print(f"[init] 翻译开关：{'开启' if cfg.translate.start_on else '关闭（按需翻译）'}")
    print(f"[init] 翻译后端：{cfg.translate.backend} {cfg.translate.base_url} "
          f"model={cfg.translate.model} (enabled={cfg.translate.enabled})")
    print(f"[init] 停止后自动总结：{'开启' if cfg.summary.enabled else '关闭'}")
    print(f"[init] 采集方式：手动点击「开始」后才监听系统音频")
    t = MeetingTranscriber(cfg)

    # 翻译后端预检：放到后台线程，避免拖慢窗口弹出。
    # 超时给 8s（默认 3s 对慢响应后端偏紧）；即便预检失败也不会永久停用翻译，
    # 运行期首句仍会真实重试（见 Translator.preflight 注释）。
    # ★ 按需翻译默认关闭时**完全跳过预检**：用户没要译文，就不该发出任何
    #   请求（连探测也不发）。等他点「翻译」按钮后，首句会真实重试并自愈。
    def _preflight() -> None:
        if not t.translate_on:
            msg = "按需翻译未开启，已跳过后端预检"
            t.translate_status = msg
            t.events.put(("preflight", True, msg))
            print(f"[init] {msg}（开启翻译后首句会真实重试）")
            return
        ok, msg = t.translator.preflight(timeout=8.0)
        t.translate_status = msg
        t.events.put(("preflight", ok, msg))
        print(f"[init] 翻译预检：{msg}")
        if not ok:
            print("[warn] 翻译预检未通过，将在首句翻译时实际重试（识别不受影响）")
        else:
            if "ModelNotOpen" in msg:
                print("[hint] 火山方舟部分模型尚未开通："
                      "打开 https://console.volcengine.com/ark → 开通管理 → 开通模型"
                      "（开通即送免费额度），然后运行 python scan_ark_all.py")
            print(f"[init] 当前生效后端：{t.translator.active_backend}")

    threading.Thread(target=_preflight, name="preflight", daemon=True).start()

    if args.no_ui:
        t.start()
        print("[run] 无界面模式已启动，Ctrl+C 停止；输出目录："
              f"{t.session_dir}")
        try:
            deadline = time.time() + args.duration if args.duration > 0 else None
            while True:
                _drain_console(t)
                if deadline is not None and time.time() > deadline:
                    break
                time.sleep(0.1)
        except KeyboardInterrupt:
            print("\n[run] 收到中断，正在收尾……")
        finally:
            if cfg.summary.enabled and t.translator.enabled and t.running:
                print("\n[run] 正在生成会议总结（读取 MD → LLM → 写回）……")
            t.stop(wait_summary=True)
            if cfg.summary.enabled and t.translator.enabled:
                print(f"[run] 总结已写入：{t.transcript_path}")
        return 0

    from src.ui import SubtitleWindow

    if _bump_existing_window():
        print("[run] 检测到已运行的字幕窗，已将其调至前台，本次启动退出。")
        time.sleep(0.8)   # 给 print 一点落盘时间（pythonw 无控制台时无害）
        return 0

    SubtitleWindow(cfg, t).run()
    return 0


def _drain_console(t: MeetingTranscriber) -> None:
    try:
        while True:
            ev = t.events.get_nowait()
            if ev[0] == "final":
                print(f"[{ev[1]}] {ev[2]}")
            elif ev[0] == "trans":
                print(f"         → {ev[2]}")
            elif ev[0] == "partial":
                print(f"\r… {ev[1][:70]:<70}", end="", flush=True)
            elif ev[0] == "summary":
                print("\n===== 会议总结 =====")
                print(ev[1])
                print("====================")
            elif ev[0] == "error":
                print(f"\n[error] {ev[1]}")
            elif ev[0] == "note":
                print(f"\n[note] {ev[1]}")
            elif ev[0] == "route":
                _, degraded, backend, model = ev
                print(f"\n[route] {'降级' if degraded else '恢复'}：{backend}/{model}")
            elif ev[0] == "trstatus":
                _, ok, reason = ev
                print(f"\n[status] 翻译{'可用' if ok else '已停用'}：{reason}")
            elif ev[0] == "lang":
                _, _det, _tgt, det_label, tgt_label = ev
                print(f"\n[lang] 识别语种：{det_label} → {tgt_label}")
            elif ev[0] == "trswitch":
                print(f"\n[translate] {'已开启翻译' if ev[1] else '已关闭翻译（仅显示原文）'}")
            elif ev[0] == "source":
                print(f"\n[source] 音频源已切换：{ev[1]}（{ev[2]}）")
    except queue_mod.Empty:
        pass


def _bump_existing_window() -> bool:
    """已有实例时，自动把旧进程的字幕窗拉到前台并退出本次启动。

    EnumWindows 按标题精确匹配 tk 主窗口「会议实时字幕」（UI 模式独有标题，
    排除总结子窗等），找到后 SW_RESTORE + SetForegroundWindow。
    """
    try:
        import ctypes
        from ctypes import wintypes as wt

        user32 = ctypes.windll.user32
        old_last_error = ctypes.get_last_error()
        found = []

        @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        def _enum(hwnd, _lp):
            buf = ctypes.create_unicode_buffer(32)
            user32.GetWindowTextW(hwnd, buf, 32)
            if buf.value == "会议实时字幕":
                found.append(hwnd)
                return 0
            return 1

        user32.EnumWindows(_enum, 0)
        ctypes.set_last_error(old_last_error)
        if not found:
            return False
        hwnd = found[0]
        user32.ShowWindow(hwnd, 9)          # SW_RESTORE
        user32.SetForegroundWindow(hwnd)    # 置顶已由窗口自身 attributes 保证
        return True
    except Exception:  # noqa: BLE001
        return False


if __name__ == "__main__":
    raise SystemExit(main())
