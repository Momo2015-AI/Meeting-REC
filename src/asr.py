"""Vosk 流式语音识别：ctypes 直绑 libvosk.dll。

不依赖 vosk Python 包（其依赖链在 Python 3.14 上不完整），
仅需 models/lib 下的四个 DLL：libvosk.dll / libstdc++-6.dll /
libgcc_s_seh-1.dll / libwinpthread-1.dll。
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import threading
from typing import Optional

from .lang import detect_lang

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’\-]*")


class VoskError(RuntimeError):
    pass


class VoskASR:
    """libvosk.dll 薄封装。KaldiRecognizer 非线程安全，内部加锁串行化。"""

    def __init__(self, lib_dir: str, model_dir: str, sample_rate: int = 16000,
                 words: bool = False):
        """``words=True`` 时让 Vosk 输出词级置信度（供双模型语种路由使用）。"""
        self.sample_rate = sample_rate
        self._lock = threading.Lock()
        self._rec: Optional[ctypes.c_void_p] = None
        self._model: Optional[ctypes.c_void_p] = None
        self._words = bool(words)
        self.last_conf = 0.0          # 最近一次成句的平均词置信度

        lib_dir_abs = os.path.abspath(lib_dir)
        dll_path = os.path.join(lib_dir_abs, "libvosk.dll")
        if not os.path.isfile(dll_path):
            raise VoskError(f"未找到 {dll_path}，请按 README 放置 Vosk 运行时 DLL")
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(lib_dir_abs)
        try:
            self._lib = ctypes.CDLL(dll_path)
        except OSError as e:
            raise VoskError(f"加载 libvosk.dll 失败：{e}") from e

        L = self._lib
        L.vosk_model_new.restype = ctypes.c_void_p
        L.vosk_model_new.argtypes = [ctypes.c_char_p]
        L.vosk_recognizer_new.restype = ctypes.c_void_p
        L.vosk_recognizer_new.argtypes = [ctypes.c_void_p, ctypes.c_float]
        L.vosk_recognizer_set_words.restype = None
        L.vosk_recognizer_set_words.argtypes = [ctypes.c_void_p, ctypes.c_int]
        L.vosk_recognizer_accept_waveform.restype = ctypes.c_int
        L.vosk_recognizer_accept_waveform.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        L.vosk_recognizer_result.restype = ctypes.c_char_p
        L.vosk_recognizer_result.argtypes = [ctypes.c_void_p]
        L.vosk_recognizer_partial_result.restype = ctypes.c_char_p
        L.vosk_recognizer_partial_result.argtypes = [ctypes.c_void_p]
        L.vosk_recognizer_final_result.restype = ctypes.c_char_p
        L.vosk_recognizer_final_result.argtypes = [ctypes.c_void_p]
        L.vosk_recognizer_reset.restype = None
        L.vosk_recognizer_reset.argtypes = [ctypes.c_void_p]
        L.vosk_model_free.restype = None
        L.vosk_model_free.argtypes = [ctypes.c_void_p]
        L.vosk_recognizer_free.restype = None
        L.vosk_recognizer_free.argtypes = [ctypes.c_void_p]

        if not os.path.isdir(model_dir):
            raise VoskError(f"模型目录不存在：{model_dir}（按 README 下载并解压模型）")
        self._model = L.vosk_model_new(model_dir.encode("utf-8"))
        if not self._model:
            raise VoskError(f"模型加载失败：{model_dir}")
        self._rec = L.vosk_recognizer_new(self._model, float(sample_rate))
        if not self._rec:
            raise VoskError("识别器创建失败")
        L.vosk_recognizer_set_words(self._rec, 1 if self._words else 0)

    def _decode(self, raw: bytes) -> str:
        """解析 Vosk JSON，顺带记录词级平均置信度。"""
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            self.last_conf = 0.0
            return ""
        if self._words:
            words = data.get("result") or []
            confs = [float(w.get("conf", 0.0)) for w in words if isinstance(w, dict)]
            self.last_conf = sum(confs) / len(confs) if confs else 0.0
        return str(data.get("text", ""))

    def accept(self, pcm: bytes) -> Optional[str]:
        """喂入 16kHz/单声道/16-bit PCM。返回 None=语句未结束；返回字符串=已完整一句。"""
        with self._lock:
            ended = self._lib.vosk_recognizer_accept_waveform(self._rec, pcm, len(pcm))
            if ended:
                raw = self._lib.vosk_recognizer_result(self._rec)
            else:
                return None
        return self._decode(raw)

    def partial(self) -> str:
        with self._lock:
            raw = self._lib.vosk_recognizer_partial_result(self._rec)
        try:
            return json.loads(raw.decode("utf-8", "replace")).get("partial", "")
        except Exception:
            return ""

    def final(self) -> str:
        with self._lock:
            raw = self._lib.vosk_recognizer_final_result(self._rec)
        return self._decode(raw)

    def drain_finals(self) -> list[str]:
        """流结束时冲刷残余，返回最后一句（无则空列表）。

        与 SenseVoiceStream.drain_finals 同名同义：VAD/解码器都要等到
        「确认没有后续语音」才会吐出最后一句，不冲刷就会丢掉会议最后一句。
        """
        text = self.final()
        return [text] if text.strip() else []

    def reset(self) -> None:
        with self._lock:
            self._lib.vosk_recognizer_reset(self._rec)

    def consume_lang(self) -> str:
        """Vosk 单语模型不提供声学层语种标签，交由上层做文本判定。"""
        return ""

    def close(self) -> None:
        with self._lock:
            if self._rec:
                self._lib.vosk_recognizer_free(self._rec)
                self._rec = None
            if self._model:
                self._lib.vosk_model_free(self._model)
                self._model = None

    def __enter__(self) -> "VoskASR":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class BilingualVoskASR:
    """中/英双 Vosk 模型并行解码，按输出特征挑选本句语种与文本。

    这是**启发式兜底**，不是声学层语种识别：Vosk 是单语模型，中文模型
    听到英文时会强行匹配成音译汉字，看起来仍像中文。因此本类只保证
    「大多数中/英单语发言能被正确路由」，中英混说或短句仍可能误判。
    需要可靠的自动中英识别请用 SenseVoice（``language="auto"`` 会输出
    ``<|zh|>`` / ``<|en|>`` 标签）。

    仅在配置了 ``asr.alt_model_dir`` 且两个模型目录都存在时启用。
    """

    def __init__(self, lib_dir: str, model_zh: str, model_en: str,
                 sample_rate: int = 16000):
        if not os.path.isdir(model_zh) or not os.path.isdir(model_en):
            raise VoskError(
                f"双模型目录不完整：中文={model_zh} 英文={model_en}；"
                f"请检查 [asr] model_dir / alt_model_dir"
            )
        self.sample_rate = sample_rate
        # words=True：让两个模型都吐出词级置信度。实测英文语音下英文模型
        # conf≈1.0，而中文模型的音译汉字 conf≈0.52~0.75；这是比字符数
        # 可靠得多的语种判据（中文模型会把英文听成「息肉 我 哪 植入」）。
        self._zh = VoskASR(lib_dir, model_zh, sample_rate, words=True)
        self._en = VoskASR(lib_dir, model_en, sample_rate, words=True)
        self._lock = threading.Lock()
        self._langq: list[str] = []
        self._last = "unknown"

    # ---------------- 与 VoskASR 相同的对外接口 ----------------

    def accept(self, pcm: bytes) -> Optional[str]:
        with self._lock:
            a = self._zh.accept(pcm)
            b = self._en.accept(pcm)
            if a is None and b is None:
                return None
            # 只有本轮确实成句的那个模型，其置信度才是新鲜的
            zc = self._zh.last_conf if a is not None else 0.0
            ec = self._en.last_conf if b is not None else 0.0
            text, lang = self._choose(a or "", b or "", zc, ec)
            # 任一句结束都同步 reset 两个识别器，避免解码状态错位累积
            self._zh.reset()
            self._en.reset()
            if not text.strip():
                return ""
            self._langq.append(lang)
            self._last = lang
            return text

    def partial(self) -> str:
        with self._lock:
            pz, pe = self._zh.partial(), self._en.partial()
        if self._last == "en":
            return pe or pz
        if self._last == "zh":
            return pz or pe
        return pz if len(pz) >= len(pe) else pe

    def final(self) -> str:
        with self._lock:
            ztext = self._zh.final() or ""
            etext = self._en.final() or ""
            text, lang = self._choose(ztext, etext,
                                      self._zh.last_conf, self._en.last_conf)
            if text.strip():
                self._langq.append(lang)
                self._last = lang
            return text

    def drain_finals(self) -> list[str]:
        text = self.final()
        return [text] if text.strip() else []

    def consume_lang(self) -> str:
        with self._lock:
            return self._langq.pop(0) if self._langq else ""

    def reset(self) -> None:
        with self._lock:
            self._zh.reset()
            self._en.reset()
            self._langq.clear()

    def close(self) -> None:
        with self._lock:
            self._zh.close()
            self._en.close()

    def __enter__(self) -> "BilingualVoskASR":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---------------- 语种挑选 ----------------

    @staticmethod
    def _choose(zh_text: str, en_text: str,
                zh_conf: float = 0.0, en_conf: float = 0.0) -> tuple[str, str]:
        """两个模型的整句结果 → (采用文本, 语种)。

        判据优先级：
        1. **词级置信度差**（主判据）。实测英文语音：英文模型 conf≈1.0，
           中文模型的音译汉字 conf≈0.52~0.75；反之中文语音时中文模型更高。
           差值 ≥0.15 即采信置信度高的一侧，这能纠正「中文模型把英文
           听成『息肉 我 哪 植入 所以』」这类纯字符启发式的典型误判。
        2. 置信度差不够大（含未开启词级输出）时回退到字符启发式：
           汉字按 3 分、英文单词按 3 分，英文结果里出现汉字要扣分。
        """
        if zh_conf > 0 and en_conf > 0:
            if en_conf - zh_conf >= 0.15 and en_text.strip():
                return en_text, "en"
            if zh_conf - en_conf >= 0.15 and zh_text.strip():
                return zh_text, "zh"
        zh_han = len(_CJK_RE.findall(zh_text))
        en_words = len(_LATIN_WORD_RE.findall(en_text))
        en_han = len(_CJK_RE.findall(en_text))
        score_zh = zh_han * 3
        score_en = en_words * 3 - en_han * 2
        if zh_text.strip() and (score_zh >= score_en or not en_text.strip()):
            return zh_text, "zh"
        if en_text.strip():
            return en_text, "en"
        return (zh_text, "zh") if zh_text.strip() else ("", "unknown")

    def detect(self, text: str) -> str:
        """供测试/诊断使用：文本级判定（等价于 src.lang.detect_lang）。"""
        return detect_lang(text)
