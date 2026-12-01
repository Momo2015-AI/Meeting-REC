"""新增三项能力的回归测试（不依赖真实音频设备 / 真实 LLM 端点）：

1. 多音频源：loopback / microphone / both 的构造、混音、静音对齐；
2. 自动中英识别：文本判定、模型级语种标签消费、互译方向决策；
3. 按需翻译：默认关闭、开/关切换、关闭时零翻译请求、开启按方向分组。

运行：python tests/new_features_test.py
"""
from __future__ import annotations

import itertools
import queue
import shutil
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from src.asr import BilingualVoskASR  # noqa: E402
from src.capture import SOURCES, AudioCapture, LoopbackCapture  # noqa: E402
from src.config import default_config_path, load_config  # noqa: E402
from src.lang import (detect_lang, effective_target, lang_label,  # noqa: E402
                      normalize_engine_lang, source_for_prompt)
from src.transcriber import MeetingTranscriber  # noqa: E402

_results: list[tuple[bool, str]] = []


def check(cond: bool, name: str, detail: str = "") -> None:
    _results.append((bool(cond), name))
    print(f"  {'✓' if cond else '✗'} {name}" + (f" — {detail}" if detail else ""))


def base_cfg(tmp: Path):
    cfg = load_config(default_config_path(ROOT))
    cfg.translate.enabled = True
    cfg.translate.start_on = False
    cfg.translate.auto_direction = True
    cfg.translate.target_lang = "zh"
    cfg.translate.base_url = "http://127.0.0.1:1/v1"   # 不可达：确保测试不发真实请求
    cfg.translate.alt_backends = []
    cfg.asr.engine = "vosk"
    cfg.asr.alt_model_dir = ""        # 单模型，避免测试依赖第二套 Vosk 模型
    cfg.asr.auto_lang = True
    cfg.audio.save_audio = False
    cfg.output.dir = str(tmp)
    return cfg


# ---------------------------------------------------------------- 采集层

class _FakeRecorder:
    def __init__(self, blocks):
        self._it = itertools.cycle(blocks)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def record(self, numframes):
        return next(self._it)


class _FakeDevice:
    def __init__(self, value: float, frames: int = 1600):
        b = np.full((frames, 1), value, dtype=np.float32)
        self.blocks = [b]

    def recorder(self, samplerate, channels):
        return _FakeRecorder(self.blocks)


def test_capture() -> None:
    print("\n==== 1. 多音频源采集 ====")
    check(tuple(SOURCES) == ("loopback", "microphone", "both"),
          "音频源枚举完整", str(SOURCES))
    check(LoopbackCapture is AudioCapture, "旧名 LoopbackCapture 仍兼容")

    for src in SOURCES:
        cap = AudioCapture(sample_rate=16000, chunk_ms=100, source=src)
        check(cap.source == src, f"构造 source={src}", cap.source)
        check(not cap.opened, f"{src} 构造时不占用设备")

    bad = AudioCapture(source="not-exist")
    check(bad.source == "loopback", "非法音源回退到 loopback", bad.source)

    # 静音对齐：缺数据或长度不符时补齐为定长
    q: queue.Queue = queue.Queue()
    z = AudioCapture._take_block(q, 8, np, timeout=0.01)
    check(z.shape == (8,) and not z.any(), "缺数据时补静音", str(z.shape))
    q.put(np.ones(3, dtype=np.float32))
    p = AudioCapture._take_block(q, 8, np, timeout=0.01)
    check(p.shape == (8,) and p[0] == 1.0 and p[-1] == 0.0,
          "短块补齐到定长", str(p.tolist()))

    # 双路混音：0.10 + 0.20 = 0.30，输出必须是 16-bit 单声道 PCM
    cap = AudioCapture(sample_rate=16000, chunk_ms=100, source="both",
                       mic_gain=1.0, loopback_gain=1.0)
    cap._devices = {"loopback": _FakeDevice(0.10),
                    "microphone": _FakeDevice(0.20)}
    cap._device_name = "fake"
    outs: list[bytes] = []

    def on_pcm(pcm: bytes) -> None:
        outs.append(pcm)
        if len(outs) >= 3:
            cap.stop()

    th = threading.Thread(target=lambda: cap.start(on_pcm), daemon=True)
    th.start()
    th.join(timeout=5)
    check(not th.is_alive(), "both 模式能正常退出（不卡死）")
    check(len(outs) >= 3, "both 模式产出多块 PCM", str(len(outs)))
    if outs:
        samples = np.frombuffer(outs[0], dtype="<i2").astype(np.float32) / 32767.0
        check(abs(float(samples.mean()) - 0.30) < 0.01,
              "两路数值相加后混音", f"均值={samples.mean():.4f}，期望≈0.30")
        check(len(outs[0]) == 1600 * 2, "单块长度=1600 帧×2 字节", str(len(outs[0])))


# ---------------------------------------------------------------- 语种层

def test_lang() -> None:
    print("\n==== 2. 自动中英识别 ====")
    cases = [
        ("今天我们讨论储能系统的技术方案", "zh"),
        ("The BESS cabinet supports Modbus TCP and CAN", "en"),
        ("我们 review 一下 S5 的 IEC 62619 认证进度", "zh"),
        ("Please check the PCS 9567 MV DC cable spec", "en"),
        ("OK 那我们 next step 是 finalize the design", "mixed"),
        ("", "unknown"),
    ]
    for text, want in cases:
        check(detect_lang(text) == want, f"判定「{text[:22]}」→ {want}",
              detect_lang(text))

    check(effective_target("zh", "zh", True) == "en", "中文→英文（自动互译）")
    check(effective_target("en", "zh", True) == "zh", "英文→中文（保持配置）")
    check(effective_target("zh", "en", True) == "en", "中文→英文（保持配置）")
    check(effective_target("en", "en", True) == "zh", "英文→中文（自动互译）")
    check(effective_target("zh", "zh", False) == "zh",
          "关闭 auto_direction 后纯单向")
    check(effective_target("mixed", "zh", True) == "zh", "混合语种保留配置目标")
    check(source_for_prompt("zh", "en") == "zh", "prompt 源语言用检测语种")
    check(source_for_prompt("mixed", "en") == "en", "混合语种回退配置源语言")
    check(normalize_engine_lang("ZH") == "zh", "引擎标签归一化")
    check(normalize_engine_lang("nospeech") == "unknown", "无效标签→unknown")
    check(lang_label("en") == "英文", "语种中文名")

    # 双模型路由的挑选逻辑（静态方法，不需要真实模型）
    text, lang = BilingualVoskASR._choose("九个零两个一", "nine o two one o")
    check(lang == "zh" and "九" in text, "中文语音优先取中文模型结果", f"{lang}/{text}")
    text, lang = BilingualVoskASR._choose("万 贼 柔", "one zero zero zero one eight")
    check(lang == "en" and "one" in text, "英文语音优先取英文模型结果", f"{lang}/{text}")
    text, lang = BilingualVoskASR._choose("", "only english result")
    check(lang == "en", "中文模型空结果时取英文", f"{lang}/{text}")
    # 置信度主判据：纠正「中文模型把英文听成音译汉字」的典型误判
    text, lang = BilingualVoskASR._choose(
        "息肉 我 哪 植入 所以", "zero one eight zero three", 0.748, 1.0)
    check(lang == "en" and "zero" in text,
          "置信度差纠正音译汉字误判", f"{lang}/{text}")
    text, lang = BilingualVoskASR._choose(
        "今天我们讨论储能", "some noise", 1.0, 0.55)
    check(lang == "zh", "中文语音置信度高时选中文", f"{lang}/{text}")


# ---------------------------------------------------------------- 编排层

class _FakeTranslator:
    """记录调用参数，不产生网络请求。"""

    def __init__(self):
        self.enabled = True
        self.calls: list[tuple] = []

    def translate(self, text, source_lang="", context=None, target_lang=None):
        self.calls.append(("one", source_lang, target_lang, [text]))
        return f"[{target_lang}] {text}"

    def translate_batch(self, texts, source_lang="", contexts=None, target_lang=None):
        self.calls.append(("batch", source_lang, target_lang, list(texts)))
        return [f"[{target_lang}] {t}" for t in texts]


def test_transcriber(tmp: Path) -> None:
    print("\n==== 3. 按需翻译 + 音源切换 + 方向决策 ====")
    cfg = base_cfg(tmp)
    t = MeetingTranscriber(cfg, pcm_source=lambda on_pcm, on_error: None)
    t._open_session()
    t._started_at = datetime.now()

    check(t.translate_on is False, "默认关闭翻译（按需）", str(t.translate_on))
    check(t.audio_source == "loopback", "默认音源为系统声音", t.audio_source)

    # 关闭状态：final 照常落盘/发事件，但绝不进翻译队列
    t._on_final("今天我们讨论储能系统的技术方案")
    check(t.stats["finals"] == 1, "原文仍正常记录")
    check(t._trans_q.qsize() == 0, "关闭时不入翻译队列", str(t._trans_q.qsize()))
    kinds = [ev[0] for ev in list(t.events.queue)]
    check("final" in kinds and "lang" in kinds, "final 与 lang 事件均产生")
    check("trans" not in kinds, "关闭时不产生译文事件")
    lang_ev = [ev for ev in t.events.queue if ev[0] == "lang"][-1]
    check(lang_ev[1] == "zh" and lang_ev[2] == "en",
          "中文自动翻向英文", f"{lang_ev[1]}→{lang_ev[2]}")

    t._on_final("The BESS cabinet supports Modbus TCP and CAN")
    lang_ev = [ev for ev in t.events.queue if ev[0] == "lang"][-1]
    check(lang_ev[1] == "en" and lang_ev[2] == "zh",
          "英文自动翻向中文", f"{lang_ev[1]}→{lang_ev[2]}")
    check(t._trans_q.qsize() == 0, "连续两句都未触发翻译请求")

    # 开启：状态、事件、队列内容都要对
    ok, msg = t.set_translate(True)
    check(ok and t.translate_on, "可开启翻译", msg)
    check(any(ev[0] == "trswitch" and ev[1] is True
              for ev in t.events.queue), "产生 trswitch=True 事件")
    t._on_final("请确认 261kWh 柜体的认证状态")
    item = t._trans_q.get_nowait()
    check(len(item) == 6, "队列项含源语言与目标语言", str(len(item)))
    check(item[4] == "zh" and item[5] == "en",
          "该句按中文→英文入队", f"{item[4]}→{item[5]}")

    # 关闭：积压句子在消费线程里被丢弃，不补翻历史
    ok, _ = t.set_translate(False)
    check(ok and not t.translate_on, "可关闭翻译")
    t.translator = _FakeTranslator()
    t._trans_q.put(("12:00:00", "积压句", 99, [], "en", "zh"))
    t._trans_q.put(("__stop__",))
    th = threading.Thread(target=t._run_translate, daemon=True)
    th.start()
    th.join(timeout=5)
    check(not th.is_alive(), "翻译线程能正常停止")
    check(len(t.translator.calls) == 0, "关闭时积压句被丢弃（不补翻历史）",
          str(len(t.translator.calls)))
    check(t._trans_q.empty(), "关闭后队列已被清空")

    # 开启：队列里每句自带的目标语言要正确传给翻译层
    t.translate_on = True
    t._trans_q.put(("12:00:00", "中文句", 1, [], "zh", "en"))
    t._trans_q.put(("__stop__",))
    th1b = threading.Thread(target=t._run_translate, daemon=True)
    th1b.start()
    th1b.join(timeout=5)
    check(len(t.translator.calls) == 1 and t.translator.calls[0][2] == "en",
          "逐句目标语言正确透传", str(t.translator.calls))

    # 不同方向的句子必须拆成不同请求
    t2_translator = _FakeTranslator()
    t.translator = t2_translator
    t.cfg.translate.batch_size = 3
    t.cfg.translate.batch_wait = 0.05
    t._trans_q.put(("12:00:00", "中文句", 1, [], "zh", "en"))
    t._trans_q.put(("12:00:01", "english sentence", 2, [], "en", "zh"))
    t._trans_q.put(("__stop__",))
    th2 = threading.Thread(target=t._run_translate, daemon=True)
    th2.start()
    th2.join(timeout=6)
    targets = [c[2] for c in t2_translator.calls]
    check("en" in targets and "zh" in targets,
          "两个互译方向拆成独立请求", str(targets))
    check(all(len(c[3]) == 1 for c in t2_translator.calls),
          "不同方向的句子没有被错误合批",
          str([len(c[3]) for c in t2_translator.calls]))

    # 音源切换：mock 掉设备解析，避免依赖真实声卡
    with mock.patch.object(AudioCapture, "open", return_value="FakeMic") as m:
        ok, msg = t.switch_source("microphone")
        check(ok and t.audio_source == "microphone", "可切换到麦克风", msg)
        check(m.called, "切换时会解析设备句柄")
        ok2, msg2 = t.switch_source("both")
        check(ok2 and t.audio_source == "both", "可切换到两路混音", msg2)
        ok3, msg3 = t.switch_source("nonsense")
        check(not ok3, "非法音源被拒绝", msg3)
        t._active = True
        ok4, msg4 = t.switch_source("loopback")
        check(not ok4 and t.audio_source == "both",
              "采集中禁止切换且状态不变", msg4)
        t._active = False

    # 会话头记录的是**开场时**的音源与翻译开关：重开一场验证
    t.translate_on = False
    t._close_session()
    t._open_session()
    head = t.transcript_path.read_text(encoding="utf-8").split("## 逐句转写")[0]
    check("音频来源：both" in head, "文档头记录当前音源")
    check("翻译开关：关闭" in head, "文档头记录翻译开关")
    t._close_session()


# ---------------------------------------------------------------- UI 层

def test_ui(tmp: Path) -> None:
    print("\n==== 4. 字幕窗新控件 ====")
    from src.ui import SOURCE_OPTIONS, SubtitleWindow

    cfg = base_cfg(tmp)
    t = MeetingTranscriber(cfg, pcm_source=lambda on_pcm, on_error: None)
    win = SubtitleWindow(cfg, t)
    win.root.update()

    check(win.tr_btn.cget("text") == "翻译：关", "翻译按钮初始为关",
          str(win.tr_btn.cget("text")))
    check(win.tr_lbl.cget("text") == "仅转写", "徽标初始为仅转写",
          str(win.tr_lbl.cget("text")))
    labels = list(win.source_btn.cget("values"))
    check(len(labels) == 3 and set(labels) == set(SOURCE_OPTIONS.values()),
          "音源下拉列出三个选项", str(labels))
    check(win.source_var.get() == "系统声音", "音源下拉初值正确",
          win.source_var.get())

    # 点击开关 → 按钮、徽标、提示同步
    win._toggle_translate()
    win.root.update()
    check(t.translate_on is True, "点击后转写器开关变为开")
    check(win.tr_btn.cget("text") == "翻译：开", "按钮文案同步",
          str(win.tr_btn.cget("text")))
    check(win.tr_lbl.cget("text") == "翻译已就绪", "徽标同步",
          str(win.tr_lbl.cget("text")))
    win._toggle_translate()
    win.root.update()
    check(t.translate_on is False and win.tr_btn.cget("text") == "翻译：关",
          "再点一次可关闭")

    # 语种事件 → 顶部方向徽标
    t.events.put(("lang", "zh", "en", "中文", "英文"))
    for _ in range(6):
        win.root.update()
        time.sleep(0.03)
    check("中文" in win.lang_lbl.cget("text"), "语种徽标随事件更新",
          str(win.lang_lbl.cget("text")))

    # 采集中禁用音源下拉
    t._active = True
    t.events.put(("status", "running"))
    for _ in range(6):
        win.root.update()
        time.sleep(0.03)
    check(str(win.source_btn.cget("state")) == "disabled",
          "采集中音源下拉被禁用", str(win.source_btn.cget("state")))
    t._active = False
    win.root.destroy()


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="meeting_rec_test_"))
    try:
        test_capture()
        test_lang()
        test_transcriber(tmp)
        test_ui(tmp)
    finally:
        try:
            shutil.rmtree(tmp, ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass

    passed = sum(1 for ok, _ in _results if ok)
    total = len(_results)
    print(f"\n==== 结论：{passed}/{total} 项通过 ====")
    if passed != total:
        print("失败项：")
        for ok, name in _results:
            if not ok:
                print(f"  ✗ {name}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
