<div align="center">

# Meeting-REC

**Windows 会议实时监听 · 转写 · 翻译 · 纪要工具**

系统声音 / 麦克风 → 本地语音识别（自动判中英）→ 按需翻译 → 置顶字幕窗 → Markdown 纪要与会议总结

[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Windows-0078D6?logo=windows&logoColor=white)](https://learn.microsoft.com/windows/)
[![Downloads](https://img.shields.io/github/downloads/Momo2015-AI/Meeting-REC?color=blue)](https://github.com/Momo2015-AI/Meeting-REC/releases)

</div>

---

## 📌 这是什么

Meeting-REC 是一个**完全跑在你自己电脑上**的会议记录工具。

它做一件事：**把会议声音实时转成文字字幕，需要时再翻成另一种语言，并在会议结束时自动产出结构化的 Markdown 纪要。**

- 🎧 **三种音频源**——系统输出环录（线上会议）、麦克风（线下/现场发言）、或两路混音；界面下拉框运行时切换
- 🔒 **音频不出本机**——采集、识别、转写全部在本地完成，只有**翻译文本**会送到你配置的推理服务；**默认不翻译**，点按钮才发请求
- 🌏 **自动识别中文与英文**——SenseVoice 模型级语种判定，逐句自动切换互译方向（中→英 / 英→中）
- 🪟 **置顶字幕窗**——始终置顶、半透明、可拖动，深色 / 浅色一键切换，不打断你的其他窗口
- 🧠 **自动总结**——点「停止」即生成五段式会议纪要（概要 / 要点 / 决议 / 待办 / 风险）
- 🌐 **多后端回退**——主翻译服务额度耗尽或限流时，自动切到备用服务商，会议不中断

> **隐私设计**：仓库内不包含任何密钥、账号、端点或机器信息。
> 密钥只放在你的本机 `secrets/` 目录，该目录已被 `.gitignore` 排除。
> 语音模型体积较大（约 140 MB），同样不入库，提供一键下载脚本。

> **识别引擎可选**：默认 Vosk（流式逐词）；也可切换到 SenseVoice-Small
> （阿里达摩院 FunASR）——识别准确率显著更高、自带标点，
> 切句由流式 Fsmn-VAD 完成（停顿即断句、超长自动强制断句），连续语速下翻译提早数秒。
> 字幕窗的**引擎下拉框可在运行时直接切换**，不必改配置、不必重启。
> **自动识别中英文建议用 SenseVoice**：它的 `language="auto"` 会输出 `<|zh|>` / `<|en|>` 标签，
> 是模型级判定；Vosk 是单语模型，需另配第二套模型走启发式路由（见下文）。
> 模型下载：`python scripts/download_sensevoice.py`（ModelScope 国内直连 ≈ 940 MB）。

> **onnxruntime 版本与 Python ABI 的硬约束**（2026-10-27 实测）：
> `onnxruntime==1.20.1` 只发布到 **cp313**（Python 3.13），**没有 cp314（Python 3.14）轮子**；
> 而 cp314 的 onnxruntime（1.24.1 起）在本机加载 pybind11 扩展会失败：
> `ImportError: DLL load failed ... 动态链接库(DLL)初始化例程失败`（WinError 1114）。
> **结论：要用 SenseVoice 引擎，解释器必须用 Python ≤ 3.13**（推荐 3.12 + `onnxruntime==1.20.1`）。
> 用 Python 3.14 请把 `[asr] engine` 保持为 `"vosk"`（仅依赖 `models/lib/libvosk.dll`，无 ABI 约束）。
>
> 另注：`funasr-onnx` 声明 `numpy<=1.26.4`，但 numpy 1.26.4 无 cp313 轮子，
> 实际需装 `numpy==2.2.6` 并用 `--no-deps` 绕过该约束（运行时无兼容问题）。
>
> **`sentencepiece` 必须钉 `0.2.0`**：0.2.1 / 0.2.2 的 `Load()` 在本机一律段错误
> （exit 139，崩在 pyd 内部，与文件是否被加密无关）。完整排查见下文
> 「SenseVoice 可用性排查」。

---

## ✨ 功能特性

| 能力 | 说明 |
|---|---|
| **三种音频源** | 系统输出环录 / 麦克风 / 两路混音，界面下拉框**运行时切换**；双路按块对齐相加、单路故障自动降级 |
| **自动中英识别** | SenseVoice 输出模型级 `<\|zh\|>` / `<\|en\|>` 标签；Vosk 可选双模型路由（词级置信度判据）；逐句自动切换互译方向 |
| **按需翻译** | **默认关闭**——只显示并落盘识别文字，零翻译请求；点「翻译」按钮才开启，会议中途可随时开关 |
| **双识别引擎** | Vosk（流式逐词）与 SenseVoice（块级整句）双引擎，界面下拉框**运行时即时切换**，无需重启 |
| **流式语音识别** | 16 kHz 单声道，实时出字（partial），句子完成即定稿（final）；停止时冲刷末句不丢内容 |
| **实时翻译** | 任意 OpenAI 兼容 `/chat/completions` 端点，独立工作线程，翻译卡顿不阻塞识别；**仅在翻译开关开启时启用** |
| **多后端回退** | 主后端连续失败自动熔断，切换备用服务商；60 秒后自动探测恢复 |
| **模型回退链** | 同一后端内多个模型按顺序降级，抵御单模型限流 |
| **降级只提示一次** | 同一降级原因全场只提示一次，不逐句刷屏；当前降级路线用常驻徽标表达 |
| **限流不误伤** | HTTP 429 区分「RPM 限流」与「额度耗尽」：前者进冷却自动自愈，后者按硬失败兜底 |
| **置顶字幕窗** | tkinter 置顶窗，可拖动、可调透明度，四层布局（状态条 / 设置条 / 字幕区 / 底栏），**深色 / 浅色热切换**；翻译开启时原文/译文成对显示，关闭时只显示原文 |
| **手动开始** | 默认不自动采集，点击「开始」后才采集音频 |
| **实时落盘** | 每一句原文与译文实时写入 Markdown，中途崩溃也不丢内容 |
| **音频留档** | 原始录音保存为 WAV（16 kHz / 16 bit / 单声道），可事后重新识别校正 |
| **自动总结** | 点击「停止」即调用大模型生成结构化纪要，同时写入 `summary.md` |
| **补生成总结** | 额度恢复后可对历史会话一键补写总结，无需重新开会 |
| **清屏** | 只清空界面显示，**不删除**任何已写入的文件内容 |
| **独立进程启动** | 可挂机运行，终端关闭不受影响，日志落盘便于排障 |

---

## 🏗️ 架构

```
  系统混音 ───────► ┌─────────────────────────────────────────────┐
  (Loopback)        │              采集层 (capture.py)            │
  麦克风 ─────────► │  soundcard / WASAPI · source 可运行时切换    │
  (Microphone)      │  loopback | microphone | both(双路对齐混音)  │
                    │  16 kHz · 单声道 · 100 ms 分块              │
                    └──────────────────┬──────────────────────────┘
                                       │ PCM frames
                    ┌──────────────────▼──────────────────────────┐
                    │         识别层 (build_asr 工厂)             │
                    │  ┌────────────┐   ┌──────────────────────┐  │
                    │  │ VoskASR    │   │ SenseVoiceStream     │  │
                    │  │ ctypes 直绑 │   │ funasr-onnx + VAD     │  │
                    │  │ libvosk.dll│   │ 块级整句 · 停顿即断句  │  │
                    │  │ 可双模型路由│   │ ★ language="auto"     │  │
                    │  └────────────┘   │   输出 <\|zh\|>/<\|en\|> 标签│  │
                    │                   └──────────────────────┘  │
                    │  → partial 实时中间结果                      │
                    │  → final  完整语句 + 语种标签（停止时冲刷末句）│
                    │  ★ 运行时可切换（UI 下拉框），失败自动回滚      │
                    └──────────────────┬──────────────────────────┘
                                       │ 原文 + 检测语种
                    ┌──────────────────▼──────────────────────────┐
                    │      语种/开关层 (lang.py + transcriber)    │
                    │  detect_lang → effective_target（中英互译）  │
                    │  ★ translate_on 关闭时：直接落盘，不进翻译队列 │
                    └──────────────────┬──────────────────────────┘
                                       │ 按 (源语言, 目标语言) 分组
                    ┌──────────────────▼──────────────────────────┐
                    │              翻译层 (translate.py)          │
                    │  独立线程 · 超时控制 · 模型链降级            │
                    │  后端链：primary → alt-1 → alt-2            │
                    │  熔断 + 自愈探测                             │
                    └──────────────────┬──────────────────────────┘
                                       │ (原文, 译文) 事件
          ┌────────────────────────────┼────────────────────────────┐
          │                            │                            │
  ┌───────▼────────┐         ┌─────────▼─────────┐      ┌───────────▼──────────┐
  │  界面层 (ui.py) │         │  落盘 (transcriber)│      │  总结 (summary)      │
  │  置顶字幕窗     │         │  transcript.md     │      │  五段式 Markdown      │
  │  开始/停止/清屏 │         │  原文译文成对      │      │  summary.md          │
  └────────────────┘         │  meeting.wav       │      └──────────────────────┘
                             └───────────────────┘
```

### 关键设计取舍

| 决策 | 原因 |
|---|---|
| **ctypes 直绑 DLL 而不用 vosk Python 包** | 官方包在 Python 3.14 上依赖链不完整（缺 `srt`/`requests`），直绑可绕过且启动更快 |
| **翻译与识别分线程** | 翻译遇到限流排队时，识别不能被拖住——否则字幕会卡顿 |
| **落盘先于展示** | 先写文件再更新界面，界面卡顿或崩溃不会丢纪要 |
| **预检失败不禁用翻译** | 启动时探测失败只记录状态，首句仍真实重试，避免误判导致全程无译文 |
| **同秒重开会话加后缀** | 目录名精确到秒时同秒重开会覆盖上一场，加 `_2`/`_3` 后缀杜绝覆盖 |
| **手动开始而非自动采集** | 打开工具不代表立刻录音，避免无意录下私人音频 |
| **翻译带上下文 / 批处理** | 携带前几句原文稳定术语与指代；密集发言时合并请求，省钱省时，漏行自动逐句回退 |
| **推理模型关思考** | 火山方舟 deepseek/seed 系列默认先内部推理再翻译，长句会烧满配额甚至整场零译文；`extra_body = { thinking = { type = "disabled" } }` 强制关闭，实测 1-3 秒出译文 |
| **长会议完整总结** | 转写过长时自动分块小结后归并，不再截断丢后半场 |
| **设备热拔插重连** | 耳机拔插/默认设备切换导致环录中断后，自动重连新输出设备，录音无缝续写 |
| **whisper 离线重识别** | 一键用 whisper.cpp 重转写本场 WAV，修正 Vosk small 模型的识别误差 |
| **单实例拉起** | 重复启动 `run.py` 不会开第二个窗口，自动把已有字幕窗调至前台 |
| **降级提示去重** | 提示按「语义签名」去重——同一模型/后端的同类失败只播报一次；降级状态改由常驻徽标承载，避免主模型挂掉时提示刷屏淹没字幕 |

---

## 🚀 快速开始

### 方式一：一条命令拉起（Windows）

```powershell
git clone https://github.com/Momo2015-AI/Meeting-REC.git
cd Meeting-REC
python scripts/download_models.py --all
copy config.toml config.local.toml      # 按需修改端点/模型
python run.py
```

### 方式二：完整部署（推荐）

<details>
<summary><b>1. 安装依赖</b></summary>

```powershell
# 建议用 venv，而不是 --user 装进系统 Python
python -m venv .venv
.venv\Scripts\python.exe -m pip install numpy "soundcard==0.4.6" cffi
```

> **踩坑笔记（2026-10-23）**：在一台 Windows 10 + Python 3.14 的公司电脑上，
> `--user` 装进系统解释器的库被 DLP 文件加密策略批量改写（`.py` → `.IPGSD`），
> 之后 `import soundcard` 变成空壳 namespace 包，报
> `module 'soundcard' has no attribute 'default_speaker'`。
> 解决：改用项目内 venv（新写入的文件不受该策略影响），或用管理员白名单目录。
> 排查方法：`import soundcard; print(soundcard.__path__)` 出现
> `_NamespacePath(...)` 即说明 `__init__.py` 已被加密破坏。

> 仓库内置 `vendor/` 离线 wheel（`soundcard`、`pycparser`），离线环境可用：
> `.venv\Scripts\python.exe -m pip install --no-deps vendor\pycparser.whl vendor\soundcard-0.4.6-py3-none-any.whl`

</details>

<details>
<summary><b>2. 下载语音模型</b></summary>

```powershell
python scripts/download_models.py --all     # 中英模型都下
python scripts/download_models.py           # 只下英文模型
python scripts/download_models.py --cn      # 只下中文模型
```

模型来自公开的 Hugging Face 镜像，解压后目录名须与 `config.toml` 中的 `model_dir` 一致。

> 识别引擎运行时（`models/lib/` 下的 DLL）**已随仓库入库**，无需另行下载。

</details>

<details>
<summary><b>3. 配置翻译后端与密钥</b></summary>

```powershell
copy secrets\llm_api_key.txt.example secrets\llm_api_key.txt
# 打开 secrets\llm_api_key.txt，把你的 API Key 粘贴进去（一行一个）
```

然后编辑 `config.local.toml`（本机私有配置，不入库）：

```toml
[translate]
base_url = "https://你的服务端点/v1"
model    = "你的模型标识"
target_lang = "zh"        # 英文会议 → 中文纪要

[[translate.alt_backends]]                    # 可选：备用后端，额度耗尽时自动接管
name = "alt-1"
base_url = "https://备用服务端点/v1"
model = "备用模型标识"
```

> 密钥优先级：`api_key_file` > `api_key_env`（环境变量）> `api_key`（配置内联，不推荐）。
> 推荐用 `api_key_file`，避免密钥随配置一起被误提交。

</details>

<details>
<summary><b>4. 启动</b></summary>

```powershell
python run.py                    # 悬浮字幕窗（推荐）
python run.py --no-ui            # 无界面，控制台输出
python run.py --no-ui --duration 1800   # 控制台模式跑 30 分钟
python run.py --list-devices     # 列出可用音频设备，排查采集问题
python launch.py --detach        # 以独立进程挂机运行
```

</details>

### 使用界面

| 元素 | 行为 |
|---|---|
| **▶ 开始** | 开始采集音频。**打开工具不会自动录音**，必须主动点击 |
| **■ 停止** | 结束本场会议，关闭录音文件并自动生成会议总结 |
| **音频源下拉框** | 系统声音 / 麦克风 / 系统+麦克风，**运行时切换**，采集中自动置灰 |
| **翻译：关 / 开** | **按需翻译开关**。默认关：只显示识别文字、不发翻译请求；点开才逐句翻译，会议中途可随时开关 |
| **引擎下拉框** | 切换识别引擎（Vosk ↔ SenseVoice），**运行时即时生效，无需重启** |
| **清屏** | 只清空字幕界面显示，已写入的 Markdown / WAV **完全保留** |
| **打开目录** | 打开本次会话的输出文件夹 |
| **🌙/☀ 主题按钮** | 状态条右侧，深色 / 浅色一键切换，采集中途切换不中断 |
| **拖动标题栏** | 移动字幕窗位置 |
| **`Esc`** | 退出应用（退出时自动收尾，纪要不丢） |

顶部状态栏从左到右：采集状态（● 待开始 / 采集中 / 总结中 / 已停止）→ 语种方向（逐句自动更新为「中文 → 英文」等）→ 翻译后端徽标（翻译已就绪 / 仅转写）→ 降级徽标。

### 🎙️ 音频源：系统声音 / 麦克风 / 两者

| 源 | 抓的是什么 | 典型场景 |
|---|---|---|
| `loopback` | 默认输出设备的混音（扬声器环录） | 腾讯会议 / Zoom / 本地播放，**听远端** |
| `microphone` | 麦克风输入 | 线下会议、现场发言，**听本地** |
| `both` | 两路同时采集、按块对齐相加 | 线上会议既听远端也听本地发言 |

三种方式都输出同一格式（16 kHz / 单声道 / 16-bit PCM），识别层完全复用。切换入口有三个：

- 字幕窗第二行的**音频源下拉框**（运行时切换，采集中置灰）
- 命令行 `python run.py --source microphone` / `--source both`（临时覆盖配置）
- 配置 `[audio] source = "microphone"`（固化默认值）

设计要点：

- **设备预检**：切换时先解析设备句柄；麦克风不存在或未授权会立即失败并**保持原音源**，不会出现「显示是麦克风、实际还在环录」的不一致状态。
- **采集中禁止切换**：采集线程正持有设备句柄，下拉框自动置灰，与引擎切换保持一致。
- **双路容错**：`both` 模式两路各跑一个设备线程，某路暂无数据用静音补齐，某路故障自动降级为单路并提示，不会让整场会议失去采集。
- **回声提醒**：`both` 模式里麦克风会拾到扬声器声音，可能产生重复识别。建议戴耳机，或用 `[audio] mic_gain` / `loopback_gain` 调平衡。
- 查看可用设备：`python run.py --list-devices`（会同时列出输出、环录、输入三类设备）。

### 🌏 自动识别中文与英文

逐句判定语种，并据此**自动切换互译方向**。两条技术路径的能力不同，需明确区分：

| 引擎 | 判定方式 | 准确度 | 配置 |
|---|---|---|---|
| **SenseVoice（推荐）** | `language="auto"`，模型输出 `<\|zh\|>` / `<\|en\|>` 标签（声学层） | 高，原生多语种 | `[asr] auto_lang = true`、`sv_lang = "auto"` |
| **Vosk** | 单语模型，需配第二套模型并行解码，按**词级平均置信度**挑选 | 中等，启发式兜底 | `[asr] alt_model_dir = "models/vosk-model-small-cn"` |

Vosk 双模型路由说明：两个模型同时解码同一段 PCM，比较各自的词级置信度（差值 ≥ 0.15 即采信高的一侧），差值不足时回退到「汉字数 vs 英文词数」的字符启发式。实测英文语音下英文模型 conf≈1.0、中文模型的音译汉字 conf≈0.52–0.75，置信度判据能纠正「中文模型把英文听成『息肉 我 哪 植入 所以』」这类误判。**中英混说、极短句仍可能误判**，这类场景请用 SenseVoice。

未配置 `alt_model_dir` 时，Vosk 退化为「按识别文本猜语种」——只影响语种徽标与翻译方向，**不改变识别结果本身**（单语模型听另一种语言依旧会出错）。

互译方向规则（`[translate] auto_direction = true`）：当检测到的语种**恰好等于**配置的 `target_lang`，自动翻到对侧，否则保持配置。

| 配置 `target_lang` | 识别到中文 | 识别到英文 |
|---|---|---|
| `zh` | → `en`（自动翻转） | → `zh`（保持） |
| `en` | → `en`（保持） | → `zh`（自动翻转） |

混合/未确定语种保持配置目标；设 `auto_direction = false` 即回到纯单向翻译。

### 🔻 按需翻译（默认关闭）

启动后**不翻译**：字幕正文只显示识别原文，`transcript.md` 也只写原文，不产生译文行，不发任何 HTTP 请求，自然也不会触发降级/限流提示。

点「翻译：关」按钮开启后，从**下一句**开始逐句翻译；会议中途可随时再关掉。语义约定：

- 关闭时**不补翻历史句子**，队列里已积压但尚未翻译的句子一律丢弃；已写出的译文保持不变。
- 总结功能不受影响：它读取已落盘的转写正文，与翻译开关无关。
- 不同互译方向的句子按 `(源语言, 目标语言)` **分组凑批**，绝不把「中译英」和「英译中」混进同一个请求。
- 想恢复「启动即翻译」：把 `[translate] start_on = true` 写入配置，或命令行加 `--translate`。

### 🔀 识别引擎切换

字幕窗设置条有一个**引擎下拉框**，可在运行时切换识别引擎，不必改配置、不必重启程序：

| 引擎 | 特点 | 适用场景 |
|---|---|---|
| **Vosk** | 流式逐词，模型小、启动快，**无 Python ABI 约束** | 英文会议、追求低延迟、Python 3.14 环境 |
| **SenseVoice** | 块级整句，识别更准、停顿即断句 | 中文/多语种会议、追求准确度（**需 Python ≤ 3.13**） |

切换行为的设计要点：

- **采集中不可切换**：识别器实例正被采集线程调用，换掉会撕裂状态。此时下拉框自动置灰，点击「停止」后恢复可用。
- **后台加载，不卡界面**：SenseVoice 首次加载需读模型（约 4 秒），切换在后台线程执行，界面保持响应。
- **失败不破坏现状**：依赖缺失、模型未下载、ABI 不兼容等情况下切换会失败，此时**保持原引擎继续工作**，并把失败原因写进提示区（如 `✗ 切换到 sensevoice 失败：模型目录不存在：…`），下拉框回滚到当前真实引擎，绝不出现「显示与实际不一致」的中间态。
- **线程安全**：后台线程的结果经队列回主线程处理。tkinter 不是线程安全的，跨线程直接调 `root.after()` 会抛 `main thread is not in main loop`，本项目不采用该写法。

切换后当前会话的 `transcript.md` 头部会记录实际使用的引擎。切换不写配置文件，重启后仍以 `config.toml` / `config.local.toml` 中的 `[asr] engine` 为准——**想固化选择就改配置**。

### SenseVoice 可用性排查（2026-10-27 实测结论）

SenseVoice 依赖 ONNX 运行时与分词器，版本组合非常挑剔。以下是逐项实测后固化的结论，**照做即可跑通**：

| 症状 | 根因 | 解决 |
|---|---|---|
| `ImportError: DLL load failed ... 初始化例程失败 (WinError 1114)` | `onnxruntime` 与 Python ABI 不匹配 | Python 必须 **≤ 3.13**（推荐 3.12）；`onnxruntime==1.20.1` |
| 加载模型时段错误 `exit 139`（faulthandler 显示崩在 `LoadFromFile`） | `sentencepiece` 0.2.1 / 0.2.2 的 pyd 崩溃 | **钉 `sentencepiece==0.2.0`**（0.2.1/0.2.2 一律段错误） |
| `funasr-onnx` 安装时 numpy 版本冲突 | 它声明 `numpy<=1.26.4`，而 1.26.4 无 cp313 轮子 | 装 `numpy==2.2.6`，并对 funasr-onnx 用 `--no-deps` |
| 识别结果只有前半句，尾部丢失 | VAD 只在检测到后续静音时闭合分段，最后一句要等冲刷 | 已在 `drain_finals()` 中处理，停止采集时自动补写 |

关于段错误的排查要点：这类崩溃发生在 C++ 扩展内部，**与文件是否被加密、与 DLP 无关**——用 `LoadFromSerializedProto(内存 bytes)` 同样崩，且模型文件本身是明文 protobuf。判定方法是把版本挨个换过去做矩阵测试，而不是盯着文件。

完整环境搭建（Python 3.12）：

```bash
uv venv --python 3.12 .venv-sv
uv pip install --python .venv-sv/Scripts/python.exe ^
    "numpy==2.2.6" "onnxruntime==1.20.1" "sentencepiece==0.2.0" ^
    cffi PyYAML jieba kaldi-native-fbank librosa scipy soundcard
uv pip install --python .venv-sv/Scripts/python.exe --no-deps "funasr-onnx==0.4.3"

.venv-sv/Scripts/python scripts/download_sensevoice.py   # 下载模型
.venv-sv/Scripts/python scripts/probe_sensevoice.py      # 冒烟验证
```

用 3.12 环境启动整个程序即可同时拥有两个引擎（Vosk 走 ctypes 加载 DLL，在 3.12 上同样正常）：

```bash
.venv-sv/Scripts/python run.py
```

### 降级提示策略

主模型额度耗尽、渠道限流、服务商抖动时，翻译层会自动降级。**降级细节不进入字幕正文，只写控制台日志**：

| 场景 | 表现 |
|---|---|
| 首选模型失败 | 控制台一行「翻译降级：X → Y（HTTP 429 额度用尽）」，正文不显示 |
| 整条后端失败 | 控制台一行「翻译切到 Z 后端（X 不可用）」 |
| 主后端熔断 | 控制台一行「主后端已熔断，正在重试（每 60s 放行一次）…」 |
| 翻译整体停用 | 控制台一行「翻译已停用（连续 N 次失败）：短原因」，徽标转为「仅转写」 |
| 恢复首选路线 | 徽标自动清除，不再插入提示行 |

**状态由常驻徽标承载**（字幕窗顶部 `⚠ 降级 后端/模型`），字幕正文只保留「原文 + 译文」。
失败原因经 `Translator._brief()` 压缩（`HTTP 429 额度用尽 / 限流 / 模型未开通 / 超时`），
避免把整段 JSON 错误体刷到界面上。

实现要点：提示去重采用「语义签名」key（`<kind>:<backend>:<model>`），失败原因走一次性提示（`_note()`），
路线状态走状态变更回调（`_set_route()` → `route_state` / `route_sink`）。

控制台模式下对应打印 `[translate] ...` / `[route] 降级：primary/模型名`。

### 限流（HTTP 429）与额度耗尽的区别处理

`HTTP 429` 有两种截然不同的含义，混为一谈会造成两种事故：

| 后端返回 | 实际含义 | 处理方式 |
|---|---|---|
| `请登录 platform 进行实名认证以获取更高 rpm` | **RPM 限流**——发得太快，等配额窗口重开即恢复 | 进入 60s 冷却，不熔断、不计入停用计数，冷却到期自动放行重试 |
| `SetLimitExceeded / usage limit / 额度不足` | **额度耗尽**——需人工充值或提额 | 当作硬失败：熔断该后端、计入停用计数，跨后端兜底 |

这条区分很重要：

- 若把 **RPM 限流**当成硬失败，一次限流就会把后端熔断掉；连续几轮后整个翻译被**永久停用**，一场会议就再也译不出来了（实测中备用后端被限流即触发此链路）。
- 若把 **额度耗尽**当成限流，则会对着一个已停用的模型无限重试，每句都白等一个往返，拖慢实时字幕。

因此代码里对限流做了三件事：**不计入 `_fail` / `_backend_fail`（不熔断、不停用）**、**进入冷却期跳过该后端**、**冷却到期自动放行**（配额恢复即自愈）。同后端换模型对账号级限流无意义（实测 Agnes 三个模型共享同一份 1 req/min 配额），因此限流时直接换后端而不是换模型。

---

## 📄 输出产物

每次会议在 `output/meeting_YYYYmmdd_HHMMSS/` 生成一个目录：

```
output/meeting_20261022_143015/
├── transcript.md     完整纪要：头部元信息 + 逐句原文/译文成对 + 会议总结
├── summary.md        独立会议总结（五段式）
└── meeting.wav       原始录音（16 kHz / 16 bit / 单声道）
```

`transcript.md` 结构示例：

```markdown
# 会议双语纪要

- 开始时间：2026-10-22 14:30:15
- 识别语言：en → 翻译目标：zh
- 音频来源：loopback（自动中英识别已开启）
- 翻译开关：开启
- 采集方式：按 [audio] source 选择（系统环录 / 麦克风 / 两路混音）

## 逐句转写

**1** [00:00:03]
> The 261 kilowatt hour outdoor cabinet only supports Modbus TCP, RTU and CAN protocols.

261 千瓦时户外柜仅支持 Modbus TCP、RTU 和 CAN 协议。

## 会议总结

## 会议概要
...
```

**同一秒内连续开两场**会自动追加 `_2` / `_3` 后缀，绝不覆盖上一场记录。

---

## ⚙️ 配置说明

完整参数见 `config.toml`（通用模板）。常用项：

| 配置项 | 默认 | 说明 |
|---|---|---|
| `audio.source` | `loopback` | 采集源：`loopback` / `microphone` / `both` |
| `audio.microphone_id` | 空 | 留空用系统默认麦克风；`--list-devices` 查 id |
| `audio.mic_gain` / `loopback_gain` | `1.6` / `1.0` | `both` 模式下的两路增益平衡 |
| `asr.model_dir` | 英文 small 模型 | 中文会议改 `models/vosk-model-small-cn` |
| `asr.source_lang` | `en` | 会议发言语言（`en` / `zh`），自动识别失败时的兜底 |
| `asr.auto_lang` | `true` | 自动中英识别 + 自动互译方向 |
| `asr.alt_model_dir` | 空 | Vosk 第二语种模型目录；留空则单模型（推荐改用 SenseVoice） |
| `asr.sv_lang` | `auto` | `auto_lang=true` 时传给 SenseVoice 的 language |
| `translate.start_on` | `false` | **按需翻译**：默认启动不翻译，点按钮才开 |
| `translate.auto_direction` | `true` | 中英自动互译；`false` = 纯单向 |
| `translate.target_lang` | `zh` | 译文语言（自动互译时作为基准方向） |
| `translate.base_url` | 占位 | 任意 OpenAI 兼容端点 |
| `translate.model` | 占位 | 模型标识；配 `fallback_models` 做模型级降级 |
| `translate.timeout` | `20.0` | 单次翻译超时（秒），太小易误判失败 |
| `translate.system_prompt` | 通用译员 | 行业术语/风格约束，按需改写 |
| `[[translate.alt_backends]]` | 示例占位 | 备用后端，可重复配置多个 |
| `summary.enabled` | `true` | 停止时是否自动总结 |
| `summary.system_prompt` | 五段式 | 会议纪要结构，可按你的规范改写 |
| `ui.autostart` | `false` | 是否自动开始采集 |
| `ui.theme` | `"dark"` | 界面配色：`dark` / `light`，状态条按钮可热切换 |
| `audio.save_audio` | `true` | 是否留档 WAV |

常用命令行覆盖：`--source microphone`、`--translate`（启动即翻译）、
`--no-translate`（启动不翻译，默认）、`--list-devices`（列出三类音频设备）。

**配置文件加载优先级**：命令行 `--config` > `config.local.toml` > `config.toml`。

---

## 🧪 测试

项目自带 11 组测试脚本，覆盖从识别到生命周期到后端回退的完整链路：

```powershell
python tests\smoke_test.py             # 识别 / 翻译 / 管线 冒烟
python tests\feature_test.py           # 配置 / MD 结构 / 停止总结 / 清屏
python tests\exit_test.py              # 各种退出方式下总结都不丢
python tests\lifecycle_test.py         # 开始 / 停止 / 清屏 / 重开 会话生命周期
python tests\backend_fallback_test.py  # 翻译后端回退、熔断与模型降级
python tests\degrade_badge_test.py     # 降级提示去重 + UI 徽标端到端
python tests\ui_test.py                # 字幕窗渲染与事件分发
python tests\real_capture_test.py      # 真实放音 → 环录 → 识别端到端
python tests\engine_switch_test.py     # 引擎切换：构建 / 切换 / 失败回滚 / 末句冲刷
python tests\engine_ui_test.py         # 引擎下拉框：禁用态 / 成功回填 / 失败回滚
python tests\new_features_test.py      # 三音频源 / 自动中英识别 / 按需翻译
```

`real_capture_test.py` 会真实占用音频设备，请先关闭正在运行的实例。
`new_features_test.py` 完全用 mock 设备与 mock 翻译后端，不依赖声卡或网络。

`new_features_test.py` 的关键覆盖：

| 分组 | 验证点 |
|---|---|
| 采集层 | 三种源构造与非法值回退、旧名兼容、双路数值混音、缺数据静音补齐、正常退出 |
| 语种层 | 中/英/中英混合/空串判定、中文技术发言夹带型号、互译方向四种组合、引擎标签归一化、双模型置信度判据 |
| 编排层 | 默认关闭翻译、关闭时零请求、开关事件、逐句目标语言透传、不同方向拆批、设备预检与采集中拒绝切换、会话头记录 |
| UI 层 | 翻译按钮与徽标同步、音源下拉三选项与初值、语种徽标更新、采集中禁用 |

`backend_fallback_test.py` 覆盖 37 项断言，其中降级提示相关的一组专门验证「只提示一次」：

| 用例 | 验证点 |
|---|---|
| 14a | 主模型持续失败时，同类降级提示全场只出现一次（不逐句刷屏） |
| 14b | 降级状态通过徽标回调（`route_sink`）暴露，而不是靠反复弹提示 |
| 14c | 恢复首选路线后提示一次，并清除该路线的去重记录 |
| 15 | 同一后端的不同模型各自计一次，互不吞掉 |
| 16 | 全部后端不可用时，停用提示只出现一次，且携带真实失败原因 |
| 17 | 限流时自动降级到备用后端继续出译文；不熔断、不计停用、提示只一次 |
| 18 | 限流冷却到期自动放行，配额恢复即自愈并清掉限流记录 |
| 19 | 全部后端限流时**不**停用翻译（临时状态不该毁掉整场会议） |
| 20 | HTTP 429 的两种含义正确区分：rpm 提示=限流，SetLimitExceeded=额度耗尽 |

`degrade_badge_test.py` 走完整链路（mock HTTP 后端 + 真实 tkinter 窗口），断言：

- 8 句连续翻译（主模型恒 403）只产生 **1 条**降级提示
- 降级状态通过 `route` 事件与 `route_state` 暴露
- UI 徽标实际显示 `⚠ 降级 primary/m-good`
- 恢复首选路线后徽标自动清空

`engine_switch_test.py` 与 `engine_ui_test.py` 覆盖引擎切换的三条路径：

- **构建**：`build_asr()` 按名返回正确类型；未知引擎被拒绝且**实例不变**
- **切换**：成功时替换实例并同步 `engine` / `cfg.asr.engine`；切回同样成立；重复切到当前引擎是幂等操作
- **失败回滚**：采集中拒绝切换；依赖/模型缺失时保持原引擎并回滚下拉框
- **末句冲刷**：SenseVoice 分段拼接结果与整段识别**逐字一致**，尾部不再丢失
- **UI 一致性**：下拉框显示值与转写器实际引擎始终一致（成功回填、失败回滚）

> 这两组测试在缺少 SenseVoice 运行条件（无 Python 3.12 环境 / 未下模型）时会自动跳过相关断言，不会误报失败。

---

## 🧩 如何移植 / 二次开发

### 移植到其他平台

| 平台 | 难度 | 说明 |
|---|---|---|
| **Windows** | ✅ 已支持 | 采集依赖 `soundcard`（WASAPI），识别依赖 `libvosk.dll` |
| **macOS** | ⚙️ 需改造 | 采集换成 `sounddevice` + BlackHole/Loopback 虚拟声卡；`models/lib/` 换成 `libvosk.dylib`；`start.bat` 改 `start.sh` |
| **Linux** | ⚙️ 需改造 | 采集用 `pulseaudio` 的 `module-loopback`；UI 换 GTK/Qt 或改用 `pywebview`；打包为 AppImage |

跨平台改造点集中在两处，其余模块（识别封装、翻译回退、落盘、总结）**与平台无关，无需改动**：

```
需要替换：src/capture.py   （平台音频采集）
需要替换：src/ui.py        （可选，tkinter 在三大平台都可用）
无需改动：src/asr.py  src/translate.py  src/transcriber.py  summarize.py
```

### 接入自己的推理服务

只要服务暴露 `POST {base_url}/chat/completions` 且兼容 OpenAI 协议即可，包括：

- 本地部署：**Ollama**、vLLM、LM Studio、llama.cpp server
- 云端服务：任何提供 OpenAI 兼容 API 的推理平台
- 自建网关：Nginx 反代 + 鉴权，或企业内网统一模型网关

```toml
[translate]
base_url = "http://localhost:11434/v1"
api_key  = "ollama"
model    = "qwen2.5:7b-instruct"
```

### 换用其他识别引擎

识别引擎通过 `build_asr(cfg, engine)` 工厂统一构建（`src/transcriber.py`），新增引擎只需实现下列接口并在该工厂里加一个分支：

```python
class ASREngine:
    def accept(self, pcm_bytes: bytes) -> str | None: ...
        # 喂 16 kHz / 单声道 / 16-bit PCM；返回 None=尚未成句，返回 str=完整一句
    def partial(self) -> str: ...
        # 中间结果（块级引擎可恒返回 ""）
    def drain_finals(self) -> list[str]: ...
        # 流结束时冲刷残余的整句；不实现则最后一句会丢
    def reset(self) -> None: ...
    def close(self) -> None: ...
```

内置两套实现：`src/asr.py`（Vosk，ctypes 直绑 `libvosk.dll`）与 `src/asr_sensevoice.py`（SenseVoice，funasr-onnx）。两者接口一致，因此 `src/transcriber.py` 及其下游管线完全无需改动。

新增引擎后建议同步补一条 `tests/engine_switch_test.py` 风格的用例，验证构建、切换、失败回滚三条路径。

> 注意 `drain_finals()`：解码器与 VAD 都要等到「确认没有后续语音」才会吐出最后一句。不实现它，会议的最后一句会在停止时丢失——这不是理论问题，本项目的 SenseVoice 引擎就踩过这个坑。

可替换为 Whisper / faster-whisper / FunASR / 云端 ASR 等。

### 定制会议纪要结构

改 `config.local.toml` 中的 `summary.system_prompt` 即可，例如换成"行动项 + 责任人 + 截止日期"三段式。纪要只依据转写内容生成，提示词里明确约束可防止模型臆造。

### 增加导出格式

`src/transcriber.py` 中的 `_write_translation()` 是唯一写盘入口，在其后追加 DOCX / PDF / Notion / 企业微信 导出即可，不影响既有链路。

---

## ❓ 常见问题

<details>
<summary><b>字幕窗打开了，但一直没反应？</b></summary>

1. 确认点过「▶ 开始」（打开工具不会自动录音）
2. 运行 `python run.py --list-devices` 查看默认输出设备是否正确
3. 确认系统音量不为 0，且会议声音走的是**默认输出设备**

</details>

<details>
<summary><b>打开后只有原文，没有译文？</b></summary>

这是**默认行为**（按需翻译）。点字幕窗第二行的「**翻译：关**」按钮即可开启，控制台模式
用 `python run.py --translate` 启动。若想每次都自动翻译，在配置里设
`[translate] start_on = true`。关闭期间不会发出任何翻译请求，也不会触发降级/限流提示。

</details>

<details>
<summary><b>切到麦克风后没声音 / 切换提示失败？</b></summary>

1. 运行 `python run.py --list-devices`，确认「输入设备（麦克风）」列表非空
2. Windows：设置 → 隐私和安全性 → 麦克风，允许桌面应用访问麦克风
3. 有多个输入设备时，用 `--list-devices` 查到 id 后写入 `[audio] microphone_id`
4. 切换会先解析设备句柄，设备不存在时**保持原音源不变**并把原因写在界面上，不会静默失败
5. `both` 模式下麦克风可能拾到扬声器回声，建议戴耳机或调低 `mic_gain`

</details>

<details>
<summary><b>中文会议被识别成英文（或反过来）？</b></summary>

- 用 **SenseVoice** 引擎并把 `[asr] auto_lang = true`、`sv_lang = "auto"`：
  模型会输出 `<|zh|>` / `<|en|>` 标签，逐句判定，这是唯一可靠的自动识别路径
- 用 **Vosk** 时，单语模型不会自动切语种。要么把 `model_dir` 换成对应语种的模型，
  要么配置 `alt_model_dir` 启用双模型路由（启发式，中英混说可能误判）
- 顶部语种徽标会显示每句实际判定结果（如「中文 → 英文」），可据此判断是哪一层出问题
- 只想固定单向翻译：设 `[translate] auto_direction = false`

</details>

<details>
<summary><b>识别没有结果 / 识别成乱码？</b></summary>

- `asr.model_dir` 与 `asr.source_lang` 必须匹配（英文会议用英文模型）
- 采样率固定 16 kHz，不要改 `audio.sample_rate`
- 语速过快或重音过重时，识别准确率会明显下降

</details>

<details>
<summary><b>翻译一直失败？</b></summary>

- 检查 `secrets/` 下的密钥文件是否非空
- 某些平台的 `GET /models` 返回的是**全量模型目录**，不代表你的账号已开通该模型。
  用 `python check_ark.py` 之类脚本做**真实调用探测**才能确定可用性
- 检查 `summary.system_prompt` / `translate.system_prompt` 是否超出长度限制

</details>

<details>
<summary><b>降级提示只出现一次，但当前用的哪个模型？</b></summary>

降级状态由字幕窗顶部的**常驻徽标**表达（`⚠ 降级 后端/模型`），不是靠反复弹提示。
控制台模式对应打印 `[route] 降级：primary/模型名`。徽标在恢复首选路线后自动消失。

若徽标一直不消失，说明首选模型/后端持续不可用——检查对应渠道的额度与可用性。
实现细节见上文「降级提示策略」。

</details>

<details>
<summary><b>提示「后端触发限流」怎么办？</b></summary>

这是**临时**状态，不是故障。程序已自动处理：该后端进入 60 秒冷却（期间直接跳过，不白等往返），
冷却到期自动放行重试，配额恢复即自愈。**不会**因此熔断后端或停用翻译。

若该提示反复出现，说明你撞上了服务商的速度上限：

- **Agnes**：报错文案是「请登录 platform 进行实名认证以获取更高 rpm」——未实名认证账号只有 **1 请求/分钟**，
  且该配额是**账号级**的（`agnes-2.5-flash` / `agnes-3.0-flash` / `agnes-2.5-pro` 共享同一份额度，
  换模型无效）。实时会议场景建议先完成实名认证提升 RPM。
- **火山方舟**：若提示的是「额度不足 / SetLimitExceeded」，那是**额度耗尽**（需人工充值）而非限流，
  程序会按硬失败处理并自动切到备用后端。

实测数据与完整说明见上文「限流（HTTP 429）与额度耗尽的区别处理」。

</details>

<details>
<summary><b>报 <code>DLL load failed</code> / <code>DLL 初始化例程失败</code>？</b></summary>

这是 **onnxruntime 与 Python ABI 不匹配**，不是文件损坏：

| 报错 | 原因 | 解法 |
|---|---|---|
| `onnxruntime_pybind11_state: DLL 初始化例程失败`（WinError 1114） | cp314 的 onnxruntime（1.24.1+）与 Python 3.14 不兼容 | 换 Python 3.12/3.13 + `onnxruntime==1.20.1` |
| `No module named numpy` | 用系统解释器 `--user` 安装，文件被 DLP 改名成 `.IPGSD` | 改用项目内 venv |

核对命令：`python -c "import onnxruntime; print(onnxruntime.__version__)"` 能打印版本号才算装好。

</details>

<details>
<summary><b>加载 SenseVoice 模型时段错误 <code>exit 139</code>？</b></summary>

这是 `sentencepiece` 扩展崩溃，**与文件是否被加密、与 DLP 无关**。

判断方法：崩在 `SentencePieceProcessor.Load()`，且用 `LoadFromSerializedProto(内存 bytes)`
同样崩——内存数据不可能有加密问题，说明崩点在 pyd 内部。

| 版本 | 本机表现 |
|---|---|
| `sentencepiece==0.2.1` / `0.2.2` | **一律段错误**（exit 139；faulthandler 栈显示崩在 `LoadFromFile`） |
| `sentencepiece==0.2.0` | **正常**（cp312 Windows 轮子存在，vocab=25055） |

解法：钉 `sentencepiece==0.2.0`，并用 Python 3.12 环境。

> 既往记录里「0.2.0 无 Windows 轮子」的结论不成立——cp312 轮子是有的，
> 只是此前一直在 3.13 / 3.14 上试，从未在 3.12 上验证过。

排查这类崩溃的通用方法：把版本挨个换过去做矩阵测试，而不是盯着文件看。

</details>

<details>
<summary><b>SenseVoice 识别结果只剩前半句，尾部丢失？</b></summary>

VAD 只在检测到**后续静音**时才闭合分段，因此最后一句语音要等到流结束冲刷才会吐出。
若引擎没有实现 `drain_finals()`（流结束时冲刷残余），会议的最后一句就会丢失。

本项目已在 `SenseVoiceStream.drain_finals()` 与 `VoskASR.drain_finals()` 中实现，
并在 `MeetingTranscriber.stop()` 时调用。验证方式见
`tests/engine_switch_test.py` 的「末句冲刷」用例——分段拼接结果应与整段识别**逐字一致**。

</details>

<details>
<summary><b>报 <code>module 'soundcard' has no attribute 'default_speaker'</code>？</b></summary>

DLP 把 `site-packages` 里的 `.py` 批量改名成 `.IPGSD`，soundcard 退化成了空壳 namespace 包。
排查：`import soundcard; print(soundcard.__path__)` 出现 `_NamespacePath(...)` 即已损坏。
解法：改用项目内 venv，或 `pip install --no-cache-dir --target <干净目录> soundcard==0.4.6 cffi`
再把该目录加进 `PYTHONPATH`。

</details>

<details>
<summary><b>会议中途退出，纪要丢了吗？</b></summary>

不会。逐句内容在识别完成时**就已实时写入** `transcript.md`；只有"总结"部分可能因强制杀进程而缺失，可用补生成脚本修复：

```powershell
python summarize.py --all
```

</details>

<details>
<summary><b>清屏会不会删掉记录？</b></summary>

不会。「清屏」只操作界面控件，磁盘文件完全不动。

</details>

<details>
<summary><b>录音占多大空间？</b></summary>

16 kHz / 16 bit / 单声道 ≈ **115 MB/小时**。不需要留档时把 `audio.save_audio` 设为 `false`。

</details>

---

## ⚖️ 合规与使用须知

- **录音前请征得与会者同意**，遵守所在司法辖区的录音、隐私与数据出境法规
- 本工具可捕获**系统输出音频**（线上会议远端）与**麦克风输入**（现场环境音）。尤其注意：麦克风模式会录到会议室里所有人的声音及环境背景音，使用前务必明确告知并取得同意
- 音频识别在本机完成；**转写文本仅在翻译/总结开启时**发送到你配置的推理服务。默认配置下翻译关闭，不会外发任何文本；请自行确认该服务的数据处理条款
- 仓库不包含任何密钥、账号或机器信息；请不要把 `secrets/`、`config.local.toml`、`output/` 提交到版本库
- 识别模型的许可遵循其各自发布页说明

---

## 📄 License

[MIT](LICENSE) © Meeting-REC contributors

---

<div align="center">

**如果这个工具对你有用，欢迎点一个 ⭐ Star 和提 Issue。**

</div>
