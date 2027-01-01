# Back up and restore a library

[中文说明](#中文说明) · [Single-node deployment](deployment.md) · [Folder sync](folder-sync.md)

Use the local owner CLI to copy **all tenants**, including earlier revisions and their originals. A backup can run while the service answers questions. New publications, withdrawals and deletions wait while the catalog and the referenced files are copied. They resume before the private copy is compacted and verified. On a large library, plan a quiet window for this work. Operations waiting for the writer lock can time out after 120 seconds.

## Take a snapshot

Use a private administrative shell on the host with direct access to the data volume. Keep the service's grant settings in the service process. The owner commands refuse a shell with `OMNIMIND_ACCESS_FILE`, `OMNIMIND_TOKEN` or `OMNIMIND_MCP_TOKEN` set. They are unavailable through the web API, LampOS and MCP. Limit filesystem access to the data volume and backup storage to the people who administer **every** tenant.

Choose a new directory under an existing, private parent, outside the library and any synchronized folders. Leave space for the catalog, its temporary compaction copy and one copy of each retained original. In this example the live library, snapshot and recovery workspace are siblings.

~~~sh
OMNIMIND_HOME=/srv/omnimind/live omnimind backup /srv/omnimind/snapshot-01
~~~

The snapshot contains `manifest.json`, `snapshot.sqlite3` and `objects/`. Committed transactions in SQLite's write-ahead log are included. The compacted catalog retains document and evidence IDs, earlier versions, media bindings, vectors, previews and folder ownership. Only referenced originals are copied, once per digest and extension. Files such as grant lists, model weights, external configuration and disposable search indexes are excluded. Keep the matching encoder configuration and credentials separately in secure storage.

A snapshot contains the actual source material, including sensitive information in uploaded files, titles and source labels. Protect it like the live volume. Use trusted private storage and an independent copy on another device. A SHA-256 digest detects accidental changes. It does not authenticate an untrusted backup.

Reimporting an identical file checks the size and SHA-256 of the archived original before returning a saved revision or reusing those bytes for a new one. If the catalog references a missing or damaged original, the importer reports an error and leaves the affected records unchanged. Run `omnimind verify` and restore a known good snapshot under an existing parent directory. Choose a destination that does not yet exist. Originals must be regular files without symbolic or hard links. Both quick and full checks enforce this.

## Rehearse recovery

If the backup failed, stop here. Choose a fresh snapshot name and retry. An existing snapshot can belong to an earlier run.

Restore to a **new** directory. Both commands refuse an existing destination, even an empty directory. Publishing uses an exclusive directory rename on [Windows](https://docs.python.org/3/library/os.html#os.rename), [Linux](https://man7.org/linux/man-pages/man2/rename.2.html) or [macOS](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/sys/stdio.h). Use a local filesystem and runtime that support the operation. Use local files with no symbolic links, junctions or hard links. The commands first build a private staging copy. Verification includes the catalog digest on restore, original file digests, SQLite integrity and foreign keys, and [full evidence checks](deployment.md#verify-a-restored-library) for each tenant. A complete directory appears under the requested name only after the checks pass.

Use a collection with a known current item. Replace `helpdesk`, `manuals` and `E17` with your own tenant, collection and code. For a library without product codes, check a known citation with `omnimind evidence ID` and compare the returned version and text.

~~~sh
(
    set -e
    omnimind restore /srv/omnimind/snapshot-01 /srv/omnimind/recovered-01
    export OMNIMIND_HOME=/srv/omnimind/recovered-01
    export OMNIMIND_TENANT=helpdesk
    omnimind verify -c manuals --require-nonempty
    omnimind lookup E17 -c manuals --require-hit
)
~~~

Check the installed version with `omnimind --version` before opening the library. If the target is missing, CLI searches, lookups and the embedded MCP server stop without creating a library. Commands that can initialize a new catalog, including `status` and `serve`, accept `--require-existing` to check for a catalog before starting. Compare the two JSON summaries. `catalog_sha256` and `catalog_bytes` describe the saved catalog. The restored library gets a new internal catalog identity so it builds independent search caches. `revisions` includes historical documents and `objects` counts distinct retained originals. The reported totals should agree across backup and restore.

A valid empty collection passes a regular integrity check. `verify --require-nonempty` also requires a visible revision, including retained history. `lookup --require-hit` requires a current match. To test a specific reference, use `lookup E17 -c manuals --expect-evidence ID` with an evidence ID saved before backup. It must appear within the returned hits (five by default, up to ten with `-n 10`). A failed expectation returns exit status 2. Check `truncated` and the tags before concluding that an item is missing. For an older version use `omnimind evidence ID` directly. A retired version has `is_current: false`. These checks, `versions` and `attachments` can run without the original model weights. Pass the `document_id` from `evidence` to `versions`. `attachments` lists links for current text and PDF passages. An older passage can still open and return an empty attachment list.

### Switch to a restored library

1. Keep the rehearsal separate from live traffic. A successful integrity check says nothing about changes made after the snapshot. A discontinued policy or deleted file can still appear in that copy.
2. When the source is available, pause all writers, watchers and source edits. Let pending writes finish. Take a final backup, restore it into a **new directory** and repeat the checks. Leave the original library intact.
3. If you cannot take a final backup, reconcile later publications, corrections, withdrawals, deletions and folder mappings from other records. Resolve any uncertainty about removals before granting access to affected collections.
4. With the service still private, select the original encoder, reopen representative citations and media, and check each client grant. A restore preserves folder ownership and the original directory identity. Preview synchronization before resuming it. Point all clients at the same verified library, then resume writes and one watcher per source.

### After replacing the source drive

Stop the watcher and keep the verified restored library and its snapshot. If the **original directory** is mounted at its original path, preview against the restored library. The previous shell block restored your environment on exit. Set the path and tenant explicitly and add the same tags and encoder settings as before.

~~~sh
(
    set -e
    export OMNIMIND_HOME=/srv/omnimind/recovered-01
    export OMNIMIND_TENANT=helpdesk
    omnimind sync-folder /srv/manuals -c manuals --resume --dry-run
)
~~~

- `--resume` requires previous folder publications in this tenant and collection. If the catalog is missing or you see `sync_history_not_found`, check the library, tenant, collection and source path. A changed directory identity can cause `folder_unavailable_or_replaced` even during a preview. Check the mount and permissions. Resume without retirement only after checking the report.
- A copy at the same path on a new drive cannot take over the original sync history. Importing another path in the same library can make both copies searchable. Keep the restored library available for reads while verifying the replacement. Avoid editing the catalog or using `--allow-empty` to force a switch.
- To start a new history, use a **separate new library**. This example assumes one folder provides the entire collection and the library serves only that collection. Use the actual tenant, tags, encoder and extraction settings. Check the preview before running the import. Stop on any failure.

~~~sh
export OMNIMIND_HOME=/srv/omnimind/rebuilt-01
export OMNIMIND_TENANT=helpdesk
omnimind sync-folder /srv/manuals -c manuals --dry-run
~~~

Continue in the same terminal only after a successful preview with the expected files.

~~~sh
omnimind sync-folder /srv/manuals -c manuals &&
    omnimind verify --collection manuals --require-nonempty &&
    omnimind lookup E17 -c manuals --require-hit
~~~

Compare counts, samples, originals and grants. A rebuild issues new document and evidence IDs. Keep the restored copy available separately for historical citations. For a shared library, account for every tenant, other sources and manual uploads before switching. Until then, keep serving the restored copy. Switch clients to only one library at a time, then start one watcher. Leave `--retire-missing` off until you have checked a new preview.

## 中文说明

在能访问数据卷的本机运维终端执行。备份包含**所有租户**的原件、历史版本、向量、预览、媒体关联和同步归属。请仅让有权管理所有租户的人访问备份。服务端继续使用原授权配置，另开独立的本机终端执行以下操作。设置了 `OMNIMIND_ACCESS_FILE`、`OMNIMIND_TOKEN` 或 `OMNIMIND_MCP_TOKEN` 的终端不能运行这两个命令。

以下示例假设 `D:\OmniMind` 已存在，`live` 为现有资料库。请替换为实际路径，把 `helpdesk`、`manuals` 和 `E17` 换成库中已有的租户、集合和当前有效的编号。没有编号时，将查询步骤换成 `omnimind evidence 证据ID` 并核对返回的版本和原文。备份与恢复的目标目录都必须尚未创建，放在同步范围和原库以外。目录和文件请使用本机普通路径，避开链接和目录联接。发布前后都不会替换已有目录。请使用支持原子无覆盖重命名的本地文件系统及运行环境。

~~~powershell
& {
    $ErrorActionPreference = 'Stop'
    $previousHome = $env:OMNIMIND_HOME
    $previousTenant = $env:OMNIMIND_TENANT
    try {
        $env:OMNIMIND_HOME = 'D:\OmniMind\live'
        omnimind backup D:\OmniMind\snapshot-01
        if ($LASTEXITCODE -ne 0) { throw '备份失败，已停止恢复' }
        omnimind restore D:\OmniMind\snapshot-01 D:\OmniMind\recovered-01
        if ($LASTEXITCODE -ne 0) { throw '恢复失败，已停止校验' }
        $env:OMNIMIND_HOME = 'D:\OmniMind\recovered-01'
        $env:OMNIMIND_TENANT = 'helpdesk'
        omnimind verify -c manuals --require-nonempty
        if ($LASTEXITCODE -ne 0) { throw '校验失败，已停止查询' }
        omnimind lookup E17 -c manuals --require-hit
        if ($LASTEXITCODE -ne 0) { throw '查询失败' }
    } finally {
        $env:OMNIMIND_HOME = $previousHome
        $env:OMNIMIND_TENANT = $previousTenant
    }
}
~~~

- 用 `omnimind --version` 可直接查看安装版本。若目标库不存在，命令行检索、编号查询和内嵌 MCP 服务会停止，不会创建空库。`status` 和 `serve` 默认可新建库，升级时使用 `--require-existing`，启动前会检查目录中的数据库。
- 备份期间仍可检索。复制数据库和所需原件时，发布、撤回与删除操作会等待写锁，等待超过 120 秒可能超时。建议在业务低峰操作。压缩和完整校验在备份副本中进行，不占用原库的写锁。
- 备份读取 SQLite 已提交的变更，保留可回查的历史资料。相同摘要和扩展名的原件只复制一份。授权文件、外部配置、权重、临时目录与检索缓存需分别管理。备份本身含原始资料和用户填写的来源信息，应放在受保护的存储中，另存一份到独立设备。摘要用于发现损坏，只恢复来源可信的备份。
- 重复入库或为其他来源复用原件时，先检查归档文件大小和 SHA-256。若已有记录引用的原件缺失或损坏，入库会报错并保留原记录。先运行 `omnimind verify`，再将可用快照恢复到尚未创建的新路径。请确保父目录已存在。归档原件应为独立的普通文件，快速和完整校验都会检查符号链接与硬链接。
- 两次输出的摘要、租户数、版本数、片段数和原件数应一致。恢复后会生成新的内部资料库标识，原证据编号保持不变。
- 空集合也能通过普通的完整性校验。`verify --require-nonempty` 要求能看到至少一个资料版本，包含保留的历史版本。`lookup --require-hit` 要求当前版本中能查到编号。两项检查未达到要求时，命令以状态码 2 退出。
- 备份前记下 `evidence_id`，恢复后可用 `omnimind lookup E17 -c manuals --expect-evidence 证据ID` 要求返回相同的引用。默认查前 5 条，最多用 `-n 10` 查前 10 条。未通过时先看 `truncated` 和筛选条件。查历史引用请用 `omnimind evidence 证据ID`，`is_current` 为 `false` 表示已不是当前版本。以上检查和 `versions`、`attachments` 都不需要加载原模型。 `versions` 使用 `evidence` 返回的 `document_id`。`attachments` 只列出当前文本或 PDF 片段的关联附件，历史片段返回空列表时仍可打开原文。
### 正式切换

1. 演练副本只供核验。校验通过只能说明快照内的数据符合检查条件，之后撤下的制度或已删除的资料仍可能出现在副本里。
2. 若原库可用，暂停所有写入、轮询和源文件编辑，等在途写入结束。重新备份，把最终快照恢复到**新目录**并重复核验。保留原库。
3. 若无法重新备份，依据其它记录核对快照之后的新增、修订、撤下、删除和目录绑定。无法确认是否已撤下或删除时，暂缓开放受影响的集合。
4. 在开放访问前，按原配置选用编码器，逐一确认授权、检索、历史引文和原件。恢复会保留同步归属和原目录身份。先预览同步计划，确认所有客户端都指向同一个已核验的库，再恢复写入，每个来源只开启一份轮询。

### 源盘更换后如何恢复同步

停止轮询，保留已验证的恢复库和快照。若能把**原资料夹**重新挂载到原路径，可用下面的命令预演。上一段脚本结束后已经还原环境变量，这里重新指定恢复库和租户。按原配置选用编码器，补齐标签。

~~~powershell
& {
    $ErrorActionPreference = 'Stop'
    $previousHome = $env:OMNIMIND_HOME
    $previousTenant = $env:OMNIMIND_TENANT
    try {
        $env:OMNIMIND_HOME = 'D:\OmniMind\recovered-01'
        $env:OMNIMIND_TENANT = 'helpdesk'
        omnimind sync-folder D:\Manuals -c manuals --resume --dry-run
        if ($LASTEXITCODE -ne 0) { throw '未能接续同步，请核对目录和租户' }
    } finally {
        $env:OMNIMIND_HOME = $previousHome
        $env:OMNIMIND_TENANT = $previousTenant
    }
}
~~~

- `--resume` 要求该目录在指定租户和集合下有同步记录。若找不到库或出现 `sync_history_not_found`，请核对库路径、租户、集合和来源目录。若出现 `folder_unavailable_or_replaced`，先排查挂载和读取权限。预演正确后再恢复同步，暂不开启撤下。
- 换盘后，即使路径相同，新资料夹也无法接续旧来源。改路径后直接导入恢复库，又可能让读者同时查到两份资料。请勿修改数据库或使用 `--allow-empty` 强行切换。先用恢复库提供查询，对照原清单核实新盘资料是否完整。
- 如需建立新的同步历史，选用**独立的新库目录**。下面假设库里只有一个集合，资料全部来自同一文件夹。沿用原租户、编码器和提取配置，每次都传全原有标签。先核对预演清单，再继续导入。任一步失败都应暂停切换。

~~~powershell
$env:OMNIMIND_HOME = 'D:\OmniMind\rebuilt-01'
$env:OMNIMIND_TENANT = 'helpdesk'
omnimind sync-folder D:\Manuals -c manuals --dry-run
~~~

预演成功且清单符合预期后，在同一个窗口执行。

~~~powershell
& {
    $ErrorActionPreference = 'Stop'
    omnimind sync-folder D:\Manuals -c manuals
    if ($LASTEXITCODE -ne 0) { throw '同步失败' }
    omnimind verify --collection manuals --require-nonempty
    if ($LASTEXITCODE -ne 0) { throw '校验失败' }
    omnimind lookup E17 -c manuals --require-hit
    if ($LASTEXITCODE -ne 0) { throw '查询失败' }
}
~~~

核对数量、抽样检索、原件和授权。重建会产生新的文档和证据编号，历史引用仍需单独回查恢复库。共享库有其他租户、来源或手工上传的资料时，先保留恢复库在线，确认所有资料均已妥善迁移后再切换。客户端每次只指向一个库，切换后只启动一个轮询进程。重新预演并核对待撤下清单后，再考虑启用 `--retire-missing`。

## Upgrade an installation

1. Record each service's absolute library path, tenant, grants, encoder and model settings. Keep the old checkout and Python environment intact for rollback.
2. In a **separate checkout** of the target release, create and activate a **new environment** using the [installation instructions](../README.md#try-it-locally). Stop at installation, before running the demo or starting a service. Install your existing model extras there too. For a wheel, use its file path in place of `.`. Check that the executable and the imported module belong to this environment.

~~~sh
python -m pip check
python -c "import omnimind as m; print(m.__version__, m.__file__)"
omnimind --version
~~~

3. Pause ingestion, watchers and writes. Stop the old servers and local MCP processes. Take a [pre-upgrade snapshot](#take-a-snapshot) of the original directory **before** opening it with the new server. Use the new owner CLI for older releases without `backup`.
4. Set the original library path, tenant and encoder. Run `omnimind verify` and check known citations and collections. Point the service, CLI and MCP clients to the new installation and the same library. For a shared service follow [service startup](#service-startup) below. For the Windows desktop shortcut use the [explicit launcher](#windows). Resume one watcher per source after checking the preview. Keep the original environment and snapshot until rollback is no longer needed.

### 升级现有安装

1. 记下各服务的资料库绝对路径、租户、授权和模型配置。保留旧源码和旧 Python 环境，方便回滚。
2. 在目标版本的**独立源码目录**中按[安装说明](../README.zh-CN.md#在本机运行)新建虚拟环境。装好程序和原有的可选依赖就停下，暂不启动服务。安装 wheel 时把 `.` 换成文件路径。在新环境中运行上面三条命令，核对依赖、程序路径和版本。
3. 暂停导入、文件夹轮询和写入，停掉旧服务和本地 MCP 进程。新版服务打开原库前，按[备份步骤](#中文说明)取得升级前快照。旧版没有 `backup` 命令时，可用新环境中的管理命令备份。
4. 指定原库绝对路径、租户和编码器，运行 `omnimind verify`。确认旧引用可以打开、资料集合正确，再让命令行、服务和 MCP 客户端连接新版并沿用原库。共享部署请按下方[服务启动说明](#service-startup)操作。先对已有同步记录执行 `--resume --dry-run`，核对通过后，每个来源只恢复一份轮询。保留旧环境和升级前快照，便于回滚。

### Service startup

For LampOS, custom rerankers or model services, run the following command in the service environment on Windows or Linux. Set the absolute `OMNIMIND_HOME`, original model and tenant settings, and the service's access and integration settings first. Keep any existing host and port options. The desktop launcher clears inherited service settings, including LampOS and reranking. Check a known citation through each actual client after startup.

LampOS、自定义重排和外接模型服务请在原服务环境中启动，Windows 和 Linux 都适用。先在新版环境中恢复原库的绝对路径 `OMNIMIND_HOME`、租户、模型、授权和集成配置，按需沿用原地址和端口。桌面启动器会清除包括 LampOS 和重排在内的部分服务配置。启动后请从每个客户端分别核对一条已知引用。

~~~sh
omnimind serve --require-existing
~~~

The startup check rejects a missing, empty or unrecognized catalog. Verify the contents before cutover. 启动前会检查数据库是否存在、是否为零字节、结构能否辨认。切换前仍需核对具体资料和授权。

### Windows

Find the old directory containing `catalog.sqlite3`. In 0.12.0 the CLI default was `.omnimind` under the original working directory. The lightweight desktop shortcut used `.omnimind-local` under the old checkout. Neural profiles used separate directories. The shortcut ignores `OMNIMIND_HOME` and can open an empty library from a new checkout.

Run these commands in the new checkout with its `.venv` active after taking the snapshot. This example uses a personal library with the local encoder. Replace the path, tenant and collection with the ones you used. The default personal tenant was `local`. An `ingest` command without `-c` used `inbox`. For other profiles, pass the original [model settings](local.md) to both launcher commands.

先找到原来存放 `catalog.sqlite3` 的目录。0.12.0 命令行默认用当时工作目录下的 `.omnimind`，桌面轻量模式默认用旧源码目录下的 `.omnimind-local`，神经模型各有独立目录。快捷方式会忽略 `OMNIMIND_HOME`，双击新版快捷方式可能打开空库。

取得升级前快照后，在新源码目录启用新版 `.venv`。以下以个人轻量库为例，请换成原库的绝对路径、租户和一个有资料的集合。个人租户默认为 `local`。`ingest` 未指定 `-c` 时使用 `inbox`，若当初用了 `-c 展览` 就把 `$collection` 改为 `'展览'`。其他模式请在两次启动命令中都补齐原有的[模型参数](local.md)。

~~~powershell
$env:OMNIMIND_HOME = 'D:\OmniMind\live'
$env:OMNIMIND_TENANT = 'local'
$collection = 'inbox'
omnimind verify -c $collection --require-nonempty
if ($LASTEXITCODE -ne 0) { throw 'Check the library path, tenant, collection and verification report.' }
.\scripts\start-local.ps1 -DataDirectory $env:OMNIMIND_HOME -RequireExisting -CheckOnly
~~~

`-RequireExisting` checks the catalog. A wrong tenant or collection can still pass preflight. Check the revision count and run `omnimind evidence ID` with a known evidence ID before continuing in the same terminal.

`-RequireExisting` 只检查数据库，租户或集合选错也可能通过预检。先核对版本数，再用 `omnimind evidence 证据ID` 回查一条已知引用。确认无误后在同一窗口启动。

~~~powershell
.\scripts\start-local.ps1 -DataDirectory $env:OMNIMIND_HOME -RequireExisting -OpenBrowser
~~~

## Rehearse an upgrade and rollback

Use two trusted source checkouts and a Python environment with the base dependencies for both. Run this from the newer checkout. The example uses 0.12.0 as the earlier release. To check 0.12.1, point `--previous-src` at that checkout's `src` directory.

~~~sh
python -B -m benchmarks.upgrade --previous-src ../omnimind-v0.12.0/src --current-src src
~~~

The command runs each release in a separate Python process and checks the imported package against its source path and release version. It builds a disposable library with the offline local encoder. It takes no library path and uses no service grants. All original files, snapshots, restored libraries and test writes stay in a temporary directory.

| JSON field | What to check |
| --- | --- |
| `before` | The earlier release ingested five revisions across two tenants, including a previous revision and a text-to-image binding. |
| `upgraded` | The newer release backed up the original catalog before opening it, verified the existing data and added one file through folder sync. |
| `restored` | A separate restore of the upgraded snapshot contains all six revisions. A dry run recognizes the synchronized file as unchanged. |
| `rolled_back` | The earlier release opened a fresh restore of the pre-upgrade snapshot. Its five revisions and one binding match the baseline. |
| `rollback_write` | After comparing the restored data, the older release published and retrieved a new document. |

The checks compare evidence and document IDs, historical text, original files, previews, bindings, full-text rows, vectors and scoped query results. A denied collection or another tenant must stay inaccessible. A failed check exits with a nonzero status.

For a live rollback, pause writes and synchronization. Retain a separate snapshot of the upgraded library for reconciling later changes. Use the newer release's `restore` command to restore the **pre-upgrade** snapshot into a new directory. Verify that copy before restarting the earlier service against it. The 0.12 releases do not track folder ownership. Keep them away from the upgraded directory. Before restoring access, [reconcile changes after that snapshot](#switch-to-a-restored-library), including withdrawals and deletions. Re-imported revisions may have new evidence IDs. Check saved citations again.

**Returning to 0.12.0.** Verify the restored directory with the new CLI first. Switch to the old environment, set `OMNIMIND_HOME` to that exact directory and restore the original tenant and model settings. Start the old `omnimind serve` or run `.\scripts\start-local.ps1 -DataDirectory $env:OMNIMIND_HOME -OpenBrowser` from the old checkout. Version 0.12.0 lacks `--require-existing` and `-RequireExisting`. A mistyped path can create an empty library. Avoid the shortcut during rollback.

### 升级和回滚演练

在新版源码根目录执行上面的命令，使用可信的两份源码和同时满足两个版本基础依赖的 Python 环境。将 `--previous-src` 指向旧版的 `src` 目录，例如 0.12.0 或 0.12.1。脚本会核对版本和导入路径，用独立进程和本地编码器在临时目录生成测试资料。无需提供现有库的路径或凭据。

旧版写入两个租户的 5 个版本，新版先备份旧库，再打开它并同步 1 个新文件。独立恢复后应有 6 个版本，原有证据编号、历史原件、图文绑定、全文索引和向量均需保持一致。演练还会确认检索不能跨集合或租户越权。最后，旧版打开从升级前快照单独恢复出的库，核对原来的 5 个版本，再试写并检索一份新文档。检查失败时命令以非零状态退出。

实际回滚前，先暂停写入和文件夹同步，另存升级后的快照，供后续核对变更。使用新版的 `restore` 命令将**升级前快照**恢复到新目录，验证后再让旧版服务指向该目录。0.12 系列无法识别文件夹同步归属，勿直接让旧版写入升级后的库。恢复访问前请按[正式切换](#正式切换)核对快照之后的变更，尤其是撤下和删除。重新导入的版本可能获得新的证据 ID，需复查已有引用。

**回到 0.12.0 时**，先用新版命令行核验恢复目录。切换到旧环境，把 `OMNIMIND_HOME` 指向刚核验过的恢复目录，沿用原租户和模型配置。启动旧版 `omnimind serve`，或从旧源码目录运行 `.\scripts\start-local.ps1 -DataDirectory $env:OMNIMIND_HOME -OpenBrowser`。0.12.0 不支持 `--require-existing` 和 `-RequireExisting`，路径写错可能新建空库。回滚时请勿双击默认快捷方式。

## Libraries already using folder sync · 含同步历史的库

For a previous checkout at 0.17.0 or later, the same upgrade command also exercises an existing synchronized library. The `folder_sync` section has separate `restored` and `rolled_back` results. Both must pass. Keep the old source tree available until the rehearsal completes.

1. The earlier process creates six synchronized revisions, including a superseded file, a withdrawn file and identical documents in other scopes. The new release checks their ownership, searchable rows, vectors and original files before doing any updates.
2. A revision, a rename and a returning file are scanned alongside a broken image. The new name can already be found. A failed scan must leave the old name visible too. The drill backs up this partial state and restores it to a separate directory.
3. After removing the broken file, a successful scan withdraws only the missing name. Old references reopen as history. Another scan must leave the publication counter and every revision unchanged.
4. The earlier process opens a separate copy restored from the pre-upgrade backup. It repeats the edits and failure in the same temporary source directory and verifies the same retry behavior.

从 0.17.0 或更新版本升级时，演练还会创建一个已有同步历史的临时库。程序会在改名和更新资料的同时放入损坏的图片。扫描出错时旧文件名仍然可查。恢复这份中途备份、移除损坏文件后再同步，旧名才会撤下，历史引用仍能打开。旧版进程从升级前备份回滚后也会执行这组操作。报告中 `folder_sync.restored` 和 `folder_sync.rolled_back` 应当相同。

演练始终在同一临时源目录中改动文件。正式回滚前，请分别检查原目录和知识库快照。知识库备份不会让原目录也退回旧版本。
