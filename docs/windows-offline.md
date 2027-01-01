# Windows offline kit

[简体中文](#在离线电脑上安装) · [Regular installation](../README.md#try-it-locally) · [Shared service](deployment.md)

The kit installs the base package into a private Python environment next to the launcher. The destination needs Windows x64 and **64-bit CPython 3.12** with `venv` and `ensurepip`. The kit includes the five gallery files. Python, optional model weights, OCR and speech transcription are separate installations.

## Install on a disconnected computer

1. Compare the ZIP checksum with the sum supplied by the distributor. Extract the entire archive to an empty writable directory. Leave the wheels in place.
2. Double-click `OmniMind.cmd`. Choose **3** to install and check all five formats. Installation uses only the files in the kit. Allow extra time for the first start. After an interrupted installation, use a new extraction folder.
3. Choose **1** for the temporary [Tide exhibition](tour.md). Use **4** to create a new personal library or **2** to open an existing one. Press **Ctrl+C** in the console to stop. If a browser does not open, use the address in the console.

| Command in the extracted directory | Effect |
| --- | --- |
| `.\OmniMind.cmd --check` | Verify the local wheel files, install if needed and test the gallery without a browser. The command exits after the check. |
| `.\OmniMind.cmd --tour` | Open the read-only gallery at `http://127.0.0.1:8766/`. |
| `.\OmniMind.cmd --create` | Create a personal library and open it. The target directory must be absent. |
| `.\OmniMind.cmd --personal` | Open an existing library at `http://127.0.0.1:8765/`. |
| `.\OmniMind.cmd --create --port 8877 --no-browser` | Create the library on first use when port 8765 is busy. Open the printed URL yourself. |
| `.\OmniMind.cmd --personal --port 8877 --no-browser` | Reopen an existing library on the alternate port. Open the printed URL yourself. |

Personal files and indexes live under `%LOCALAPPDATA%\OmniMind\Offline\Library`. Only **4** or `--create` creates the directory. If a previous installation had data and the directory is missing, restore from backup before reopening the service. The launcher ignores inherited OmniMind settings and uses the local encoder and local tenant. For a different library use the [standard launcher](local.md). This service allows writes without a login on loopback. Use a trusted personal computer. Follow the [deployment guide](deployment.md) for shared access.

Before upgrading, stop the personal service. As the library owner, open a fresh PowerShell window in the **old** extracted folder. The [backup and restore](recovery.md) commands run directly, outside the launcher. They refuse inherited grant settings. The first three lines clear those settings in this window only. Repeat them before restoring in a new window. Choose a new destination outside the library.

~~~powershell
$env:OMNIMIND_ACCESS_FILE = $null
$env:OMNIMIND_TOKEN = $null
$env:OMNIMIND_MCP_TOKEN = $null
$env:OMNIMIND_HOME = Join-Path $env:LOCALAPPDATA 'OmniMind\Offline\Library'
.\runtime\Scripts\omnimind.exe backup "$HOME\OmniMind-snapshot-01"
if ($LASTEXITCODE -ne 0) { throw 'Backup failed' }
~~~

Check that `ok` is true and keep a copy on another disk. Extract the new kit separately. Run `.\OmniMind.cmd --check` and, after it succeeds, `.\OmniMind.cmd --personal`. Verify a saved citation and its original file.

## Build from a release checkout

On Windows x64 with 64-bit CPython 3.12, open PowerShell in the extracted release source or a clean checkout. Choose a fresh output name. The first command needs a connection to PyPI.

~~~powershell
py -3.12 -I scripts\offline_windows\build.py --output .\OmniMind-Windows.zip
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
Get-FileHash -Algorithm SHA256 .\OmniMind-Windows.zip
~~~

The [builder](../scripts/offline_windows/build.py) creates a temporary environment, verifies the hashes of the [build tools](../scripts/offline_windows/requirements-build.txt) and [runtime packages](../scripts/offline_windows/requirements-runtime.txt), and builds the application from this checkout. It resolves the complete installation against the downloaded wheels offline before creating the ZIP. Only the runtime and application wheels go into the kit. Extract to a fresh directory and run `OmniMind.cmd --check` on the target PC.

### Build without network access

On a connected Windows x64 machine, download both sets of pinned wheels for the same source version. Copy the resulting folder alongside the source on your offline build computer. Keep the files intact.

~~~powershell
py -3.12 -m pip download --only-binary=:all: --require-hashes --dest .\wheels -r .\scripts\offline_windows\requirements-build.txt -r .\scripts\offline_windows\requirements-runtime.txt
if ($LASTEXITCODE -ne 0) { throw 'Download failed' }
~~~

Build on the offline Windows x64 machine with the same Python version.

~~~powershell
py -3.12 -I scripts\offline_windows\build.py --wheelhouse .\wheels --output .\OmniMind-offline.zip
~~~

The reported SHA-256 identifies the ZIP produced from these inputs. Distribute the digest separately. Changes to the source, tool versions or line endings can change the archive. To assemble an already prepared directory of compatible wheels, including exactly one release wheel, use [pack.py](../scripts/offline_windows/pack.py) with `--wheels` and `--output` in an environment with `packaging` installed. The packer checks filenames, metadata and target compatibility. Always test the finished kit.

## 在离线电脑上安装

需要 Windows x64 和带有 `venv`、`ensurepip` 的 64 位 Python 3.12。离线包包括基础程序、依赖和五份展览样例。Python 本身、可选模型权重、OCR 与转写组件需另行准备。

1. 核对 ZIP 摘要，把整个包解压到可写的新目录。保留 `wheels` 和清单。双击 `OmniMind.cmd`，选择 **3** 安装并自检。安装中断后请重新解压到空目录。
2. 选择 **1** 进入[临时展览](tour.md#中文说明)，初次建库选 **4**，打开已有个人库选 **2**。如果以前存过资料而目录不见了，请先恢复。如果默认端口被占用，在解压目录用 PowerShell 改用空闲端口。首次建库运行 `.\OmniMind.cmd --create --port 8877`，以后运行 `.\OmniMind.cmd --personal --port 8877`，展览用 `.\OmniMind.cmd --tour --port 8877`。在控制台按 **Ctrl+C** 退出。
3. 个人库保存在 `%LOCALAPPDATA%\OmniMind\Offline\Library`，重新打开会沿用原来的数据。安装目录中的 `runtime` 无需迁移。

升级前停掉服务，用个人库所有者的账户在**旧版解压目录**新开 PowerShell 窗口，按[上方命令](#install-on-a-disconnected-computer)备份到库外尚不存在的目录。备份和恢复命令会检查终端继承的授权设置，发现令牌或授权文件设置就会停止。前三行只清除当前窗口的这些设置。另开窗口恢复时也请先执行这三行。详见[备份与恢复](recovery.md#中文说明)，离线时可查阅随包 `README.txt`。

确认备份结果中 `ok` 为 `true`，再将快照另存到其他磁盘。把新版解压到新目录，运行 `.\OmniMind.cmd --check`。自检成功后用 `.\OmniMind.cmd --personal` 打开原库，核对一条旧引用和对应原件。

离线启动器使用内置编码器和本机租户，会忽略现有的 OmniMind 环境变量。要继续使用已有的其他资料库，请使用[常规入口](local.md)。个人库只监听本机回环地址，同机用户可直接读写。多人使用请另行[配置共享服务](deployment.md#中文说明)。

### 从源码制作离线包

在安装了 64 位 Python 3.12 的 Windows x64 电脑上，打开项目根目录的 PowerShell。联网时运行以下命令，程序会核对依赖文件，在临时环境中构建知识库，检查所需的运行依赖是否齐全，最后输出压缩包和 SHA-256。无需提前安装项目。文件名已存在时，请换用新名称。

~~~powershell
py -3.12 -I scripts\offline_windows\build.py --output .\OmniMind-Windows.zip
~~~

要在断网环境制作，先在联网电脑上按[上方两步说明](#build-without-network-access)准备同一版本的构建工具和运行依赖，复制 `wheels` 目录与源码，构建时加上 `--wheelhouse .\wheels`。请将校验值与安装包分开保存。在目标电脑解压后，先运行 `.\OmniMind.cmd --check`。命令行自检完成后会退出，双击 `OmniMind.cmd` 可打开菜单。
