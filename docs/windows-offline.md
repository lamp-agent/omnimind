# Windows offline kit

[简体中文](#在离线电脑上安装) · [Regular installation](../README.md#try-it-locally) · [Shared service](deployment.md)

The kit installs the base package into a private Python environment next to the launcher. The destination needs Windows x64 and **64-bit CPython 3.12** with `venv` and `ensurepip`. The kit includes the five gallery files. Python, optional model weights, OCR and speech transcription are separate installations.

## Install on a disconnected computer

1. Compare the ZIP checksum with the sum supplied by the distributor. Extract the entire archive to an empty writable directory. Leave the wheels in place.
2. Double-click `OmniMind.cmd`. Choose **3** to install and check all five formats. Installation uses only the files in the kit. Allow extra time for the first start. After an interrupted installation, use a new extraction folder.
3. Choose **1** for the temporary [Tide exhibition](tour.md). Use **4** to create a new personal library or **2** to open an existing one. Press **Ctrl+C** in the console to stop. If a browser does not open, use the address in the console.

| Command in the extracted directory | Effect |
| --- | --- |
| `.\OmniMind.cmd --check` | Verify the local wheel files, install if needed and test the gallery without a browser. |
| `.\OmniMind.cmd --tour` | Open the read-only gallery at `http://127.0.0.1:8766/`. |
| `.\OmniMind.cmd --create` | Create a personal library and open it. The target directory must be absent. |
| `.\OmniMind.cmd --personal` | Open an existing library at `http://127.0.0.1:8765/`. |
| `.\OmniMind.cmd --personal --port 8877 --no-browser` | Use a different port and open the URL yourself. |

Personal files and indexes live under `%LOCALAPPDATA%\OmniMind\Offline\Library`. Only **4** creates the directory. If a previous installation had data and the directory is missing, restore from backup before reopening the service. The launcher ignores inherited OmniMind settings and uses the local encoder and local tenant. For a different library use the [standard launcher](local.md). This service allows writes without a login on loopback. Use a trusted personal computer. Follow the [deployment guide](deployment.md) for shared access.

Before upgrading, stop the personal service and use [backup and restore](recovery.md). The commands below are for a fresh PowerShell window opened in the extracted folder. Choose a new destination outside the library.

~~~powershell
$env:OMNIMIND_HOME = Join-Path $env:LOCALAPPDATA 'OmniMind\Offline\Library'
.\runtime\Scripts\omnimind.exe backup "$HOME\OmniMind-snapshot-01"
~~~

## Build a kit on a connected Windows x64 machine

Use a fresh CPython 3.12 environment and the [development dependencies](../pyproject.toml) from the target checkout. Start with new output directories. The download step resolves dependencies from the package index. Freeze the downloaded files for subsequent builds. The packer reads the wheel filenames and metadata, checks the target platform, rejects duplicate packages and records SHA-256 for each file. Run the installation check on a clean computer to confirm that every dependency is present.

~~~powershell
python -m pip install -e ".[dev]"
python -m build --wheel --outdir work\offline-dist
$wheels = @(Get-ChildItem .\work\offline-dist\lamp_omnimind-*.whl)
if ($wheels.Count -ne 1) { throw 'Expected one release wheel' }
python -m pip download --only-binary=:all: --dest work\offline-wheels $wheels[0].FullName
if ($LASTEXITCODE) { throw 'Dependency download failed' }
python scripts\offline_windows\pack.py --wheels work\offline-wheels --output work\OmniMind-Windows.zip
if ($LASTEXITCODE) { throw 'Packaging failed' }
Get-FileHash -Algorithm SHA256 .\work\OmniMind-Windows.zip
~~~

## 在离线电脑上安装

需要 Windows x64 和带有 `venv`、`ensurepip` 的 64 位 Python 3.12。离线包包括基础程序、依赖和五份展览样例。Python 本身、可选模型权重、OCR 与转写组件需另行准备。

1. 核对 ZIP 摘要，把整个包解压到可写的新目录。保留 `wheels` 和清单。双击 `OmniMind.cmd`，选择 **3** 安装并自检。安装中断后请重新解压到空目录。
2. 选择 **1** 进入[临时展览](tour.md#中文说明)，初次建库选 **4**，打开已有个人库选 **2**。如果以前存过资料而目录不见了，请先恢复。端口被占用时，在解压目录运行 `.\OmniMind.cmd --personal --port 8877`。在控制台按 **Ctrl+C** 退出。
3. 个人库保存在 `%LOCALAPPDATA%\OmniMind\Offline\Library`，重新打开会沿用原来的数据。升级前停掉服务并按上方示例[单独备份](recovery.md#中文说明)。安装目录中的 `runtime` 无需迁移。离线时可直接按随包 `README.txt` 核对备份和恢复步骤。

离线启动器使用内置编码器和本机租户，会忽略现有的 OmniMind 环境变量。要继续使用已有的其他资料库，请使用[常规入口](local.md)。个人库只监听本机回环地址，同机用户可直接读写。多人使用请另行[配置共享服务](deployment.md#中文说明)。需要自己制作离线包时，可在联网的 Windows x64 电脑上按上方命令下载全部依赖，再运行打包器。
