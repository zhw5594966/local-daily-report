# 本地日报助手（离线隐私版）

融合 **ActivityWatch 轻量窗口/AFK 心跳合并模型** 与 **screenpipe 事件驱动读屏理念** 的 Windows 本地桌面日报自动汇总软件。

## 核心特性
- **静默自动记录**：后台 1 秒心跳记录活跃窗口、空闲 AFK 状态与应用切换；事件驱动（窗口稳定停留或定时）内存截屏，画面无变化自动跳过。
- **本地 `D:\indra-ocr-tool` 离线识别**：常驻子进程预热本地 ONNX 模型（零冷启动），原始图像仅存在于内存并在识别后**立即销毁**，绝不落盘截图或视频。
- **9 大本地核心板块**：今日工作（3D/2D 时段热力柱图）、记忆时间线（搜索/词云/回放这一天/与 AI 对话/文本替换/一键复制）、生成报告（日/周/月报 + 9 套内置模板 + 自定义/AI 做模板）、历史报告、待办（支持 AI 提取）、热力图、应用记录（6 项 KPI + 时段流向/切换流向桑基图/柱图/饼图）、隐私保护、模型与设置。
- **自定义模型总结**：兼容所有 OpenAI Chat Completions 协议（DeepSeek、OpenAI、Ollama、LM Studio、通义、Kimi 等），支持分别指定「摘要模型」与「报告模型」；无模型离线时自动降级为本地规则汇总。
- **定时生成到固定目录**：支持按每日/每周/每月配置自动汇总任务，原子写入用户指定的固定本地文件夹，支持错过时间当日开机补跑。

## Windows 安装版

从 [GitHub Releases](https://github.com/zhw5594966/local-daily-report/releases/latest) 下载并运行
`LocalDailyReport-Setup-x64.exe`。安装包内置桌面界面、Indra OCR 1.1.2、CPU 运行时及模型，OCR 可离线使用。
安装版的数据默认保存在 `%LOCALAPPDATA%\LocalDailyReportAssistant`。如需迁移源码版数据，
请退出两个版本后将原 `data/daily_report.db` 复制到该目录。

OCR 使用 [Datalab Indra OCR 模型](https://huggingface.co/datalab-to/indra-ocr/tree/v1.1.0)。模型原样分发，
适用安装程序中随附的修改版 OpenRAIL-M 许可及其第 5 条使用限制。

## 源码版快速启动
- **桌面端（托盘常驻 + 独立窗口）**：双击 `启动日报助手.bat`
- **浏览器调试模式**：双击 `开发模式启动.bat`

## 首次使用建议
1. 打开软件后进入左侧 **「模型与设置」**：
   - 点击 **「检测 OCR 引擎」** 确认 `D:\indra-ocr-tool` 已就绪；
   - 填入你的自定义大模型 Base URL、Model 名称与 API Key（本地 Ollama 如 `http://127.0.0.1:11434/v1` 可留空 API Key），点击 **「测试连通性」** 并保存。
2. 进入 **「生成报告」** 下方的 **「定时自动汇总与固定目录输出」**，新增每日下班前（如 `18:00`）的定时导出任务并选择固定输出文件夹。
3. 关闭主窗口时软件会自动最小化至右下角系统托盘，继续静默记录；右键托盘图标可暂停/恢复记录、一键生成今日日报或退出软件。

## 构建 Windows 安装包

在 Windows x64 上先在 `frontend` 运行 `pnpm install --frozen-lockfile`。构建机需要一个已有的
Indra OCR 1.1.2 嵌入式 Python 3.12 运行时（含 PySide6、PyInstaller）和 v1.1.0 模型，
以及 Inno Setup 6 的 `ISCC.exe`。在仓库根目录运行：

```powershell
./packaging/build-windows.ps1 -OcrTool 'D:\indra-ocr-tool' -InnoCompiler 'C:\Tools\Inno Setup 6\ISCC.exe' -OcrModelLicense 'C:\Licenses\IndraModelLicense.txt' -QtLicenseDir 'C:\Licenses\Qt'
```

许可文件使用对应上游版本的原文。Qt 目录应包含 `LGPL-3.0-only.txt` 和 `GPL-3.0-only.txt`。
构建从不存在的 `build/windows` 目录开始，安装器也输出到这里。
