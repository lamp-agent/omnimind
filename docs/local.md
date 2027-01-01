# Windows local launcher · Windows 本地启动

For a computer without network access, use the [Windows offline kit](windows-offline.md). 无网络环境可用 [Windows 离线安装包](windows-offline.md#在离线电脑上安装)。

Use [scripts/start-local.ps1](../scripts/start-local.ps1) from a checkout in
Windows PowerShell 5.1 or PowerShell 7. The launcher runs one foreground server
at [http://127.0.0.1:8765/](http://127.0.0.1:8765/). Press **Ctrl+C** in that
terminal to stop it. The catalog and the original files remain on disk.

For an [existing installation](recovery.md#windows), use `-RequireExisting -DataDirectory 'D:\OmniMind\live'` with the actual library path. Run `-CheckOnly` before starting the service. Keep the same tenant and encoder.

[升级或迁移](recovery.md#升级现有安装)时请用 `-RequireExisting -DataDirectory 'D:\OmniMind\live'` 明确指定原库，路径换成自己的绝对路径。沿用原租户和编码器，先用 `-CheckOnly` 预检。快捷方式会根据当前源码目录选择默认库。

On Windows, the single-process server uses a selector with Python 3.11–3.13, 3.14 before 3.14.11 and 3.15 before 3.15.3. This lets it shut down after the browser [cancels a media transfer](https://github.com/python/cpython/issues/163645). The [selector supports up to 512 sockets](https://docs.python.org/3.12/library/asyncio-platforms.html#windows). For larger deployments use Linux or a Python version with the fix.

在 Windows 上使用 Python 3.11 至 3.13、3.14.0 至 3.14.10 或 3.15.0 至 3.15.2 时，单进程服务会采用 Selector，避免浏览器[中断音视频请求后服务无法退出](https://github.com/python/cpython/issues/163645)。此时[最多支持 512 个套接字](https://docs.python.org/3.12/library/asyncio-platforms.html#windows)。需要更多连接时可使用 Linux 或已修复的 Python 版本。

## One-click profiles · 双击启动

After installing a profile, double-click [Start-OmniMind.cmd](../Start-OmniMind.cmd) in the repository root. Run `.\Start-OmniMind.cmd --check` in PowerShell to check prerequisites without starting the server. The shortcut does not install packages, download models or contact an inference service. Run the PowerShell script directly to choose explicit locations or an alternative port.

- If both `.venv-neural\Scripts\python.exe` and `models\embeddinggemma-2\model.safetensors` exist, the shortcut selects the separate neural library, enables OCR and runs Gemma with signal matching on CPU. It also enables transcription if `models\whisper-tiny\model.bin` exists. Supply complete local snapshots. A partial snapshot can fail validation.
- Otherwise it selects the lightweight library using `.venv`. These two libraries are independent. A failure when starting the neural profile is reported to the user.

仓库根目录的 `Start-OmniMind.cmd` 会打开本地浏览器。神经模式需要 `.venv-neural` 环境，安装 `.[gemma,ocr,asr]` 并准备完整的本地模型目录。启动后首次推理会加载权重。查看终端输出可确认当前模式与资料目录。按 Ctrl+C 停止服务，资料会保留。脚本不自动下载模型。

## E5-Omni-7B on CUDA

Use the [E5 setup guide](e5.md) to install the dependencies and snapshot. The PowerShell launcher takes `-E5Path` and creates a separate `.omnimind-e5` library when serving. Add `-E5Stream` to trade repeated disk reads for lower GPU memory use. Preflight checks for files, packages and catalog compatibility. It skips weight hashes and CUDA initialization. The double-click shortcut keeps its usual Gemma and lightweight selection.

使用 [E5 安装说明](e5.md) 配置好模型后，在项目根目录运行以下两条命令。第一条检查依赖和文件是否齐全，第二条启动工作台。服务启动时校验权重，首次编码时检查显卡。

~~~powershell
.\scripts\start-local.ps1 -Environment .venv-e5 -E5Path models\e5-omni-7B -E5Stream -RgbImages -Port 8777 -CheckOnly
.\scripts\start-local.ps1 -Environment .venv-e5 -E5Path models\e5-omni-7B -E5Stream -RgbImages -Port 8777 -OpenBrowser
~~~

也可使用[双模型配置](e5.md#e5-with-embeddinggemma-2)。请显式传入 `-Encoder 'e5+gemma'` 和两个模型路径。启动器会把 Gemma 的精度设为 BF16，默认新建独立资料库 `.omnimind-e5-gemma`。单模型索引不能直接混用。

~~~powershell
.\scripts\start-local.ps1 -Environment .venv-e5 -Encoder 'e5+gemma' -E5Path models\e5-omni-7B -GemmaPath models\embeddinggemma-2 -E5Stream -RgbImages -Port 8778 -OpenBrowser
~~~

## 查询缓存与 E5 显存 · Query cache and E5 memory

同一用户在相同授权范围和集合内重复搜索相同文字时，可以复用查询向量。
首次查询仍需编码，每次检索都重新检查权限、读取资料库。缓存只在内存中保留向量，
服务停止后清空。调整缓存或常驻层数都无需重建索引。

- `-QueryCacheMB` 指定每个资料库的查询向量缓存上限（0–256 MiB），另有少量管理开销。
  Gemma、Gemma+signal、E5 和 E5+Gemma 默认 4 MiB，轻量模式默认 0。
- `-QueryCacheTTL` 指定向量有效期（0–86400 秒），默认 300 秒。容量或有效期设为 0 即关闭缓存。
- `-QueryBatchMS` 默认 0，设为 1–8 毫秒可将同一用户、权限和集合下的不同短问题合批。
  `-QueryBatchSize` 默认 4，允许 2–8 个问题。需要内置神经模型和有效的查询缓存。
  单个新问题会多等一会儿，相近结果的排序也可能变化。建议先[对照测试](encoder-latency.md)。
- `-E5ResidentLayers` 指定 E5 流式加载时常驻显存的前几层（0–28 层），默认 0。
  非零值需同时传入 `-E5Stream`。增加层数可减少后续读取权重的次数，也会占用更多显存。
- 使用 `-E5Stream` 时，也可以用 `-E5DecoderMB` 为解码层权重设置预算（0–65536 MiB，默认 0）。
  设置正数时请保持固定常驻层数为 0。首次加载时才会估算常驻层数，推理和其他模型另需显存。
- 在 `-E5Stream` 下可以加 `-E5HostMB 4096`，使用最多 4096 MiB 主机内存保留显存外的完整解码层。
  默认 0 关闭。请为模型加载和推理预留额外内存，详见 [E5 配置](e5.md)。

启动器忽略上述参数对应的环境变量，每次启动都请显式传入需要调整的参数。
下列命令分别预检两层常驻、关闭缓存和按预算常驻并合批。预检不检测显存余量。
确认参数后去掉 `-CheckOnly` 即可启动。

~~~powershell
.\scripts\start-local.ps1 -Environment .venv-e5 -E5Path models\e5-omni-7B -E5Stream -E5ResidentLayers 2 -QueryCacheMB 4 -QueryCacheTTL 120 -CheckOnly
.\scripts\start-local.ps1 -Environment .venv-e5 -E5Path models\e5-omni-7B -E5Stream -QueryCacheMB 0 -CheckOnly
.\scripts\start-local.ps1 -Environment .venv-e5 -E5Path models\e5-omni-7B -E5Stream -E5DecoderMB 8192 -E5HostMB 4096 -QueryBatchMS 6 -QueryBatchSize 4 -CheckOnly
~~~

Pass query cache, batching and E5 memory options on each launch. The launcher ignores their inherited settings.
Repeated text searches can reuse an in-memory query vector for the same user,
permissions and collection. Each search checks access and reads the current library.
Optional [query batching](query-cache.md) collects short questions under the same grant and collection.
Compare latency and rankings before enabling it. A single miss can wait longer and close matches can change order.
With [E5 streaming](e5.md), use either a fixed resident layer count or a decoder weight budget.
The model chooses the layer count on first load. Other weights and inference need additional GPU memory.
Preflight reports the settings and skips GPU memory checks. These options preserve the index.

## 已入库向量缓存 · Indexed vector cache

精确检索可复用已入库的向量块。`-VectorCacheMB` 控制内存预算，默认 64 MiB。
`-VectorSpillMB` 控制临时磁盘预算，默认 0。两项分别接受 0–65536 的整数，
设为 0 关闭对应缓存。启用磁盘缓存前，请确认资料库所在磁盘有足够空间。
临时文件含向量和序号，保存在资料库目录，请使用受保护的本地磁盘。
关闭资料库且最后一个读写请求结束后，系统自动释放这些文件。

~~~powershell
.\scripts\start-local.ps1 -VectorCacheMB 64 -VectorSpillMB 256 -CheckOnly
~~~

启动器忽略继承的 `OMNIMIND_CACHE_MB` 和 `OMNIMIND_VECTOR_SPILL_MB`。
核对预检输出中的 `Indexed vectors`，去掉 `-CheckOnly` 并保留其余参数即可启动。
这两项独立于上面的查询向量缓存。参阅[向量块缓存](vector-cache.md)和[负载评测](scale.md)。

Exact search can reuse [indexed vector blocks](vector-cache.md). The example sets a 64 MiB
memory budget and allows up to 256 MiB of temporary disk storage. Temporary files contain vectors
and sequence IDs under the library directory. Use private local storage with enough free space.
Closing the library releases these files once active readers and writers finish.
The launcher ignores inherited values for both settings. Check the
`Indexed vectors` line, then remove `-CheckOnly` to start with the same budgets.
Use the [load benchmark](scale.md) to compare configurations.

## 请求限额与审计 · Request limits and audit

~~~powershell
.\scripts\start-local.ps1 -RequestsPerMinute 120 -MaxInflight 4 -MaxUploadMB 64 -Audit -CheckOnly
~~~

去掉 `-CheckOnly` 后，上例为每个授权范围设置每分钟 120 次请求、最多 4 个同时处理的请求，
单个上传文件上限为 64 MiB。未配置授权文件时，本机客户端共享额度。请求频率或并发数超限返回
HTTP 429 和建议等待秒数，文件过大返回 HTTP 413。可通过 `GET /api/usage` 查看[当前授权的用量](usage.md)。

请求频率、并发限制和审计默认关闭，启动器忽略对应的继承值。启用 `-Audit` 后，服务将脱敏的
请求事件写入标准错误输出。请限制日志访问权限。省略 `-MaxUploadMB` 时保留原有
`OMNIMIND_MAX_UPLOAD_MB` 设置，未设置则每个文件上限为 512 MiB。

Remove `-CheckOnly` to apply these [per-grant limits](usage.md). Requests in local mode share one
allowance. Rate and concurrency limits return HTTP 429 with `Retry-After`. Oversized uploads return HTTP 413.
Use `GET /api/usage` to inspect the current grant. The launcher ignores inherited request rate,
concurrency and audit settings. The upload cap follows `-MaxUploadMB`, then `OMNIMIND_MAX_UPLOAD_MB`,
then the 512 MiB default. Keep audit output private.

## 可选 RGB 图片输入 · Optional RGB image input

本地 Gemma 配置默认用 JPEG 处理图片。若要避免再压缩一次，可在每次启动时加上
`--rgb-images`。先运行预检，确认显示 `Image input: rgb` 和正确的资料目录。

```powershell
.\Start-OmniMind.cmd --rgb-images --check
.\Start-OmniMind.cmd --rgb-images
```

也可以在原有 PowerShell 命令上加 `-RgbImages`。以下两条命令只做预检。

```powershell
.\scripts\start-local.ps1 -Environment .venv-neural -GemmaPath models\embeddinggemma-2 -Ocr -RgbImages -CheckOnly
.\Start-OmniMind.cmd --audio --index-pages --rgb-images --check
```

导入图片文件和用图片文件提问时，Gemma 和 E5 接收去除元数据、校正方向并处理透明度的
RGB 像素，最长边不超过 1,280 像素。预览和 OCR 继续使用 JPEG。
**切换输入方式不会自动更新旧图片。** 要让已有图片使用新方式，请在同一集合中
按原来源逐张重新导入，生成新版本。旧引用仍指向原版本。
启动器会清除继承的 `OMNIMIND_IMAGE_INPUT`。省略开关即恢复 JPEG。
轻量配置不支持此开关。双击入口找不到 Gemma 时，带 `--rgb-images` 启动会退出。

With local Gemma, pass `--rgb-images` to the shortcut or append `-RgbImages`
to the existing PowerShell command. Combine it with `--audio` or `--index-pages`
when those features are configured. Preflight with `--check` or `-CheckOnly`
to verify the library and input mode. The lightweight profile rejects this option.

For image imports and queries by image file, Gemma receives RGB pixels without
another JPEG encode. Processing strips metadata, corrects orientation, handles
transparency and caps the longest side at 1,280 pixels. Previews and OCR
continue to use JPEG. The launcher clears inherited image settings and sets
`OMNIMIND_IMAGE_INPUT=rgb` only in the opted-in child process. Omit the flag
to return to JPEG.

Changing modes leaves the library untouched. To update existing images, reimport
each one under the same source in the same collection. Each updated image gets
a new version. Earlier citations still refer to the original version.

## 可选 PDF 页面索引 · Optional PDF page index

已有 PDF 可直接按页检索。若还想独立比较整页图像和正文，可在启动服务前补齐[页面索引](pages.md#中文说明)。
快捷方式沿用原来的轻量或神经配置。先核对输出中的目录、编码器、租户、集合和已索引页数，再执行第二行。

```powershell
.\Start-OmniMind.cmd --check --index-pages
.\Start-OmniMind.cmd --index-pages
```

普通启动不会重建页面索引。首次使用请先导入 PDF，再次执行时会跳过有效向量。
自定义目录请沿用原来的启动参数并加上 `-IndexPages`。例如使用轻量库时可执行下列命令。

```powershell
.\scripts\start-local.ps1 -DataDirectory 'D:\libraries\reports' -IndexPages -CheckOnly
.\scripts\start-local.ps1 -DataDirectory 'D:\libraries\reports' -IndexPages -OpenBrowser
```

补索引需要已有资料库和写权限。无授权文件时，本机所有者默认使用 `local` 租户，
也可通过 `OMNIMIND_TENANT` 指定。配置 `OMNIMIND_ACCESS_FILE` 后，启动器仅处理
`OMNIMIND_TOKEN` 授权范围内的当前版本。令牌只读时可以预检。未提供令牌时，
预检会跳过受保护的页面统计。预检不会新建资料目录、写索引或执行推理。
若提示 SQLite 日志仍有待处理的内容，先正常关闭正在写入该库的进程，再重试预检。

Use `--index-pages` to build the optional PDF vectors for the shortcut's selected library
and then open the workspace. Add `--check` in either order for a read-only preflight.
For a custom profile, append `-IndexPages` to the existing PowerShell command.
The launcher prints the scoped page count before indexing and reports newly indexed
and reused pages afterward. The current library and encoder stay the same.

The library must already exist. On protected installations, supply a write grant
through `OMNIMIND_TOKEN` for the configured `OMNIMIND_ACCESS_FILE`. A read-only
grant can inspect coverage. Without a token, preflight skips protected page counts.
If the grant changes during indexing, the launcher stops before serving.
Completed pages and audio batches remain committed. Rerun with the intended
grant to resume. If a pending SQLite journal prevents a read-only check, close
the active writer normally and repeat the check.

## 可选中文搜声音 · Optional sound search

比如要用“海浪拍打礁石”检索录音或视频原声，可以在原有 Gemma 库上开启 CLAP 混合检索。
OPUS-MT 在本机将中文查询译成英文供 CLAP 使用，常规检索仍使用原文。
这项功能与 Whisper 转录相互独立。双击启动维持原配置，新增模型目录不会自动启用 CLAP 或中文翻译。
建议用文字描述声音，选择混合检索并将范围设为音频或视频。纯关键词检索不会调用 CLAP。

1. 在 `.venv-neural` 中额外安装 `.[clap,translation]`，将完整的
   [CLAP 快照](https://huggingface.co/laion/clap-htsat-unfused/tree/8fa0f1c6d0433df6e97c127f64b2a1d6c0dcda8a)
   放入 `models\clap-htsat-unfused`。按[翻译模型指南](translation.md)将五个文件放入
   `models\opus-mt-zh-en`，保留 `onnx` 子目录。
2. 执行 `.\Start-OmniMind.cmd --audio --check`。检查输出中的数据目录、租户和模型标识。
   `--check` 可放在 `--audio` 前后，始终只预检。预检会读取文件计算指纹，不加载权重推理。
3. 确认资料库和租户无误、预检通过后，运行 `.\Start-OmniMind.cmd --audio`。
   也可双击 [Start-OmniMind-Audio.cmd](../Start-OmniMind-Audio.cmd) 启动同一配置。该命令沿用 `.omnimind-gemma-signal`。缺少模型或运行环境时会退出，不会改用轻量库。
   新导入的音视频会同时建立声音索引。以后启动时仍需传入 `--audio` 才会启用这项功能。

### 旧库补齐声音索引

当前租户的可读范围内如有缺失或版本不匹配的声音向量，预检或普通声音模式启动会停止，
并提示使用 `omnimind audio-index`。原有资料仍可按原方式打开。需要补齐时先停止服务，
核对下列参数与自己的库一致，再显式运行带 `-IndexAudio` 的命令。

```powershell
$profileArgs = @{
    Environment = '.venv-neural'
    GemmaPath = 'models\embeddinggemma-2'
    ClapPath = 'models\clap-htsat-unfused'
    TranslationPath = 'models\opus-mt-zh-en'
    Ocr = $true
}
if (Test-Path -LiteralPath 'models\whisper-tiny\model.bin') {
    $profileArgs.WhisperPath = 'models\whisper-tiny'
}
.\scripts\start-local.ps1 @profileArgs -IndexAudio -OpenBrowser
```

`-IndexAudio` 需要已有资料库。它只处理有写权限的当前版本音视频，跳过匹配的声音向量，补齐缺失项，
替换旧版 CLAP 向量。它保留原文件、文档版本和通用索引。中途停止可再次执行。
单独启用或关闭中文翻译无需重算。若曾关闭 CLAP 导入新音视频，下次开启时可能需要再次补齐。
若只想检查，追加 `-CheckOnly`，该选项优先于 `-IndexAudio`。

若要同时补齐声音和 PDF 页面索引，沿用上面的配置，执行
`.\scripts\start-local.ps1 @profileArgs -IndexAudio -IndexPages -OpenBrowser`。
两项都使用同一授权，先处理声音，再处理页面。`-CheckOnly` 会阻止两项写入。
快捷方式的 `--audio` 只启用声音检索。已有声音索引完整时，可以与 `--index-pages` 同用。

本地无授权文件时，租户由 `OMNIMIND_TENANT` 决定，默认为 `local`。
启用 `OMNIMIND_ACCESS_FILE` 时，用受保护的环境变量 `OMNIMIND_TOKEN` 指定待检查的授权。
检索范围按令牌中的租户和集合确定。只读令牌可以预检，补索引必须使用写令牌。
未提供令牌时，启动器仅检查模型与通用编码器，提示声音覆盖情况未经核验。
多租户需分别检查各授权范围。服务端的每次 HTTP 调用仍使用请求者自己的令牌。

### Using the same library from the CLI

`--audio` opts the neural shortcut into CPU CLAP hybrid retrieval and local
Chinese query translation. For a lightweight library use the PowerShell
launcher with `-ClapPath` and omit `-GemmaPath`. Use `-DataDirectory` for a
custom library. The sound flags never select a different data directory.

To fill an existing catalog without starting the server, run the following
from the checkout in a separate PowerShell session. Replace the data path and
tenant with the ones printed during preflight. On a protected library, keep
the same access file and provide a write grant via `OMNIMIND_TOKEN`. Its
tenant and collections determine the allowed scope. Use `--collection NAME`
to limit a run or `--history` to include previous versions.

```powershell
$env:OMNIMIND_HOME = (Resolve-Path '.omnimind-gemma-signal').Path
$env:OMNIMIND_TENANT = 'local'
$env:OMNIMIND_CLAP_PATH = (Resolve-Path 'models\clap-htsat-unfused').Path
.\.venv-neural\Scripts\omnimind.exe audio-index
```

The CLI only needs the CLAP snapshot for this step. Check the same scope
again with `.\Start-OmniMind.cmd --check --audio`. If the launcher's output
says coverage was skipped, provide a grant to verify that tenant and its
collections before serving queries. The launcher never enumerates other tenants.

## 可选短答案阅读器 · Optional span reader

需要从证据中摘取人名、日期或地点等短答案时，可以单独传入 `-SpanPath`。
它只影响问答阶段，不会更换检索编码器、扩大访问权限或重建资料库。
两种双击启动方式都保留默认问答配置。要恢复默认配置，重新启动时省略这个参数。

1. 在现有环境中安装 `.[span]`，其中包括 `tokenizers` 和 `onnxruntime`。
   已有这两个依赖的环境可直接预检。
2. 准备支持的本地模型快照。示例将 [TinyRoBERTa](https://huggingface.co/onnx-community/tinyroberta-squad2-ONNX/tree/7c9f69b7e6228375169a4553bcfa6639152e3a69)
   放在 `models\tinyroberta-squad2`。也可以使用 [XLM-R](https://huggingface.co/onnx-community/xlm-roberta-base-squad2-distilled-ONNX/tree/484112fae76dde6ad01b640192d559cbc2d488e1)
   并将路径替换为 `models\xlmr-squad2`。从同一快照中取出 `tokenizer.json` 和
   `onnx\model_int8.onnx`，保留子目录结构。传入目录，不要直接传入 ONNX 文件。
3. 先用 `-CheckOnly` 检查依赖及模型文件。确认终端显示的阅读器、编码器和数据目录后再启动。

```powershell
.\.venv-neural\Scripts\python.exe -m pip install -e '.[span]'
.\scripts\start-local.ps1 -Environment .venv-neural -SpanPath models\tinyroberta-squad2 -CheckOnly
.\scripts\start-local.ps1 -Environment .venv-neural -SpanPath models\tinyroberta-squad2 -OpenBrowser
```

上例使用轻量库 `.omnimind-local`。`-Environment` 只选择 Python 运行环境。
若要打开已有 Gemma 库，请在原有启动参数上追加 `-SpanPath`，
保留原先使用的 `-GemmaPath`、`-DataDirectory` 以及选用的声音检索等参数。
核对回答时，打开引用的原段落，确认短答案与问题对应。

The PowerShell launcher accepts `-SpanPath` independently of Gemma, Whisper,
OCR and CLAP. The `span` extra installs the two CPU runtime dependencies.
Point to a supported local snapshot and run `-CheckOnly` to verify imports
and file hashes without opening an inference session. A missing or mismatched
snapshot stops startup. Keep your original library and authorization settings.
The launcher sets `OMNIMIND_ANSWER_READER=span` and `OMNIMIND_SPAN_PATH` only
for the selected child process. Neither shortcut enables the reader automatically.

## 短答与原文核对 · Checked short answers

先按[本机模型说明](fact-reader.md#local-setup)启动支持严格 JSON Schema 的服务。用当前 PowerShell 会话设置本机地址、模型别名和匹配的 `OMNIMIND_ANSWER_API_KEY`。请通过本机密钥管理工具配置密钥。工作台和模型要使用不同端口。

~~~powershell
$env:OMNIMIND_ANSWER_URL = 'http://127.0.0.1:8181/v1/chat/completions'
$env:OMNIMIND_ANSWER_MODEL = 'Qwen3.5-9B-Q4_K_M'
.\scripts\start-local.ps1 -FactReader -CheckOnly
.\scripts\start-local.ps1 -FactReader -OpenBrowser
~~~

`-CheckOnly` 检查配置格式，不会联系模型。启动后可在工作台确认“短答与原文核对”，再用已知资料测试答案和拒答。新模式会把问题、部分原文和复核所需的上下文发给指定的本机服务。确认服务的日志和转发设置符合资料使用要求。重新启动时省略开关即可恢复原配置。

Use `-FactReader` with a configured local chat endpoint. The launcher accepts only the numeric loopback URL shown above with a port between 1 and 65535 distinct from the desk port. `-CheckOnly` validates configuration without contacting the model. Preserve your original encoder, data directory and enrichment switches when reopening a library. Use either `-FactReader` or `-SpanPath`. The ordinary launch shortcuts continue to ignore inherited answer settings.

## Verify one local process end to end

Install the `dev`, `gemma`, `ocr` and `asr` extras in the same environment. Set `OMNIMIND_GEMMA_TEST_PATH` to a local snapshot and the `OMNIMIND_TEST_OCR_*` and `OMNIMIND_TEST_ASR_*` test variables from [the enrichment guide](enrich.md). Use a short recording and a clear image with a known phrase. Then run the optional CPU test.

```powershell
.\.venv-neural\Scripts\python.exe -m pytest -q tests/test_neural_integration.py -rs
```

To exercise sound indexing in the same test, install the `clap` and `translation` extras. Set `OMNIMIND_CLAP_TEST_PATH` and `OMNIMIND_TEST_TRANSLATION_PATH` to the corresponding model directories. This adds coverage and bilingual audio-score checks. Leave both unset for the base neural profile.

It creates an isolated temporary catalog and drives the HTTP application directly. It imports and searches a Chinese note, the two supplied samples, a generated video with audio and a PDF. It verifies evidence IDs, recognized words, the video time range and one cited answer. Modality filters deliberately limit the candidate set. Use [the evaluation suites](evaluation.md) to measure ranking quality.

## 快速开始

在仓库根目录打开 PowerShell。如果已经有安装依赖的 Python 3.11+ 虚拟环境，
直接用 `-Environment` 指定该环境的目录。首次安装可使用以下命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\scripts\start-local.ps1 -OpenBrowser
```

默认使用 CPU 上的轻量检索，支持文本、图片、音频、视频和文档，无需下载模型。
如果要用中文描述检索图片、声音或视频中的语义，请使用本地 Gemma 模式。
先按 [EmbeddingGemma 2 指南](gemma.md) 准备依赖和权重，再将下列示例中的路径替换为
本机对应路径。可将权重放在仓库外部，或放在 Git 忽略的本机 models 目录下。

```powershell
.\scripts\start-local.ps1 -Environment 'D:\envs\knowledge' -GemmaPath 'D:\models\embeddinggemma-2' -CheckOnly
.\scripts\start-local.ps1 -Environment 'D:\envs\knowledge' -GemmaPath 'D:\models\embeddinggemma-2' -OpenBrowser
```

传入 `-GemmaPath` 自动切换至 `gemma+signal`。默认使用 CPU，如已安装匹配的 CUDA 版
PyTorch，可追加 `-Device cuda` 或指定 `-Device cuda:0`。预检会导入所需库、读取本地模型
文件并计算标识，检查现有索引是否匹配。它不会生成新索引或执行模型推理。
实际运行时第一次需要编码的请求才会加载模型，建议先用少量资料验证。

默认模式和 Gemma 模式分别保存在仓库下的 `.omnimind-local` 与
`.omnimind-gemma-signal`。切换模型或启用 OCR、语音识别后，需要重新导入资料才能得到相应结果。
如果还要使用另一套权重，建议指定新的 `-DataDirectory`，避免混用不同的向量空间。
已有 CLI 索引也可通过此参数打开，编码器及权重须一致。

## English quickstart

Install the project once from the checkout using the first two commands above.
The launcher reads this checkout's source and uses the selected environment
for dependencies. It does not activate a virtual environment in your shell,
install software or fetch checkpoints. With the default lightweight profile,
run `.\scripts\start-local.ps1 -OpenBrowser`. For learned retrieval, prepare
[EmbeddingGemma 2](gemma.md) and pass `-GemmaPath` as shown above.

To start from a different working directory, give the script's absolute path.
Paths with spaces are supported. For example:

```powershell
& 'D:\projects\omnimind\scripts\start-local.ps1' -Environment 'D:\envs\knowledge' -DataDirectory 'D:\libraries\team local' -Port 8790
```

## Options

| Parameter | Purpose |
| --- | --- |
| `-Environment` | Existing environment directory with `Scripts\python.exe` or `python.exe`. Defaults to the checkout's `.venv`. |
| `-Encoder` | Defaults to `local`. A single model path selects `gemma+signal` or `e5`. Pass `-Encoder 'e5+gemma'` explicitly to combine both paths. |
| `-GemmaPath` | Local EmbeddingGemma 2 snapshot containing `model.safetensors`, processor, tokenizer and configuration files. |
| `-E5Path` | Local [E5-Omni-7B](e5.md) snapshot. Requires a BF16-capable CUDA device. |
| `-E5Stream` | Load E5 decoder layers as needed to reduce GPU memory use. Disabled by default. |
| `-E5ResidentLayers` | Keep the first 0–28 E5 decoder layers on the GPU. Defaults to 0. Positive values require `-E5Stream` and use more GPU memory to reduce repeated weight reads. |
| `-E5DecoderMB` | Decoder weight budget, 0–65536 MiB. Defaults to 0. Positive values require `-E5Stream` and zero fixed resident layers. |
| `-E5HostMB` | Host RAM for streamed E5 layers outside GPU memory, 0–65536 MiB. Defaults to 0. Positive values require `-E5Stream` and work with either GPU setting. |
| `-QueryCacheMB` | Per-library query vector budget, 0–256 MiB plus bookkeeping. Defaults to 4 for local Gemma and E5 profiles, including combinations, and 0 for the lightweight profile. |
| `-QueryCacheTTL` | Query vector lifetime in seconds, 0–86400. Defaults to 300. Setting either query cache option to 0 disables reuse. |
| `-QueryBatchMS` | Collect short text questions for 1–8 ms. Defaults to 0 (off). Requires a local neural profile and an enabled query cache. |
| `-QueryBatchSize` | Maximum distinct questions per group, 2–8. Defaults to 4. |
| `-VectorCacheMB` | Memory budget for indexed vector blocks, 0–65536 MiB. Defaults to 64. |
| `-VectorSpillMB` | Temporary disk budget for indexed vector blocks, 0–65536 MiB. Defaults to 0 (off). |
| `-RgbImages` | Use RGB input for image files with Gemma or E5. Defaults to JPEG. Reimport existing images to apply the change. |
| `-Device` | Defaults to `cpu` for Gemma and `cuda` with E5. Use `cuda:N` to select a specific GPU. Both models share the same device in the combined profile. |
| `-WhisperPath` | Local faster-whisper model directory with `model.bin`, `tokenizer.json` and `config.json`. CPU int8 transcription. |
| `-FactReader` | Use the specified local chat endpoint for an exact quotation and a separate support check. No reindexing required. |
| `-SpanPath` | Local short-answer reader directory with a pinned tokenizer and INT8 ONNX model. Works with either base encoder and needs no reindexing. |
| `-ClapPath` | Local CLAP snapshot. Sets `OMNIMIND_AUDIO_MODE=hybrid` and `OMNIMIND_CLAP_PATH`. Works with either base encoder. |
| `-TranslationPath` | Local OPUS-MT directory. Sets `OMNIMIND_TRANSLATION_PATH` for Chinese sound queries. Requires `-ClapPath`. |
| `-IndexAudio` | Explicitly fill missing or outdated current sound vectors in the authorized scope before serving. Requires `-ClapPath` and write permission. `-CheckOnly` always prevents writes. |
| `-IndexPages` | Index current PDF pages with the active encoder before serving. Requires an existing library and write access. Combine with `-IndexAudio` to fill sound vectors first. `-CheckOnly` prevents both writes. |
| `-Ocr` | Read visible text in images, PDF pages and representative video frames. |
| `-OcrFrames` | Enable OCR and also inspect additional sampled video frames. This costs more time. |
| `-DataDirectory` | Explicit catalog and object-store location. Defaults to separate `.omnimind-local` and `.omnimind-gemma-signal` directories under the checkout. |
| `-Port` | Local TCP port, default 8765. The listener is fixed to 127.0.0.1. |
| `-RequestsPerMinute` | Request starts per grant in a rolling minute, 0–60000. Defaults to 0 (off). |
| `-MaxInflight` | Simultaneous requests per grant, 0–4096. Defaults to 0 (off). |
| `-MaxUploadMB` | Positive integer in MiB per uploaded file. Overrides the inherited upload limit for this launch. |
| `-Audit` | Emit redacted JSON request events to standard error. Disabled by default. |
| `-CheckOnly` | Check dependencies, model fingerprints, selected CUDA device and existing index compatibility. No web server, inference or index creation. |
| `-OpenBrowser` | Open the workspace in your default browser after the web app responds. Otherwise follow the URL in the terminal. |

## Optional OCR and speech

Install extras in the same environment that runs the launcher. Supply a local
CTranslate2 Whisper snapshot. These steps assume the example virtual environment
already contains Gemma's dependencies.

```powershell
& 'D:\envs\knowledge\Scripts\python.exe' -m pip install -e '.[ocr,asr]'
.\scripts\start-local.ps1 -Environment 'D:\envs\knowledge' -GemmaPath 'D:\models\embeddinggemma-2' -WhisperPath 'D:\models\faster-whisper-small' -Ocr -OpenBrowser
```

For an offline CPU workspace without Gemma, omit `-GemmaPath` and keep either
or both enrichment options. Enrichment runs during ingestion. Re-import the
originals to populate new text and timestamps in older records.

## Connecting other clients

The launcher sets model and home options for its own Python process. It does
not change the caller's environment. For the CLI or [MCP server](mcp.md),
use the absolute data path printed at startup as `OMNIMIND_HOME`. Set
`OMNIMIND_ENCODER` to `local` or `gemma+signal`. For the latter, also provide
the same `OMNIMIND_GEMMA_PATH` and `OMNIMIND_GEMMA_DEVICE`. Match the enrichment
settings too. If using `--rgb-images`, set `OMNIMIND_IMAGE_INPUT=rgb` for
every CLI and embedded MCP process that opens this library. Each process
performing model inference can require a separate copy of the weights. When using
the HTTP bridge or LampOS, configure the service only. In MCP, choose
`kind=auto` for a search from a stored embedding. Choosing `kind=image` sends
the stored JPEG preview through image search.

共用同一资料目录的命令行和内嵌 MCP 进程，需要保持编码器、富化和图片输入配置一致。
启动器使用 `--rgb-images` 时，这些进程也应设置 `OMNIMIND_IMAGE_INPUT=rgb`。
远程 MCP 桥和 LampOS 共用服务时，统一设置服务端即可。用已有证据搜相似资料时，
MCP 的 `kind=auto` 复用原向量，`kind=image` 则使用已保存的 JPEG 预览。
在工作台设置中可以查看当前输入方式和有权限的所有集合中两种输入方式的图片文件数。

The launcher preserves `OMNIMIND_ACCESS_FILE` and `OMNIMIND_TENANT` if configured.
It keeps `OMNIMIND_MAX_UPLOAD_MB` unless you specify `-MaxUploadMB`. It uses `OMNIMIND_TOKEN` only for
page and sound coverage checks and indexing and removes it from the child environment.
`-FactReader` also keeps the local answer endpoint, model and optional API key.
Other inherited `OMNIMIND_*` settings,
including external API endpoints and LampOS integrations, are cleared in the
child. For a custom deployment, use `omnimind serve` with explicit settings
instead. The default loopback workspace grants local access to the selected
library. Use a grant file on shared machines. Keep private originals, model
weights, access grants and generated indexes out of source control.

If the port is busy, try `-Port 8790`. When the launcher reports an encoder
mismatch, keep the existing catalog intact and choose an empty directory for
the new model. Check a running local instance with
`Invoke-RestMethod http://127.0.0.1:8765/api/status` in a second terminal.
With access control enabled, make an authorized request.
