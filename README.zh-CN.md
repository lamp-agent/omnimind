# OmniMind · 全模态知识库

[English](README.md) · [LampOS 插件](integrations/lampos/README.zh-CN.md) · [MCP](docs/mcp.md) · [服务接口](docs/server.md) · [容器部署](docs/deployment.md) · [评测](docs/evaluation.md)

OmniMind 可以把文字、文档、图片、录音和视频放进同一座知识库。你可以输入文字、拖入一段媒体，或从已找到的证据继续查相似内容。原件、页码、音视频时间段和历史版本都能回查。

![OmniMind 中文工作台](docs/assets/home-zh.png)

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

装完依赖后也可双击根目录的 [Start-OmniMind.cmd](docs/local.md)，它会按本机已安装的模型选择轻量库或神经库，两者与命令行默认库相互独立。打开 [本地工作台](http://127.0.0.1:8765/)，可以自行上传资料、提问、查看证据。默认资料保存在当前工作目录的 `.omnimind` 下。需要让多个客户端共用同一个库时，请将 `OMNIMIND_HOME` 设置成相同的绝对路径。

## 选择检索方案

| 需求 | 推荐配置 |
| --- | --- |
| 不下载模型，先跑通流程 | 默认 local，结合关键词、颜色、形状、声音频谱等特征，适合查原句、简单属性和相似媒体 |
| 本机语义检索 | [EmbeddingGemma 2](docs/gemma.md)，可联合处理图像、声音和视频采样帧 |
| 独立 GPU 推理服务 | [WeMM-Embedding-Omni](docs/embeddings.md)，配置官方 Transformers HTTP 接口 |
| 搜录音内容或截图文字 | 开启 [ASR 或 OCR](docs/enrich.md)，保留时间和区域信息 |
| 比对相同音轨或近似画面 | 使用 [gemma+signal](docs/embeddings.md)，为原始声学和画面特征单独计分 |
| 直接核对原始画面和音频 | 显式启用[原始媒体复核](docs/perception.md)，将选定的证据发送给已配置的模型 |
| 给 Agent 接入 | [MCP 六个只读工具](docs/mcp.md) 或 [LampOS 运行时扩展](integrations/lampos/README.zh-CN.md) |

请在首次入库前选定编码器。切换模型需要新建索引。默认方案没有通用语义理解能力。问答从文字证据中提取答案，依赖视觉和声音细节的问题需要额外启用转写、OCR 或描述，也可接入[受约束的模型合成](docs/answers.md)。

## 检索事件顺序

使用 [顺序检索](docs/server.md) 时，输入两条描述，例如 `omnimind sequence "红色" "蓝色" --max-gap 5`。结果会列出同一版本中按先后顺序出现的两个片段及其时间间隔。事件必须落在不同的、不重叠的时间段内。同一镜头内部的动作先后仍需回看原片。

## 让多个 Agent 共用一份资料

独立工作台和 LampOS 都可以使用同一套服务。运营方给不同业务 Agent 分配集合权限，业务系统通过 LampOS Agent API 调用。Codex、Claude、OpenClaw 可用 [MCP 桥接](docs/mcp.md)访问同一服务。跨机器使用时，模型只需在服务端加载一次。每个客户端单独配置只读令牌，服务端按请求重新校验。

## 版本与权限

同一租户和集合中，相同来源标识代表同一份资料。内容改变时发布新版本，默认只检索最新版。旧引用仍可打开。删除文件会删除该来源的全部版本。不同目录中同名文件应当指定不同的来源标识。

默认仅供本机使用。联网部署前请配置访问授权，并合理隔离资料目录。原件和索引以明文落盘。恢复备份后，可使用 [omnimind verify](docs/deployment.md) 核对原件哈希、历史版本与索引记录。手动配置的外部模型服务可能收到资料内容。详见[服务说明](docs/server.md)。

## 已知效果与代价

- 在 [SciFact 的 300 道测试题](docs/evaluation.md)中，本地 BM25 基线、混合检索、叠加 [ONNX 重排](docs/rerank.md)的 nDCG@10 分别为 0.640、0.679、0.712。Gemma 纯向量模式为 0.824。调整后的 Gemma 混合模式为 0.833，Recall@10 为 95.02%。这次调权参考了测试成绩，与纯向量模式的 nDCG 差异没有达到统计显著。CPU 重排把单次查询的中位耗时从 92 毫秒提高到 1.93 秒。
- [ESC-50](docs/evaluation.md) 第一折的 400 条声音查询，以另外 1,600 条声音为候选。首条返回同类声音的比例，默认轻量模式为 30%，EmbeddingGemma 2 为 67%。
- [Flickr8k 完整测试集](docs/vision.md)有 1,000 张图和 5,000 条描述。Gemma 文搜图首位命中 81.76%，图搜文为 89.90%。同一协议下，CLIP ViT-B/32 分别为 55.24% 和 71.40%。两个模型各自的 6,000 份前十名列表，用同一批向量在真实库中逐条回放均一致。
- [PE-Video 前 32 条视频](docs/video.md)使用人工复核的英文描述检索。Gemma 首位命中 31 条，前五命中 32 条。样本为无声短视频，没有时间段标注。
- 在 7 万条合成向量上，[USearch 近似检索](docs/ann.md)与精确检索的前十条重合率为 97.8%。该数字只衡量索引近似程度。

[MOSAIC 跨会话诊断](docs/mosaic.md)分开检查会话找回率、引用和拒答。即使检索找对了会话，抽取式问答也可能遗漏证据。目前还没有完成官方全量端到端评分。

## 如何验证

运行 `.venv\Scripts\python -m pytest -q` 进行回归验证。运行 `.venv\Scripts\python -m benchmarks --suite synthetic` 和 `.venv\Scripts\python -m benchmarks --suite transfer` 可生成测试资料并对比稀疏、稠密与混合检索。生成样例用于诊断和回归。评估先进性还需以独立公开数据集和相同预算下的实测对照为准。

项目代码采用 [Apache-2.0](LICENSE) 许可证。模型和评测数据需遵循各自的授权条件。
