# OmniMind · 全模态知识库

[English](README.md) · [LampOS 插件](integrations/lampos/README.zh-CN.md) · [MCP](docs/mcp.md) · [服务接口](docs/server.md)

OmniMind 可以把文字、文档、图片、录音和视频放进同一座知识库。你可以输入文字、拖入一段媒体，或从已找到的证据继续查相似内容。原件、页码、音视频时间段和历史版本都能回查。

## 在本机运行

需要 Python 3.11 或更新版本，SQLite 需包含 FTS5。以 Windows PowerShell 为例。

~~~powershell
git clone https://github.com/lamp-agent/omnimind.git
cd omnimind
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\omnimind ingest examples/library -c 展览
.venv\Scripts\omnimind search 潮汐
.venv\Scripts\omnimind ask "潮汐声音展在哪里？"
.venv\Scripts\omnimind serve
~~~

打开 [本地工作台](http://127.0.0.1:8765/)，可以自行上传资料、提问、查看证据。默认资料保存在当前工作目录的 `.omnimind` 下。需要让多个客户端共用同一个库时，请将 `OMNIMIND_HOME` 设置成相同的绝对路径。

## 选择检索方案

| 需求 | 推荐配置 |
| --- | --- |
| 不下载模型，先跑通流程 | 默认 local，结合关键词、颜色、形状、声音频谱等特征，适合查原句、简单属性和相似媒体 |
| 本机语义检索 | [EmbeddingGemma 2](docs/gemma.md)，可联合处理图像、声音和视频采样帧 |
| 独立 GPU 推理服务 | [WeMM-Embedding-Omni](docs/embeddings.md)，配置官方 Transformers HTTP 接口 |
| 搜录音内容或截图文字 | 开启 [ASR 或 OCR](docs/enrich.md)，保留时间和区域信息 |
| 给 Agent 接入 | [MCP 六个只读工具](docs/mcp.md) 或 [LampOS 运行时扩展](integrations/lampos/README.zh-CN.md) |

请在首次入库前选定编码器。切换模型需要新建索引。默认方案没有通用语义理解能力。问答从文字证据中提取答案，依赖视觉和声音细节的问题需要额外启用转写、OCR 或描述，也可接入[受约束的模型合成](docs/answers.md)。

## 版本与权限

同一租户和集合中，相同来源标识代表同一份资料。内容改变时发布新版本，默认只检索最新版。旧引用仍可打开。删除文件会删除该来源的全部版本。不同目录中同名文件应当指定不同的来源标识。

默认仅供本机使用。联网部署前请配置访问授权，并合理隔离资料目录。原件和索引以明文落盘。手动配置的外部模型服务可能收到资料内容。详见[服务说明](docs/server.md)。

## 如何验证

运行 `python -m pytest -q` 进行回归验证。运行 `python -m benchmarks --suite synthetic` 和 `python -m benchmarks --suite transfer` 可生成测试资料并对比稀疏、稠密与混合检索。生成样例用于诊断和回归。评估先进性还需以独立公开数据集和相同预算下的实测对照为准。

项目代码采用 [Apache-2.0](LICENSE) 许可证。模型和评测数据需遵循各自的授权条件。
