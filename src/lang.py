"""语种判定与互译方向决策（纯文本，无外部依赖）。

自动中英识别分两层，职责不同：

1. **声学层**（由识别引擎给出）：SenseVoice 的 ``language="auto"`` 会输出
   ``<|zh|>`` / ``<|en|>`` 标签，这是模型级判定，最准确；
   Vosk 是单语模型，只能靠双模型路由给出粗略判定。
2. **文本层**（本模块）：从已识别文本里的汉字/拉丁字母比例推断语种。
   它无法替代声学层（中文模型把英文听成音译汉字时看起来仍像中文），
   但足以用于：UI 语种徽标、会话文档记录、以及互译方向决策。

因此转写器优先采用引擎的 ``consume_lang()``，取不到时才回退到这里。
"""
from __future__ import annotations

import re

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’\-]*")

LANG_LABELS = {
    "zh": "中文",
    "en": "英文",
    "mixed": "中英混合",
    "unknown": "未确定",
    "auto": "自动",
    "ja": "日文",
    "ko": "韩文",
    "yue": "粤语",
}

# 只有中英参与互译方向决策；其他语种保留配置目标不变
_PAIR = {"zh": "en", "en": "zh"}


def lang_label(lang: str) -> str:
    """语种代码 → 中文显示名。"""
    return LANG_LABELS.get((lang or "").lower(), lang or "未确定")


def detect_lang(text: str) -> str:
    """从文本推断语种，返回 ``zh`` / ``en`` / ``mixed`` / ``unknown``。

    汉字按 4 倍权重计：中文技术发言里夹带 ``BESS`` / ``S5`` / ``IEC 62619``
    这类拉丁缩写和型号很常见（如「我们 review 一下 S5 的 IEC 认证进度」），
    不能因此误判成英文或混合。
    """
    s = text or ""
    han = len(_CJK_RE.findall(s))
    latin = sum(len(w) for w in _LATIN_WORD_RE.findall(s))
    if not han and not latin:
        return "unknown"
    if han and latin:
        if han * 4 >= latin * 3:
            return "zh"
        if latin >= han * 12:
            return "en"
        return "mixed"
    if han:
        return "zh"
    return "en" if latin >= 2 else "unknown"


def normalize_engine_lang(lang: str) -> str:
    """把引擎标签归一到本模块的代码体系。

    SenseVoice 会给出 ``zh`` / ``en`` / ``yue`` / ``ja`` / ``ko`` / ``nospeech``；
    未识别或非中英语种一律归为 ``unknown``，让上层回退到文本判定。
    """
    low = (lang or "").strip().lower()
    if low in ("zh", "en", "ja", "ko", "yue"):
        return low
    return "unknown"


def effective_target(detected: str, configured: str, auto_direction: bool = True) -> str:
    """决定这一句的翻译目标语言。

    ``auto_direction`` 开启时做中英互译：若**检测到的语种恰好等于配置目标**，
    说明按原方向会把译文翻回原语种，此时自动翻到对侧。

    例：配置 ``target_lang="zh"``
      · 识别到英文 → ``zh``（英译中，保持）
      · 识别到中文 → ``en``（中译英，自动翻转）
    配置 ``target_lang="en"`` 时反之。混合/未确定语种保持配置值。
    关闭 ``auto_direction`` 时始终使用配置值（纯单向翻译）。
    """
    cfg = (configured or "zh").lower()
    if not auto_direction:
        return cfg
    d = (detected or "").lower()
    if d in _PAIR and d == cfg:
        return _PAIR[d]
    return cfg


def source_for_prompt(detected: str, configured: str) -> str:
    """决定送给 LLM 的「源语言」名称（用于 prompt 里的语种说明）。"""
    d = (detected or "").lower()
    if d in ("zh", "en"):
        return d
    return configured or "auto"
