"""Windows 音频采集（soundcard / Media Foundation）。

三种来源，统一输出 16 kHz / 单声道 / 16-bit PCM bytes：

- ``"loopback"``   系统输出环录：抓取扬声器混音（腾讯会议 / Zoom / 本地播放等）
- ``"microphone"`` 麦克风：抓取电脑外部的真实声音（线下会议、现场发言）
- ``"both"``       两路同时采集并混音：线上会议里既听远端、也听本地发言

生命周期刻意做成「延迟打开 + 阻塞采集」：构造时不碰音频设备，
``start()`` 在**当前线程**里跑采集循环直到 ``stop()``，这样调用方的
「工作线程是否存活」就等价于「是否正在采集」。``both`` 模式内部额外起
两个设备线程，但对上层仍是同一个阻塞式 ``start()``。
"""
from __future__ import annotations

import queue
import threading
import warnings
from typing import Callable, Optional

try:  # 环录偶发断点属正常现象，屏蔽以免刷屏
    from soundcard.mediafoundation import SoundcardRuntimeWarning

    warnings.filterwarnings("ignore", category=SoundcardRuntimeWarning)
except Exception:  # noqa: BLE001
    pass

SOURCES = ("loopback", "microphone", "both")
SOURCE_LABELS = {
    "loopback": "系统声音",
    "microphone": "麦克风",
    "both": "系统+麦克风",
}


def list_devices() -> dict:
    """列出全部可用音频设备（输出 / 环录 / 麦克风）。"""
    import soundcard as sc

    speakers, loopbacks, microphones = [], [], []
    for spk in sc.all_speakers():
        speakers.append((spk.name, str(spk.id)))
        try:
            lb = sc.get_microphone(str(spk.id), include_loopback=True)
            loopbacks.append((lb.name, str(lb.id)))
        except Exception:  # noqa: BLE001
            pass
    for mic in sc.all_microphones():
        # Media Foundation 会把环录设备也列进 all_microphones()，
        # 这里按名字剔除，避免麦克风下拉框里混入扬声器。
        low = mic.name.lower()
        if "loopback" in low or "立体声混音" in mic.name:
            continue
        microphones.append((mic.name, str(mic.id)))
    return {"speakers": speakers, "loopbacks": loopbacks,
            "microphones": microphones}


class AudioCapture:
    """按 ``source`` 采集系统声音、麦克风或两者混音。

    参数
    ----
    source:
        ``loopback`` / ``microphone`` / ``both``
    speaker_id:
        指定环录对应的输出设备 id；留空用系统默认输出设备。
    microphone_id:
        指定麦克风 id；留空用系统默认麦克风。
    mic_gain / loopback_gain:
        ``both`` 模式的混音增益。麦克风通常比环录电平低，
        默认给麦克风 1.6 倍补偿；设备电平差异大时可在配置里调。
    """

    def __init__(self, sample_rate: int = 16000, chunk_ms: int = 100,
                 source: str = "loopback", speaker_id: Optional[str] = None,
                 microphone_id: Optional[str] = None,
                 mic_gain: float = 1.6, loopback_gain: float = 1.0):
        self.sample_rate = sample_rate
        self.chunk_ms = chunk_ms
        self.source = source if source in SOURCES else "loopback"
        self.speaker_id = speaker_id
        self.microphone_id = microphone_id
        self.mic_gain = float(mic_gain)
        self.loopback_gain = float(loopback_gain)
        self._running = threading.Event()
        self._devices: dict[str, object] = {}
        self._device_name = ""

    @property
    def device_name(self) -> str:
        return self._device_name

    @property
    def opened(self) -> bool:
        return bool(self._devices)

    def open(self) -> str:
        """解析设备句柄（幂等）。返回可读的设备名。"""
        if self._devices:
            return self._device_name
        import soundcard as sc

        names: list[str] = []
        try:
            if self.source in ("loopback", "both"):
                if self.speaker_id:
                    lb = sc.get_microphone(self.speaker_id, include_loopback=True)
                else:
                    default = sc.default_speaker()
                    lb = sc.get_microphone(str(default.id), include_loopback=True)
                self._devices["loopback"] = lb
                names.append(f"环录:{lb.name}")
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(
                f"无法打开环录设备：{e}\n请用 --list-devices 检查系统输出设备是否存在。"
            ) from e
        try:
            if self.source in ("microphone", "both"):
                if self.microphone_id:
                    mic = sc.get_microphone(self.microphone_id)
                else:
                    mic = sc.default_microphone()
                self._devices["microphone"] = mic
                names.append(f"麦克风:{mic.name}")
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(
                f"无法打开麦克风：{e}\n请确认已插入麦克风并授予应用录音权限，"
                f"或用 --list-devices 查看可用输入设备。"
            ) from e
        self._device_name = " + ".join(names)
        return self._device_name

    # ---------------- 对外：阻塞式采集 ----------------

    def start(self, on_pcm: Callable[[bytes], None],
              on_error: Optional[Callable[[Exception], None]] = None) -> None:
        """阻塞式采集：在当前线程运行，直到 stop() 被调用。"""
        import numpy as np

        self.open()
        frames = max(1, int(self.sample_rate * self.chunk_ms / 1000))
        self._running.set()
        try:
            if self.source == "both":
                self._run_mixed(frames, np, on_pcm, on_error)
            else:
                dev = (self._devices.get("loopback") if self.source == "loopback"
                       else self._devices.get("microphone"))
                self._run_single(dev, frames, np, on_pcm)
        except Exception as e:  # noqa: BLE001
            if on_error is not None:
                on_error(e)
        finally:
            self._running.clear()

    def stop(self) -> None:
        """请求采集循环退出。下一帧（≤chunk_ms）后返回。"""
        self._running.clear()

    # ---------------- 内部：单路 / 双路混音 ----------------

    @staticmethod
    def _to_pcm(mono, np) -> bytes:
        return (np.clip(mono, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()

    def _run_single(self, dev, frames: int, np, on_pcm) -> None:
        gain = (self.loopback_gain if self.source == "loopback"
                else self.mic_gain if self.source == "microphone" else 1.0)
        with dev.recorder(samplerate=self.sample_rate, channels=1) as rec:
            while self._running.is_set():
                data = rec.record(numframes=frames)  # float32, shape (frames, 1)
                mono = np.asarray(data).reshape(-1).astype(np.float32) * gain
                on_pcm(self._to_pcm(mono, np))

    def _run_mixed(self, frames: int, np, on_pcm, on_error) -> None:
        """双设备并行采集 → 按块对齐相加。

        两路设备的时钟彼此独立，用「各取一块、缺失补静音」的方式对齐：
        某路暂时没数据时以零填充，绝不阻塞另一路，也绝不因单路故障
        让整个会话失去采集能力。队列有上限，慢的一路旧块会被丢弃，
        避免长时间运行后内存持续增长。
        """
        ql: "queue.Queue" = queue.Queue(maxsize=4)
        qm: "queue.Queue" = queue.Queue(maxsize=4)
        errors: list[str] = []

        def worker(dev, q, gain: float, tag: str) -> None:
            try:
                with dev.recorder(samplerate=self.sample_rate, channels=1) as rec:
                    while self._running.is_set():
                        data = rec.record(numframes=frames)
                        block = np.asarray(data).reshape(-1).astype(np.float32) * gain
                        if q.full():
                            try:
                                q.get_nowait()
                            except queue.Empty:
                                pass
                        try:
                            q.put(block, timeout=0.2)
                        except queue.Full:
                            pass
            except Exception as e:  # noqa: BLE001
                errors.append(f"{tag}：{e}")
                if on_error is not None:
                    on_error(RuntimeError(f"{tag}采集中断，已降级为单路继续：{e}"))

        threads = [
            threading.Thread(target=worker, name="cap-loopback", daemon=True,
                             args=(self._devices["loopback"], ql,
                                   self.loopback_gain, "系统声音")),
            threading.Thread(target=worker, name="cap-mic", daemon=True,
                             args=(self._devices["microphone"], qm,
                                   self.mic_gain, "麦克风")),
        ]
        for th in threads:
            th.start()
        try:
            while self._running.is_set():
                a = self._take_block(ql, frames, np, timeout=0.5)
                b = self._take_block(qm, frames, np, timeout=0.5)
                on_pcm(self._to_pcm(a + b, np))
        finally:
            self._running.clear()
            for th in threads:
                th.join(timeout=1.0)

    @staticmethod
    def _take_block(q, frames: int, np, timeout: float):
        """取一块数据；设备暂无数据/尚未启动 → 用静音对齐，不阻塞主循环。"""
        try:
            block = q.get(timeout=timeout)
        except queue.Empty:
            return np.zeros(frames, dtype=np.float32)
        if block.shape[0] == frames:
            return block
        out = np.zeros(frames, dtype=np.float32)
        n = min(frames, block.shape[0])
        out[:n] = block[:n]
        return out


# 兼容旧名：既有代码/脚本仍可 `from .capture import LoopbackCapture`
LoopbackCapture = AudioCapture
