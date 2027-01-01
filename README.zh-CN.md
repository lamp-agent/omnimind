# OmniMind · 全模态知识库

[English](README.md) · [LampOS 插件](integrations/lampos/README.zh-CN.md) · [MCP](docs/mcp.md) · [独立对话](docs/chat.md) · [共用资料库](docs/shared-library.md) · [服务接口](docs/server.md) · [容器部署](docs/deployment.md) · [评测](docs/evaluation.md)

OmniMind 可以把文字、文档、图片、录音和视频放进同一座知识库。你可以输入文字、拖入一段媒体，或从已找到的证据继续查相似内容。原件、页码、音视频时间段和历史版本都能回查。

![用 omnimind tour 打开的潮汐声音展](docs/assets/home-zh.png)

## 在本机运行

需要 Python 3.11 或更新版本，SQLite 需支持 FTS5 和 JSON 函数。以 Windows PowerShell 为例。

~~~powershell
git clone https://github.com/lamp-agent/omnimind.git
cd omnimind
python -m venv .venv
$env:Path = (Resolve-Path .\.venv\Scripts).Path + ";" + $env:Path
python -m pip install .
omnimind tour
~~~

上面的 `$env:Path` 设置只对当前 PowerShell 窗口有效。换窗口后，先回到项目目录，重新执行这一行。

打开[潮汐声音展](http://127.0.0.1:8766/)，在只读临时库里[体验五种资料](docs/tour.md#中文说明)。从展览说明打开海报、听入场提示音，在 PDF 第 2 页核对时间，或点击字幕跳到短片里的青绿波纹。按 Ctrl+C 关闭体验。不打开浏览器也可以运行 `omnimind tour --check` 检查样例。

要保留资料，在同一个终端继续运行以下命令。

~~~powershell
omnimind ingest examples/library -c 展览
omnimind search 潮汐
omnimind ask "潮汐声音展在哪里？"
omnimind serve
~~~

如果资料会持续更新，建议从第一次导入就用[文件夹同步](docs/folder-sync.md)。`ingest` 和 `sync-folder` 分别记录来源。对同一目录先后执行两种导入，检索时可能同时看到旧副本和新内容。已有安装请先看[备份与升级步骤](docs/recovery.md#升级现有安装)。

装完依赖后也可双击根目录的 [Start-OmniMind.cmd](docs/local.md)，它会按本机已安装的模型选择轻量库或神经库，两者与命令行默认库相互独立。打开 [本地工作台](http://127.0.0.1:8765/)，可以自行上传资料、提问、查看证据。命令行默认将资料保存在当前目录的 `.omnimind` 下，指定其他目录时用 `OMNIMIND_HOME`。PowerShell 启动器另用 `-DataDirectory` 指定目录。多个 Agent 共用资料时，建议[连接同一个服务并分别授权](docs/shared-library.md)。

根目录快捷方式不会自动启用 E5。按 [E5 安装说明](docs/e5.md)用 PowerShell 启动，示例中的单模型使用 `.omnimind-e5` 和端口 8777，[双模型](docs/e5.md#e5-with-embeddinggemma-2)使用 `.omnimind-e5-gemma` 和端口 8778。切换前按 Ctrl+C 停止旧服务，换库后重新导入原件。

## 查故障码，核对适用的手册

先运行 `omnimind demo`，看看两份资料对 E17 给出不同处理办法时，系统如何标出冲突。演示在临时目录运行，结束后清理。使用自己的资料时，在工作台选择「查编号」，输入 E17，填入型号和固件标签，如 `Model-X, v2`。勾选手册和速查表，核对「处理办法」，点击结果即可回看高亮原文。

[离线演示](docs/support-demo.md) · [编号与证据核对](docs/evidence-review.md) · [60 道合成工单评测](docs/support-benchmark.md)

业务应用可以指定手册[核对工单](docs/tickets.md)，也可以按部门和日期[查适用制度](docs/policies.md)。[LampOS 接入示例](docs/lampos-tickets.md)展示了如何把核实过的原文直接交给用户。[文件夹同步](docs/folder-sync.md)可跟进源文件的新增和修改。要把已删除的文件从当前检索中撤下，需显式启用 `--retire-missing`。

## 选择检索方案

| 需求 | 推荐配置 |
| --- | --- |
| 不下载模型，先跑通流程 | 默认 local，结合关键词、颜色、形状、声音频谱等特征，适合查原句、简单属性和相似媒体 |
| 本机语义检索 | [EmbeddingGemma 2](docs/gemma.md)，可联合处理图像、声音和视频采样帧 |
| 用中文描述查找照片 | [E5 和 Gemma 等权融合](docs/e5.md#e5-with-embeddinggemma-2)或[单独使用 E5](docs/e5.md)。需要支持 BF16 的 NVIDIA 显卡。分层模式支持让部分层常驻显存。重复提问可复用[查询向量](docs/query-cache.md) |
| 独立 GPU 推理服务 | [WeMM-Embedding-Omni](docs/embeddings.md)，配置官方 Transformers HTTP 接口 |
| 用中英文描述查环境音和视频音轨 | 在主索引旁增加 [CLAP 声音索引](docs/clap.md)，中文查询可接入[本地翻译](docs/translation.md) |
| 搜录音内容或截图文字 | 开启 [ASR 或 OCR](docs/enrich.md)，保留时间和区域信息 |
| 比对相同音轨或近似画面 | 使用 [gemma+signal](docs/embeddings.md)，为原始声学和画面特征单独计分 |
| 对比图片、PDF、录音或视频 | 显式启用[原始媒体复核](docs/perception.md)，可选 2 至 6 份证据送给已配置的模型。遗漏任一份引用时，系统会拒答 |
| 查多个来源 | 检索时按文档分组，或使用 `omnimind search 潮汐 --group-by document`，每份文档保留一个片段 |
| 让文字直达原件 | 在工作台把一段文字[关联到图片、录音或视频片段](docs/bindings.md)，双向回查 |
| 找原文中的单个事实 | 可用[本机抽取](docs/span-model.md)、[双模型核对](docs/quote-reader.md)或[短答与原文核对](docs/fact-reader.md)。Windows 可选 [`-FactReader`](docs/local.md)，工作台会高亮引文 |
| 给 Agent 接入 | [MCP 十四个只读工具](docs/mcp.md) 或 [LampOS 运行时扩展](integrations/lampos/README.zh-CN.md) |

请在首次入库前选定主编码器。更换主编码器需要新建主索引。按[本机指南](docs/local.md)准备好模型后，双击 [Start-OmniMind-Audio.cmd](Start-OmniMind-Audio.cmd) 即可启用中英文声音检索。旧库请按[补齐声音索引](docs/local.md#旧库补齐声音索引)指定模型和实际资料库路径，原有引用保持不变。

默认方案没有通用语义理解能力。问答从文字证据中提取答案，依赖视觉和声音细节的问题需要额外启用转写、OCR 或描述，也可接入[受约束的模型合成](docs/answers.md)。

## 保留图片细节

使用本地 Gemma 时，可运行 `.\Start-OmniMind.cmd --rgb-images`。新导入的图片和按图片文件发起的查询会跳过二次 JPEG 压缩。预览和 OCR 保持原样。在设置里可查看两种输入方式对应的图片文件数。旧图片按同一来源重新导入后才会生成新版，旧引用仍可查。[查看本机配置](docs/local.md)

## 在 PDF 里按页查找

在工作台选择“PDF 页面”，或运行 `omnimind search-pages "租金支出" -c reports`。结果每页只出现一次，点开可回查原文。运行 `omnimind page-index -c reports` 可以[补建每页的图文向量](docs/pages.md#中文说明)。补建期间仍能使用段落排名和整页词频。MCP 和 LampOS 均可在搜索工具里加上 `"group_by":"page"`。

## 在整份文档里找附件

在工作台选择“文档与附件”，或运行 `omnimind search-attachments "北厅" -n 5 --attachment-limit 5`。假设检索命中第 8 页，录音却关联在第 2 页，结果会同时保留命中页、[关联原文](docs/bindings.md#中文说明)和录音时间段。每份原件只占一个名额。附件按文中出现的顺序列出，打开原件才能核对它是否支持答案。

## 检索事件顺序

选择“音视频时段”，可以直接描述“先出现红色，然后出现蓝色，最后出现绿色”。命令行也可运行 `omnimind moments "先出现红色，然后出现蓝色，最后出现绿色"`。每条结果保留一到四段原始证据，默认相邻事件间隔不超过 3 秒。相似片段可能包含误报，点击时间段可回看原件。可以用[整句最低相似度](docs/moment-calibration.md)过滤一部分误报。默认不设置门槛，建议根据资料库内的命中和误报样本校准。

在工作台的检索策略中选择“先后顺序”，填写两个事件和最大间隔。也可以从命令行调用[顺序检索](docs/server.md)，例如 `omnimind sequence "红色" "蓝色" --max-gap 5`。结果会列出同一版本中按先后顺序出现的两个片段及其时间间隔。事件必须落在不同的、不重叠的时间段内。同一镜头内部的动作先后仍需回看原片。

## 在独立窗口对话

启动服务后，把 [examples/chat](examples/chat) 中的两份示例资料上传到同一个测试集合，打开[对话窗口](http://127.0.0.1:8765/?chat)。首轮问“松涛茶艺馆在哪里？”，点“在这些资料中追问”后再问“开放时间呢？”，可以在同一份手册的其他片段找到时间。需要查另一份资料时先解除限定。每个标签页在内存中保留最近 20 轮，刷新后清空。想补上追问中省略的主题，可以[选择最近的用户问题](docs/chat.md#结合最近的问题查资料)，核对后再发送。切换话题时建议只查本轮问题。[对话与检索接口](docs/chat.md)会用证据 ID 核对原件版本和访问权限。

![中文追问与原文引用](docs/assets/chat-zh.png)

## 让多个 Agent 共用一份资料

独立工作台和 LampOS 都可以使用同一套服务。运营方给不同业务 Agent 分配集合权限，业务系统通过 LampOS Agent API 调用。Codex、Claude、OpenClaw 可用 [MCP 桥接](docs/mcp.md)访问同一服务。跨机器使用时，模型只需在服务端加载一次。MCP 客户端分别配置只读令牌。LampOS 由运行时传递调用身份，知识库按应用、Agent、用户和实际调用者校验权限。[LampOS 扩展](integrations/lampos/README.zh-CN.md)提供九个只读工具。原有授权继续支持检索、展开证据、查事件顺序、定位音视频时段、查编号和核对证据。[原话定位](docs/moment-quotes.md#按字幕署名查原话)、工单核对和制度核对需要在工具名单中单独授权。搜索时加上 `attachment_limit` 可以同时返回多份文档关联的原件。展开证据时可传 `related_limit`，让业务 Agent 从原文追到关联附件，也可反向回查。

[双 Agent 示例](integrations/lampos/agents/README.md)演示如何让两个助手共享公共手册，各自保留私有资料。[业务 Agent 验收](integrations/lampos/acceptance/README.zh-CN.md)提供可复跑的中文查证示例。它让本地模型通过 LampOS Agent API 查阅授权手册，再打开原文，核对答案和证据编号。

## 版本与权限

同一租户和集合中，相同来源标识代表同一份资料。内容改变时发布新版本，默认只检索最新版。旧引用仍可打开。在工作台或通过接口删除资料会删除该来源的全部版本。移走[同步文件夹](docs/folder-sync.md)中的原件，默认保留已入库的内容。明确使用 `--retire-missing` 停用来源后，历史版本仍可回查。网页上传时，同一集合里同名文件会成为同一来源的不同修订。需要分别保存时，请先改名。

默认仅供本机使用。联网部署前请配置访问授权，并合理隔离资料目录。原件和索引以明文落盘。恢复备份后，可使用 [omnimind verify](docs/deployment.md) 核对原件哈希、历史版本与索引记录。手动配置的外部模型服务可能收到资料内容。详见[服务说明](docs/server.md)。

## 已知效果与代价

[中文评测总览](docs/scorecard.zh-CN.md)列出各项任务、可对照的公开结果与上线前验收建议。

- [检索缓存](docs/vector-cache.md)可复用预算内的部分向量。在 2,942 页的 Finance EN 文本库中对前五问复测，64 MiB 缓存的进程逻辑读取量下降 77.8%，五种方法的前 100 名各自与旧版一致。这项测试衡量读取开销。
- 在 [SciFact 的 300 道测试题](docs/evaluation.md)中，独立 BM25 基线的 nDCG@10 为 0.6398。内置关键词检索为 0.6794，混合检索为 0.6793，二者差异很小。叠加 [ONNX 重排](docs/rerank.md)后为 0.7122。Gemma 纯向量模式为 0.824。调整后的 Gemma 混合模式为 0.833，Recall@10 为 95.02%。这次调权参考了测试成绩，与纯向量模式的 nDCG 差异没有达到统计显著。CPU 重排把单次查询的中位耗时从 92 毫秒提高到 1.93 秒。
- [ViDoRe V3 金融文档](docs/vidore-reranked.md#finance-en-cross-domain-test)的 309 道英文题沿用人力资源领域选定的方法。nDCG@10 从图文等权的 0.5633 提高到三路合并的 0.6082，计入页面所属文档后为 0.6243，加入段落重排后为 **0.6414**。[公开对照](docs/vidore.md#published-pipeline-comparisons)中有系统达到 0.7667。
- [ViDoRe V3 HR 官方测试集](docs/vidore-fusion.md)的 318 道英文题中，整页 BM25、图文等权、三路排名合并的 nDCG@10 分别为 0.4844、0.5337、0.5781。加入页面所属文档的信息后为 0.5870，启用[段落重排](docs/vidore-reranked.md)后为 0.6055。该实验使用已有的页面图片和 Markdown，参数也参考了这批题。上传 PDF 的实际效果还取决于提取和 OCR。
- [ESC-50](docs/evaluation.md) 第一折的 400 条声音查询，以另外 1,600 条声音为候选。首条返回同类声音的比例，默认轻量模式为 30%，EmbeddingGemma 2 为 67%。
- 用[中英文场景描述找声音](docs/audio-evaluation.md)，在同一批 1,600 个候选中，单用 Gemma 首位命中 33/100，CLAP 加翻译为 93/100，融合后为 94/100，其中英文 49/50、中文 45/50。沿用旧版的 50 条英文类别查询，首位命中由 17 个提高到 46 个。候选库已用过，新增问题在评分前固定。
- 用 [FSD50K 的 256 条上传者描述](docs/audio-captions.md)各找回一条指定录音，Gemma、CLAP 和融合的首位命中分别为 25、113、118 条。融合与 CLAP 的前十命中均为 233 条。复测前修正了静音片段的排名。该数据集系列见于模型训练资料，无法排除训练重叠。
- 在[声音顺序测试](docs/audio-sequence.md)中，给相同的两段声音换序，100 次查询中有 99 次把正确录音排在首位，88 次同时找到覆盖各自事件至少一半的两段证据。这个实验使用 CLAP 加翻译，两段声音间人为留了 11 秒空白。
- [XM3600 中文搜图](docs/photo-fusion.md)有 7,174 条描述和 3,600 张照片。Gemma、E5、等权融合的 nDCG@10 分别为 0.81326、0.86530、**0.88217**。双模型首位命中 5,659 条，比单用 E5 多 168 条。固定 MTEB 快照 `b9df485` 中，[同一数据集修订版中文测试集的 12 条公开记录](benchmarks/results/xm3600-zh-references.json)最高为 0.86535。这项结论限于中文描述检索照片，双模型需要更多资源。
- [Flickr8k 完整测试集](docs/vision.md)有 1,000 张图和 5,000 条描述。Gemma 文搜图首位命中 81.76%，图搜文为 89.90%。同一协议下，CLIP ViT-B/32 分别为 55.24% 和 71.40%。两个模型各自的 6,000 份前十名列表，用同一批向量在真实库中逐条回放均一致。
- [PE-Video 前 32 条视频](docs/video.md)使用人工复核的英文描述检索。Gemma 首位命中 31 条，前五命中 32 条。样本为无声短视频，没有时间段标注。
- [两张图片联合核对](docs/compare-images.md)中，9B 模型在限定选项的大小比较题里答对 19/24，早先的 2B 模型答对 12/24。交换图片顺序再问，9B 模型两次都对的有 8/12 组。题目使用合成图卡。
- [MomentBench 有声视频子集](docs/moment.md)含 16 条视频。按时间交并比至少 0.5 计，顺序定位使 133 道正例的首位命中从 49 提高到 72，前五命中从 85 提高到 108。公开题参与过调试。默认检索对 24 道无答案题全部返回了候选。原始稠密检索加 0.75 门槛后，拦截了 14 道误报，前五正例命中从 85 降到 79。
- [MOSAIC 文档分组](docs/mosaic-coverage.md)让纯文字前五结果找全所需会话的题数从 619 增至 723，共 760 道可答题。代价是只展示一段时会丢细节。在带描述的版本上，能直接找到答案字样的题数从 287 降到 191。
- [原始附件检索](docs/mosaic-links.md)在 895 道题上使用同样的检索预算。显式关联使必需附件的可见数从 0 增至 1,294/1,539（84.08%）。仅计有原始分级标签的题目为 1,273/1,513（84.14%）。760 道可答题中有 542 道找全附件，135 道无答案题中也有 132 道出现了媒体候选。
- 0.4.0 版的[整篇文档追查附件实验](docs/attachment-ranking.md)同样至多返回 5 条初始命中和 5 条扩展结果，必需原件找回率增至 **1,452/1,539（94.35%）**，760 题中有 677 题找全。返回附件中必需项占比由 51.80% 降至 39.98%。按正文倒序查找时，找回率降至 54.91%。135 道无答案题全部出现了媒体候选，需要核对原件是否支持回答。
- [选择最近最多三个用户问题](docs/dialogue-history.md)来补充线索，同时保留本轮单查的前两条结果。在 3,269 轮英文追问中，前五条找全原文的有 1,538 轮。切换文档时找全了 382/883 轮，单查本轮问题为 408/883 轮。这项验证只衡量检索。
- [MultiDoc2Dial 的 3,269 轮追问](docs/dialogue-retrieval.md)中，只用当前问题检索时，前五条找全标注原文的有 1,157 轮。自动限定在上一轮首条命中的资料时为 642 轮。把上一轮来源和授权范围内其他资料结合后为 1,289 轮。Agent 仅在用户允许时开启 `include_other_sources`。
- [Natural Questions 公开开发集第三批留出题](docs/grounded-qa.md#panel-c-paired-comparison)中，短答匹配 58/175，答案和原文位置均匹配 44/175，正确拒答 160/175，总计 **204/350**。同一 9B 模型下，双模型核对通过 190/350。配对差值为 +4 个百分点，95% 区间为 −0.57 至 +8.57 个百分点，尚不能确认稳定领先。
- [中英业务问答](docs/business-qa.md)使用 22 份虚构资料，中文通过 16/20，英文通过 11/12。这项小规模测试不能推断实际业务准确率。
- 在 7 万条合成向量上，[USearch 近似检索](docs/ann.md)与精确检索的前十条重合率为 97.8%。该数字只衡量索引近似程度。

[MOSAIC 跨会话诊断](docs/mosaic.md)在首次对比阅读器时留出 895 道题。在其中 760 道可答题上，0.1.0 版纯文字输入的前五条会话召回率为 92.92%，默认阅读器的引用 F1 为 35.00%。其余 135 道单独统计拒答。实验阅读器在三类文本输入上的引用 F1 都下降，因此保留原默认值。已完成[全部 10,765 份关联原件的校验与解码](docs/mosaic-media.md)。原生媒体输入和官方裁判的端到端答题表现仍需另测。

## 如何验证

先运行 `.venv\Scripts\python -m pip install -e ".[dev]"` 安装开发依赖。运行 `.venv\Scripts\python -m pytest -q` 进行回归验证。运行 `.venv\Scripts\python -m benchmarks --suite synthetic` 和 `.venv\Scripts\python -m benchmarks --suite transfer` 可生成测试资料并对比稀疏、稠密与混合检索。生成样例用于诊断和回归。评估先进性还需以独立公开数据集和相同预算下的实测对照为准。

项目代码采用 [Apache-2.0](LICENSE) 许可证。模型和评测数据需遵循各自的授权条件。
