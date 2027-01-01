# Sync a local folder · 本地文件夹同步

[中文说明](#同步本地文件夹) · [File types](media.md) · [Permissions](server.md) · [Shared service](shared-library.md)

Keep manuals, photos and recordings in a source folder. Run the CLI on the machine that owns the library. Use the same `OMNIMIND_HOME`, encoder and enrichment settings as your service. The source folder and the index must be separate directories, neither inside the other. Choose a directory containing only material that readers of this collection may see.

## Choosing an import method

Use `sync-folder` from the first import if you want updates. A previous `omnimind ingest ./manuals` uses names like `manuals/start.txt`. Sync tracks a separate revision history. The preview adds `other_source_document_id` when a file matches that exact source label in the same tenant and collection. Check that document before continuing. A matching name alone cannot establish that two files are the same. Renames, case changes and custom labels may escape this check.

When switching from `ingest`, including imports made in 0.12.0, [back up the library](recovery.md) first. Preview and publish to a new collection such as `support` using the first two commands below. Leave `--resume` off until this folder has published a file there. Sync never adopts or retires one-off uploads.

The old collection still has current documents. **All collections** and unfiltered CLI searches can return both copies. Select `support` in the sidebar and pass `-c support` on the CLI. For example, compare `omnimind lookup E17` with `omnimind lookup E17 -c support`. If readers need to keep searching all collections without seeing the old copies, use a separate library for sync and retain the previous library for old citations.

## Preview and publish

For example, put two documents in `./manuals` and run these commands from its parent directory. Use a write grant for the target collection, including previews. The default local encoder works offline.

~~~sh
omnimind sync-folder ./manuals -c support --tag Model-X --tag v2 --dry-run
omnimind sync-folder ./manuals -c support --tag Model-X --tag v2
omnimind sync-folder ./manuals -c support --tag Model-X --tag v2 --watch 30
~~~

When continuing an existing sync, add `--resume` to any of these commands. This checks for a prior publication from the same source folder in the selected tenant and collection, including a retired revision. A missing library stops the command. A folder with no matching history reports `sync_history_not_found` without importing anything. In watch mode the check runs on every pass. An empty first scan or a one-off upload cannot establish this history. Check the source location, library and tenant before retrying.

- A preview reads file contents to compare hashes. It skips parsing, encoding, publication and retirement. A format error may therefore surface on the first real import.
- With no `catalog.sqlite3` in `OMNIMIND_HOME`, the first preview leaves the destination untouched. It checks the grant, source paths, tags and file contents without initializing an encoder. Choose your encoder before opening the library or importing files. An existing catalog uses the normal library startup and checks the encoder and extraction settings. If another process creates the catalog during the preview, repeat the preview.
- The first two commands make one pass each. The third runs immediately and waits 30 seconds between passes until you press **Ctrl+C**. Use a polling interval of at least one second and run previews separately. Allow time for reading every file. Use one watcher per folder and collection. A separate neural watcher may load another copy of the model.
- Unchanged files keep the same document and evidence IDs. Each pass compares bytes by SHA-256, even when the modification timestamp is unchanged. Changing the label set or extraction settings can publish new revisions. Supply all desired tags on every run. Omitting them clears existing sync tags.
- The CLI follows the configured ingestion pipeline. Processing a file can involve an external encoder if you configured one. Sync never writes into the source tree.
- A file being replaced during import can be retried on the next pass. Successful files stay published when another file fails.

When upgrading a library, preview with the original folder, collection and tags. The first scan with the [caption parser](moment-quotes.md) can report an update for an unchanged WebVTT file or a recording with indexed subtitles. Publishing refreshes its evidence in a new revision. A recording without indexed subtitles will keep its IDs if only this parser changed. Allow time to index captioned recordings again.

## Missing, renamed and restored files

By default, a missing file stays searchable and appears under `missing`. To withdraw missing documents from current results, preview and apply the following commands.

~~~sh
omnimind sync-folder ./manuals -c support --tag Model-X --tag v2 --retire-missing --dry-run
omnimind sync-folder ./manuals -c support --tag Model-X --tag v2 --retire-missing
~~~

A rename creates a new source at the new relative path. The old one follows the missing-file policy. Retirement preserves originals, history and old citations. If the old name returns, it receives the next revision number. To keep history, move the original out of the watched folder and use `--retire-missing`. Deleting a file in the workspace removes its full revision history. Pause the watcher first. If the file remains in the folder, the next sync will import it again as a new document.

Each pass checks that this folder's current archived originals are present, regular files without links and match their expected sizes. When a pass can retire missing documents, including in a preview, it also checks SHA-256 once per distinct original before acquiring the retirement lock. This covers both retained files and retirement candidates. Allow extra read time for large archives.

When publishing new or changed files, the importer verifies the bytes of an existing original before sharing it with another source or revision. During the same pass, further uses of that original recheck its file identity and metadata. A routine scan of unchanged files still avoids rereading the archived bytes. Run `omnimind verify` to check stored content, including historical versions.

When `clock_not_advanced` appears, the machine's UTC clock has not passed the source's last publication or withdrawal. The writer rechecks the time for up to half a second. If it still cannot record a later time, it leaves that revision unchanged. A failed retirement keeps the entire missing set searchable. Check the host clock, then repeat the scan. Other file updates that already succeeded are retained. After a rename, retirement also waits for a time later than the creation of the replacement. A retry includes already published files, so historical searches continue to find the old name until the new one is available.

An `invalid_original` error blocks retirement. Run `omnimind verify --collection support` with the affected collection name and check the [recovery instructions](recovery.md) before retrying. Sync does not repair damaged originals. Use a full verification to check historical revisions or detect same-size damage between retirements.

Sync limits retirement to revisions it published in this folder, tenant and collection. In one catalog transaction it checks that all present files still point to their expected revisions, checks missing paths and scans the directory entries and file metadata again before committing. This final scan does not reread the contents of every file. An incomplete scan, failed import, detected file change or conflicting publication cancels all retirements in the batch.

The filesystem can change after a path has been checked. For a busy folder, pause edits during withdrawal or run another pass afterward to catch late changes. If there are no eligible files, inspect the folder and mount first. Only add `--allow-empty` to `--retire-missing` when you intend to withdraw every missing document from this source. This option still requires access to the original folder.

Keep the root directory in place. A missing root or changed device or directory identity stops processing for that pass. If a mount disappears, restore it at its original path and check a fresh preview. See [recovery after replacing the source drive](recovery.md#after-replacing-the-source-drive) if the original directory is unavailable. Moving the entire folder to a new path starts a different source. Different tenants and collections have independent histories. A direct upload with a sync source name can create a conflict. Use a different source name for manually maintained documents.

## Read the report

A single pass prints one JSON report and exits with code 1 if any item failed. The watcher prints one complete JSON object per line. It retries failed files on the next pass. A changed or revoked grant stops the watcher. Use a [backup](recovery.md) to preserve both document history and sync ownership.

Each pass includes a UTC start time, collection, opaque folder ID, counts and relative paths. Keep the report private if filenames are sensitive. The source name in the catalog uses `folder/<folder_id>/<relative path>`, with path case normalized on Windows. The absolute local path stays out of the report and source name.

| Count | Meaning |
| --- | --- |
| `added`, `updated` | New or revised sources. With `--dry-run`, these are planned changes |
| `unchanged` | Same bytes and indexing metadata. No model run |
| `missing` | Absent or excluded source kept current |
| `retired` | Withdrawn from current search, or planned withdrawal in a preview |
| `skipped` | Count only. Includes unsupported files, hidden entries, temporary Office files, hard links, symlinks and junctions |
| `errors` | Review the affected relative paths and reasons under `items`. Retry after resolving the issue |

## 同步本地文件夹

需要持续更新的目录，从第一次导入就使用 `sync-folder`。一次性导入 `omnimind ingest ./manuals` 会记录 `manuals/start.txt` 这样的来源名。同步会另建版本历史。在同一租户同一集合里，如果预演找到与上述来源名完全相同的当前文档，会在对应条目给出 `other_source_document_id`，便于核对。名称相同不一定是同一份资料。重命名、大小写变化和自定义来源名都可能使这项提示失效。

如果以前用 `ingest` 导入过资料，切换到同步前请先[备份原库](recovery.md#中文说明)。0.12.0 的导入也适用。选一个新集合，例如 `support`，按[预演与发布](#preview-and-publish)的前两条命令操作。第一次不要加 `--resume`，等这个目录在新集合发布过文件后再用。同步不会接管或撤下一次性导入的文档。

旧集合里的资料仍是当前版本。工作台默认的「全部知识库」和未指定集合的命令行检索都可能同时命中新旧两份。请在侧栏选择 `support`，命令行加 `-c support`。例如，同一故障码可用 `omnimind lookup E17` 和 `omnimind lookup E17 -c support` 对照。若希望默认搜索全部集合也只看到新资料，可另建独立库进行同步，保留原库供旧引用回查。

网页删除会移除该来源的全部历史。请先暂停轮询，原文件仍在时下次同步会当作新文件重新导入。要保留历史和旧引用，请把原文件移出同步目录，再预演并执行 `--retire-missing`。

把需要共享的手册、图片、录音和视频放在单独的资料夹中。从能够直接访问资料库的机器运行命令，沿用服务的 `OMNIMIND_HOME`、编码器和提取配置。原始资料夹和索引目录不能互相包含。同步和预演都需要目标知识库的写权限。默认轻量模式可离线使用。

1. 参考[预演与发布](#preview-and-publish)，先加 `--dry-run` 对照文件内容和标签。若 `OMNIMIND_HOME` 下尚无 `catalog.sqlite3`，预演会核对权限、路径、标签和文件内容，不会创建目标目录或数据库，也不会初始化编码器。请在首次打开库或实际发布前选定编码器。已有库预演会按正常启动流程检查编码器和提取配置。若预演期间其他进程创建了库，请重新预演。
2. 去掉 `--dry-run` 执行一次同步。每次传入完整标签，省略标签会清除同步文件已有的标签。内容和相关配置没变时，无需重新编码，文档与证据编号保持不变。
3. 如需持续更新，使用 `--watch 30` 立即同步，此后每轮完成后等待 30 秒。间隔最短为 1 秒。预演与轮询要分开执行。按 Ctrl+C 停止。每轮会读取文件以核对内容。神经模型模式下请为独立同步进程预留内存和显存。
4. 检查每轮的 `ok`、`counts` 和 `items`。报告只记录资料夹标识、相对路径、处理结果和版本等信息。若文件名敏感，请妥善保存。某一份文件失败时，其他已成功的文件保持可用。修正问题后重跑即可，轮询模式会自动重试。权限变更或撤销会停止轮询。

单次运行输出一份 JSON 报告，有条目失败时退出码为 1。轮询模式每轮输出一行完整的 JSON，便于收集运行记录。[备份和恢复](recovery.md)可以同时保留历史版本与同步归属。

**接续原有同步时可以加 `--resume`。** 预演、实际同步和每轮轮询都会检查这个目录在指定租户和集合下是否发布过文档，已撤下的版本也算。若库不存在，命令会停止。若目录没有对应的记录，本轮会报告 `sync_history_not_found`，不会把文件当成首次导入。空目录的首次扫描和一次性上传都不会建立这段历史。请先核对路径、租户和集合，再按[恢复步骤](recovery.md#源盘更换后如何恢复同步)处理。

升级后，建议按原来的目录、知识库和标签先运行一次预演。新版[字幕解析器](moment-quotes.md#音视频原话定位)首次处理旧库的 WebVTT 文件或已提取内嵌字幕的音视频时，即使原件相同，也会报告更新。发布后可以用新版证据核实署名。请为重新索引较长的音视频预留时间。未提取到字幕的录音和视频会保留原编号，除非另有变化。

**默认保留缺失文件。** 删除本地文件后，报告会标记 `missing`，当前知识库仍能查到它。改名按新路径入库，旧路径沿用缺失处理规则。需要从当前检索结果撤下旧文件时，先用 `--retire-missing --dry-run` 查看待撤下的清单，再去掉 `--dry-run`。原件、历史版本和旧引用仍可回查。原路径重新出现时，以新版本继续发布。

每轮同步会检查本资料夹当前版本的归档原件是否存在、是否为无链接的普通文件、大小是否正确。如有待撤下的资料且允许撤下，预演和实际执行都会在撤下事务开始前额外核验归档原件的 SHA-256。保留和待撤下的资料都会检查，同一份原件每轮只读取一次。大资料库需要预留相应的读取时间。

新增和更新的文件如果要共用已有的归档原件，入库前会核对这份原件的内容。单轮内再次复用时，检查文件标识和元数据是否变化。普通扫描中，未变化的文件仍然无需重新读取归档原件。

出现 `clock_not_advanced` 时，系统时间还没有超过上次发布或撤下的时间。写入程序会在半秒内重试。时间仍未恢复时，保留当前版本。若批量撤下遇到这个问题，本次缺失的文件都会留在检索结果中。请检查主机时钟后重试。先前已成功的其他文件更新会保留。 例如文件改名后，只有当前时间晚于新文件的发布时间，旧文件才会撤下。下一轮重试时仍会检查这个时间，保证按历史时间回查时至少能找到其中一个名称。

如报告出现 `invalid_original`，本轮暂停撤下。请将 `omnimind verify --collection support` 中的集合名替换成实际名称，核查原件并按[恢复说明](recovery.md)处理后再试。同步不会自动修复原件。需要检查历史版本或排查普通同步无法发现的等长损坏时，请执行完整校验。

只有本资料夹在当前租户和集合中同步发布的版本才能撤下。系统在同一数据库事务中核对留存文件的版本和归属，检查每个缺失路径，并在提交前复查目录项与文件元数据。最后一次扫描无需重读全部文件内容。扫描不完整、检测到文件变化、入库失败或发布冲突时，本轮不会撤下任何资料。

数据库事务无法锁定文件系统。检查过的路径仍可能发生变化。资料夹频繁变动时，建议撤下期间暂停编辑，或完成后再同步一轮。如果没有找到可导入文件，先确认目录与挂载状态。确实要撤下这个来源的全部缺失文件时，才同时指定 `--retire-missing --allow-empty`。

请保持资料夹根目录不变。根目录不可用或设备、目录身份变化时，本轮暂停处理。挂载恢复后重新预演。原目录无法找回时，请按[源盘更换后的恢复步骤](recovery.md#源盘更换后如何恢复同步)处理。整个资料夹改到新路径会被识别为新来源。隐藏项目、临时 Office 文件、硬链接、符号链接和目录联接均跳过。手工维护的文件请使用不同的来源名，避免与同步文件冲突。
