# Back up and restore a library

[中文说明](#中文说明) · [Single-node deployment](deployment.md) · [Folder sync](folder-sync.md)

Use the local owner CLI to copy **all tenants**, including earlier revisions and their originals. A backup can run while the service answers questions. New publications, withdrawals and deletions wait while the catalog and the referenced files are copied. They resume before the private copy is compacted and verified. On a large library, plan a quiet window for this work. Operations waiting for the writer lock can time out after 120 seconds.

## Take a snapshot

Use a private administrative shell on the host with direct access to the data volume. Keep the service's grant settings in the service process. The owner commands refuse a shell with `OMNIMIND_ACCESS_FILE`, `OMNIMIND_TOKEN` or `OMNIMIND_MCP_TOKEN` set. They are unavailable through the web API, LampOS and MCP. Limit filesystem access to the data volume and backup storage to the people who administer **every** tenant.

Choose a new directory under an existing, private parent, outside the library and any synchronized folders. Leave space for the catalog, its temporary compaction copy and one copy of each retained original. In this example the live library, snapshot and recovery workspace are siblings.

~~~sh
export OMNIMIND_HOME=/srv/omnimind/live
omnimind backup /srv/omnimind/snapshot-01
~~~

The snapshot contains `manifest.json`, `snapshot.sqlite3` and `objects/`. Committed transactions in SQLite's write-ahead log are included. The compacted catalog retains document and evidence IDs, earlier versions, media bindings, vectors, previews and folder ownership. Only referenced originals are copied, once per digest and extension. Files such as grant lists, model weights, external configuration and disposable search indexes are excluded. Keep the matching encoder configuration and credentials separately in secure storage.

A snapshot contains the actual source material, including sensitive information in uploaded files, titles and source labels. Protect it like the live volume. Use trusted private storage and an independent copy on another device. A SHA-256 digest detects accidental changes. It does not authenticate an untrusted backup.

## Rehearse recovery

Restore to a **new** directory. Both commands refuse an existing destination, even an empty directory. Publishing uses an exclusive directory rename on [Windows](https://docs.python.org/3/library/os.html#os.rename), [Linux](https://man7.org/linux/man-pages/man2/rename.2.html) or [macOS](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/sys/stdio.h). Use a local filesystem and runtime that support the operation. Use local files with no symbolic links, junctions or hard links. The commands first build a private staging copy. Verification includes the catalog digest on restore, original file digests, SQLite integrity and foreign keys, and [full evidence checks](deployment.md#verify-a-restored-library) for each tenant. A complete directory appears under the requested name only after the checks pass.

~~~sh
omnimind restore /srv/omnimind/snapshot-01 /srv/omnimind/recovered-01
export OMNIMIND_HOME=/srv/omnimind/recovered-01
export OMNIMIND_TENANT=helpdesk
omnimind verify
omnimind lookup E17 -c manuals
~~~

Choose a tenant, collection and known query actually present in your library. Compare the two JSON summaries. `catalog_sha256` and `catalog_bytes` describe the saved catalog. The restored library gets a new internal catalog identity so it builds independent search caches. `revisions` includes historical documents and `objects` counts distinct retained originals. The reported totals should agree across backup and restore.

Before switching traffic, select the original encoder, check representative answers and old evidence IDs, open the corresponding media, and test the client grants separately. Keep the previous library intact. Switching a service requires an explicit restart against the recovered directory. Folder synchronization stays idle until you start it. If a source folder has moved or been replaced, review a dry run before resuming it. A restore preserves earlier folder ownership, including the original directory identity.

## 中文说明

在能访问数据卷的本机运维终端执行。备份包含**所有租户**的原件、历史版本、向量、预览、媒体关联和同步归属。请仅让有权管理所有租户的人访问备份。服务端继续使用原授权配置，另开独立的本机终端执行以下操作。设置了 `OMNIMIND_ACCESS_FILE`、`OMNIMIND_TOKEN` 或 `OMNIMIND_MCP_TOKEN` 的终端不能运行这两个命令。

以下示例假设 `D:\OmniMind` 已存在，`live` 为现有资料库。请替换为实际路径。备份与恢复的目标目录都必须尚未创建，放在同步范围和原库以外。目录和文件请使用本机普通路径，避开链接和目录联接。发布前后都不会替换已有目录。请使用支持原子无覆盖重命名的本地文件系统及运行环境。

~~~powershell
$env:OMNIMIND_HOME = 'D:\OmniMind\live'
omnimind backup D:\OmniMind\snapshot-01
omnimind restore D:\OmniMind\snapshot-01 D:\OmniMind\recovered-01
$env:OMNIMIND_HOME = 'D:\OmniMind\recovered-01'
$env:OMNIMIND_TENANT = 'helpdesk'
omnimind verify
omnimind lookup E17 -c manuals
~~~

- 备份期间仍可检索。复制数据库和所需原件时，发布、撤回与删除操作会等待写锁，等待超过 120 秒可能超时。建议在业务低峰操作。压缩和完整校验在备份副本中进行，不占用原库的写锁。
- 备份读取 SQLite 已提交的变更，保留可回查的历史资料。相同摘要和扩展名的原件只复制一份。授权文件、外部配置、权重、临时目录与检索缓存需分别管理。备份本身含原始资料和用户填写的来源信息，应放在受保护的存储中，另存一份到独立设备。摘要用于发现损坏，只恢复来源可信的备份。
- 两次输出的摘要、租户数、版本数、片段数和原件数应一致。恢复后会生成新的内部资料库标识，原证据编号保持不变。示例中的租户、集合与故障码需要换成自己的已知样例。
- 完整校验后，按原配置选用编码器，逐一确认授权、检索、历史引文和原件。恢复不会修改原库，也不会切换流量。确认可用后再单独重启服务并指定恢复目录。若源文件夹已移动或更换，先按[同步说明](folder-sync.md)预演。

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

For a live rollback, pause writes and synchronization. Retain a separate snapshot of the upgraded library for reconciling later changes. Use the newer release's `restore` command to restore the **pre-upgrade** snapshot into a new directory. Verify that copy before restarting the earlier service against it. The 0.12 releases do not track folder ownership. Keep them away from the upgraded directory. Any writes made after the pre-upgrade snapshot need separate reconciliation.

### 升级和回滚演练

在新版源码根目录执行上面的命令，使用可信的两份源码和同时满足两个版本基础依赖的 Python 环境。将 `--previous-src` 指向旧版的 `src` 目录，例如 0.12.0 或 0.12.1。脚本会核对版本和导入路径，用独立进程和本地编码器在临时目录生成测试资料。无需提供现有库的路径或凭据。

旧版写入两个租户的 5 个版本，新版先备份旧库，再打开它并同步 1 个新文件。独立恢复后应有 6 个版本，原有证据编号、历史原件、图文绑定、全文索引和向量均需保持一致。演练还会确认检索不能跨集合或租户越权。最后，旧版打开从升级前快照单独恢复出的库，核对原来的 5 个版本，再试写并检索一份新文档。检查失败时命令以非零状态退出。

实际回滚前，先暂停写入和文件夹同步，另存升级后的快照，供后续核对新增资料。使用新版的 `restore` 命令将**升级前快照**恢复到新目录，验证后再让旧版服务指向该目录。0.12 系列无法识别文件夹同步归属，勿直接让旧版写入升级后的库。升级前快照不含之后的写入，切换前请安排好这部分资料的核对和补录。
