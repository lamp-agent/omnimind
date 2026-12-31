# Verify the installed wheel

[中文说明](#中文说明) · [Single-node deployment](deployment.md)

Use a disposable Python environment with OmniMind's runtime dependencies already installed. Run these commands from a clean checkout where `dist/` contains only the newly built wheel. The installation replaces any editable copy in that environment.

In a clean checkout, build a source distribution and a wheel from that distribution. For offline builds, install the build frontend and Hatchling in advance, then add `--no-isolation` to the build command.

~~~sh
python -m build
python -I -B benchmarks/check_dist.py
~~~

The source distribution contains the installable package and project metadata. For examples, tests, integrations and documentation, use a full Git checkout. The check compares file names and contents in both distributions with the source tree. In a Git checkout it reads the list of runtime files from the current commit. It reports the SHA-256 of each archive. The installation steps below need no package index, API keys, model downloads or running service.

### Bash

~~~bash
(
  set -e
  shopt -s nullglob
  wheels=(dist/*.whl)
  if (( ${#wheels[@]} != 1 )); then
    echo "Expected exactly one local wheel in dist" >&2
    exit 1
  fi
  python -I -m pip install --no-deps --force-reinstall --no-index "${wheels[0]}"
  python -I -m pip check
  python -I -B benchmarks/wheel_smoke.py
)
~~~

### PowerShell

~~~powershell
$wheels = @(Get-ChildItem -LiteralPath ./dist -Filter '*.whl' -File)
if ($wheels.Count -ne 1) { throw 'Expected exactly one local wheel in dist' }
python -I -m pip install --no-deps --force-reinstall --no-index $wheels[0].FullName
if ($LASTEXITCODE -ne 0) { throw 'Wheel installation failed' }
python -I -m pip check
if ($LASTEXITCODE -ne 0) { throw 'Dependency check failed' }
python -I -B benchmarks/wheel_smoke.py
~~~

The check starts an isolated Python process in a temporary directory outside the checkout. It compares the installed distribution and package versions with `pyproject.toml`, verifies pip's recorded wheel digest, checks the packaged UI files against the source assets and loads the `omnimind` and `omnimind-mcp` entry points. It invokes both installed launchers. No network listener is needed.

The version reported by `omnimind --version` and the MCP initialization response must match the wheel. The version command leaves the library directory untouched.

The installed `omnimind tour --check` verifies the five bundled [gallery files](tour.md), including the links from text to three original media files, the guide's second page and the exact film cue. The check confirms the temporary workspace is gone and no persistent library was created.

The installed `omnimind ingest` command imports a sample document using the local encoder. The check reopens the temporary library, searches for the sample, asks a question and verifies the citation against the original document and exact quoted text. The installed `omnimind-mcp` process then lists its fourteen read-only tools over stdio, searches the same collection and opens the same evidence ID. The temporary library and home directory are removed on exit.

Success prints JSON with `ok`, `multimodal_tour_verified`, `citation_verified` and `mcp_citation_verified` set to `true`. CI includes `wheel_smoke.json` in each platform's results. A failed check exits with a nonzero status. For a separate build directory, install its single wheel and pass that directory to `--dist`.

## 中文说明

请在已装好运行依赖的独立 Python 环境里操作。安装步骤会替换该环境中的可编辑版本。在干净的项目根目录运行 `python -m build`，再执行 `python -I -B benchmarks/check_dist.py`。确保 `dist/` 中只有本次的一个源码包和一个 wheel，核对程序文件、样例原件和版本，再按上面的 Bash 或 PowerShell 命令安装并验收。离线构建需预装 build 和 Hatchling，并使用 `python -m build --no-isolation`。安装用的源码包只包含程序和项目元数据。需要文档、示例、测试和 LampOS 接入文件时请使用完整的 Git 源码。

验收会比对版本、安装包摘要与网页资源，检查 `omnimind` 和 `omnimind-mcp` 两个命令入口。安装后的 `omnimind tour --check` 会核对[展览样例](tour.md#中文说明)的五份文件、三处媒体链接、PDF 第二页和视频字幕时间，确认退出后没有残留临时库，也没有创建常用资料库。随后从源码目录外启动命令行，把示例文档写进临时库，重新打开并检索，核对回答的证据编号和引文位置。最后通过标准输入输出连接安装后的 `omnimind-mcp`，列出 14 个只读工具，检索同一个集合并重新打开同一条证据。无需监听网络端口、下载模型或配置密钥。临时资料随验收结束清理。

`omnimind --version` 和 MCP 初始化时返回的版本都必须与安装包一致。查询命令行版本时不会创建资料库。

结果中的 `ok`、`multimodal_tour_verified`、`citation_verified` 和 `mcp_citation_verified` 均为 `true` 表示通过。CI 会在每个平台的结果中附上 `wheel_smoke.json`。
