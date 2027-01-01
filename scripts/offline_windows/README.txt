OmniMind  |  Windows 离线版

准备一台装有 64 位 Python 3.12 的 Windows x64 电脑。把整个压缩包解压到可写的新目录，例如 D:\OmniMind。保留 wheels 子目录和 manifest.json。请先将压缩包摘要与发布者提供的 SHA256.txt 核对。包内清单只用于发现文件缺失或损坏。

双击 OmniMind.cmd。第一次启动时，程序会在当前文件夹的 runtime 目录里安装随包提供的依赖。无需管理员权限。安装中断后，请重新解压到空目录再试。

1  体验展览
   打开 http://127.0.0.1:8766/ 。选择一个示例问题，查看 PDF 第 2 页的最后入场时间 16:30，或播放从 4.25 秒开始的字幕片段。展览只读，退出后清理临时库。

2  打开个人库
   打开 http://127.0.0.1:8765/ 。独立对话窗口在 http://127.0.0.1:8765/?chat 。
   在工作台上传资料，提问后点开引用。按 Alt+O 可粘贴原来的证据 ID 或整条引用。
   原件和索引保存在 %LOCALAPPDATA%\OmniMind\Offline\Library，关闭程序后保留。后续启动会检查这个目录内的资料库。已有目录异常时请先检查备份和目录权限。
   如果你已在其他位置使用 OmniMind，这个启动器会使用自己固定的资料目录。沿用原有资料库请使用项目的常规命令行和原编码器。

3  安装并自检
   检查安装和五类示例资料，无需浏览器，不会打开个人库。

4  首次建库
   仅在本机还没有个人库时选择。第一次建库会保留原件和索引。已有个人库请选 2。如果目录被移动或需要恢复，请先找回资料，不要选择 4。

退出时在控制台按 Ctrl+C。浏览器没有自动打开时，请使用启动窗口显示的地址。默认端口被占用时，在解压目录的 PowerShell 中换个空闲端口，按需运行一条命令。

   体验展览   .\OmniMind.cmd --tour --port 8877
   首次建库   .\OmniMind.cmd --create --port 8877
   打开已有库 .\OmniMind.cmd --personal --port 8877

升级、备份与恢复
   先按 Ctrl+C 关闭服务，在旧版解压目录打开新的 PowerShell 窗口。请用资料库所有者的账户操作。备份和恢复命令都会检查残留的授权设置。以下前三行只清除当前窗口的设置。以下命令把整个个人库备份到用户目录下的新文件夹。如果目标已存在，请换一个新名称。

   $env:OMNIMIND_ACCESS_FILE = $null
   $env:OMNIMIND_TOKEN = $null
   $env:OMNIMIND_MCP_TOKEN = $null
   $env:OMNIMIND_HOME = Join-Path $env:LOCALAPPDATA 'OmniMind\Offline\Library'
   $backup = Join-Path $HOME 'OmniMind-snapshot-01'
   .\runtime\Scripts\omnimind.exe backup $backup
   if ($LASTEXITCODE -ne 0) { throw 'Backup failed' }

   确认输出中的 ok 为 true，另存一份快照到其它磁盘。在另一个新目录解压新版，运行 .\OmniMind.cmd --check。自检通过并退出后运行 .\OmniMind.cmd --personal 打开个人库，确认以前的资料、引用和原件。保留旧程序和快照。

   需要恢复时，先关闭所有相关服务。在已安装的解压目录重新打开 PowerShell，使用可信快照。请确保父目录存在，恢复目标目录尚未创建。以下示例把演练副本放在用户目录，不覆盖当前库。

   $env:OMNIMIND_ACCESS_FILE = $null
   $env:OMNIMIND_TOKEN = $null
   $env:OMNIMIND_MCP_TOKEN = $null
   $backup = Join-Path $HOME 'OmniMind-snapshot-01'
   $copy = Join-Path $HOME 'OmniMind-recovered-01'
   .\runtime\Scripts\omnimind.exe restore $backup $copy
   if ($LASTEXITCODE -ne 0) { throw 'Restore failed' }

   确认恢复成功后核对副本。

   $env:OMNIMIND_HOME = $copy
   $env:OMNIMIND_ENCODER = 'local'
   $env:OMNIMIND_TENANT = 'local'
   .\runtime\Scripts\omnimind.exe verify --require-nonempty
   .\runtime\Scripts\omnimind.exe status --require-existing

   上例适用于已有资料的个人库。核对 verify 输出中的 ok 为 true，revisions 与原快照一致，包含历史版本。用 status 的 totals.documents 核对当前资料数。原库没有任何版本时，省略 --require-nonempty。需要查看原文时可在这个终端运行 .\runtime\Scripts\omnimind.exe serve --require-existing 。菜单仍指向固定的个人库。如需正式恢复，先核对快照之后的修订、撤下和删除，保留原库。只有在原个人库目录不存在时，才可把上方 restore 的目标参数改成原个人库路径。切勿把演练副本直接覆盖到原库。

命令行
   .\OmniMind.cmd --check
   .\OmniMind.cmd --tour
   .\OmniMind.cmd --create
   .\OmniMind.cmd --personal
   给后三条命令加上 --no-browser 即可手动打开浏览器。

本包只在本机回环地址运行，未启用账号验证。请在可信的个人电脑上使用。共享给其他人前请按项目文档配置独立只读授权。个人库中的原件和索引以明文存储，请单独备份。安装目录内的 runtime 不应复制到其他机器。

基础版使用内置编码器。语音转写、OCR、通用神经检索和生成模型需要另行配置。Python 解释器和模型权重不在包内。
文档  https://github.com/lamp-agent/omnimind/blob/main/docs/deployment.md

English

Extract the whole archive into a new writable folder on Windows x64 with 64-bit CPython 3.12 installed. Verify the archive against the published SHA256.txt first. Double-click OmniMind.cmd and choose 1 for a temporary exhibition, 2 to open your existing personal library, 3 for an offline installation check, or 4 to create a new library. If a previous library is missing, restore it before using the launcher again. First use installs local wheels into runtime. If installation stops halfway, extract the archive into a fresh folder.

Use Ctrl+C to stop. The exhibition runs at http://127.0.0.1:8766/ and the personal library at http://127.0.0.1:8765/ . Launch with --no-browser for manual navigation or add --port 8877 to use a different port. For a new library use .\OmniMind.cmd --create --port 8877. To reopen it use .\OmniMind.cmd --personal --port 8877. The personal library is stored in %LOCALAPPDATA%\OmniMind\Offline\Library independently of the installation folder. Back it up separately.

To upgrade, stop the service, open a new owner PowerShell in the old folder and run the backup commands above. The first three lines in the backup and restore examples clear inherited client and grant settings in the current window only. Use a new destination. Keep the snapshot on another disk. Extract the new release into a fresh folder, run .\OmniMind.cmd --check and wait for it to exit successfully. Run .\OmniMind.cmd --personal to reopen your library. Reopen existing references and originals. Keep the previous program and backup.

For recovery, use the restore, verify and status commands above in a clean owner shell. Check that ok is true and revisions matches the snapshot, including history. Check totals.documents for current files. Omit --require-nonempty for a library with no revisions. Restore under an existing parent directory. The destination must not exist. Menu option 2 always points to the personal library path. Reconcile changes since the snapshot, including removed records. Preserve the old library. Only restore to the original location if that directory is absent.

This local edition uses loopback without sign-in. Use a trusted personal computer. Files and indexes are stored in plaintext. For team access follow the deployment guide and set up individual grants. The built-in encoder works offline. Python, OCR, speech recognition and neural models are separate installations.
