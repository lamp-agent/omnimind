# Single-node deployment

The [Windows launcher](local.md) and `omnimind serve` both default to loopback. They are the simplest options on a trusted single-user computer. In a shared environment issue a collection grant per client. A person with direct access to the library directory can read or modify its contents, including original files. Keep that directory private.

## Docker on a local machine

This example creates a **new library** in the `omnimind-data` volume for tenant `demo`, collection `exhibit`. To [share an existing library](shared-library.md#connect-the-three-clients), keep its original tenant and collections and point the service at its data. The [native proxy setup](#https-behind-a-local-reverse-proxy) uses an existing host directory.

Run the following from the checkout in a POSIX shell with Docker and the OmniMind CLI installed. The default CPU encoder needs no model download. The container runs as UID 10001 and requires an access file for its network listener. Keep the private configuration directory across restarts. If the directory or volume exists, use the restart instructions below or choose new names throughout.

```sh
(
  set -eu
  umask 077
  config="$HOME/.omnimind-demo"
  docker build -t omnimind:local .
  if docker volume inspect omnimind-data >/dev/null 2>&1; then
    echo 'Volume omnimind-data already exists.' >&2
    exit 1
  fi
  mkdir -m 700 "$config"
  mkdir "$config/grants"
  omnimind grant demo owner --collection exhibit --write > "$config/owner.json"
  python -c 'import sys,json; print(json.dumps(json.load(sys.stdin)["access_file"]))' \
    < "$config/owner.json" > "$config/grants/access.json"
  chmod 755 "$config/grants"
  chmod 644 "$config/grants/access.json"
  docker run --rm --name omnimind-local -d -p 127.0.0.1:8765:8765 \
    -v omnimind-data:/data --mount "type=bind,source=$config/grants,target=/grants,readonly" \
    -e OMNIMIND_ACCESS_FILE=/grants/access.json omnimind:local
)
```

Keep `$HOME/.omnimind-demo/owner.json` private (mode `600`). Only the `grants` directory containing the digest list is mounted. Wait for `docker ps` to show a healthy container. Enter the `token` from `owner.json` in the [workspace](http://127.0.0.1:8765/) and upload a file to `exhibit`. This check reads the token without printing it.

```sh
python - "$HOME/.omnimind-demo/owner.json" <<'PY'
import json, sys, httpx
with open(sys.argv[1]) as f:
    token = json.load(f)["token"]
with httpx.Client(base_url="http://127.0.0.1:8765/api/", trust_env=False) as api:
    assert api.get("status").status_code == 401
    api.headers["Authorization"] = "Bearer " + token
    info = api.get("status").raise_for_status().json()
    print(info["tenant"], info["encoder"], info["documents"])
PY
```

Stop with `docker stop omnimind-local`. For later starts, run this block in any shell under the same account. It checks the volume and grant file before starting. `--require-existing` also checks the catalog.

```sh
(
  set -eu
  config="$HOME/.omnimind-demo"
  docker volume inspect omnimind-data >/dev/null
  if [ ! -s "$config/grants/access.json" ]; then
    echo "Missing or empty grant file: $config/grants/access.json" >&2
    exit 1
  fi
  docker run --rm --name omnimind-local -d -p 127.0.0.1:8765:8765 \
    -v omnimind-data:/data --mount "type=bind,source=$config/grants,target=/grants,readonly" \
    -e OMNIMIND_ACCESS_FILE=/grants/access.json omnimind:local \
    omnimind serve --host 0.0.0.0 --require-existing
)
```

Confirm the tenant, document counts and a saved citation before opening access. A write grant also permits deletion of every revision of a source. Use separate read-only grants for agents. See [HTTP authorization](server.md), [MCP integration](mcp.md) and [LampOS deployment](../integrations/lampos/README.md).

To rotate grants, prepare a new digest list on the host in the same directory. Set it to mode `644` **before** atomically replacing `access.json` so UID 10001 can still read it. Keep `grants` at `755` and its private parent at `700`. Keep plaintext tokens outside the mount. Recheck `/healthz` and each affected client's access.

## Readiness, access and recovery

`GET /healthz` is the unauthenticated Docker probe. A healthy worker replies with an empty `204`. It opens the existing SQLite catalog in read-only mode, checks its identity, encoder, schema version and chunk table, opens the object directory and parses the configured grant list. A failed check returns an empty `503`. The local host and origin rules still apply. This check uses no client quota. Keep it on the private listener. When it fails, check the volume and file permissions, grant file and encoder configuration before restarting. Starting a service on an empty mount can create an empty library.

Use a read grant and `GET /api/status` to check the expected tenant and visible counts. Use a known query and reopen its citation to check the data and models. Probes alone cannot detect an empty library, expired external credentials, a missing source object or incorrect answers. See [per-client usage and admission settings](usage.md) for latency and rate limits.

To check a locally built image with the development dependencies installed, run this [isolated drill](../benchmarks/container_smoke.py). It launches a trusted image with networking disabled, creates random grants and a disposable named volume and removes its containers and volume afterward. The two service starts use separate directories on that volume. The exercise checks an unembedded Chinese PDF, access boundaries, a restart, an online snapshot and a restored copy. Each read must return the same ID, page and answer span.

~~~sh
python -m benchmarks.container_smoke omnimind:local --output work/container.json
~~~

The [0.19 deployment report](../benchmarks/results/docker-0.19.json) records the nine checks and local image ID. The image installs Noto CJK fonts for documents without embedded glyphs. When possible, embed the correct fonts at export. A successful test with the sample table does not cover all PDF font substitutions.

## HTTPS behind a local reverse proxy

This example starts a **native service** for an existing host library. Docker's named volume stays with Docker. To move that library to the host, [back up and restore](recovery.md) it first. Set the restored path, original encoder configuration and the matching host grant file. The shared factory requires absolute paths for both settings and checks the existing catalog before serving.

The CLI ignores proxy headers. Run the ASGI server directly when only your trusted proxy can connect to this private loopback listener. Use the dedicated factory below for this configuration.

```sh
export OMNIMIND_HOME=/srv/omnimind/live
export OMNIMIND_ACCESS_FILE=/srv/omnimind/config/access.json
python -m uvicorn omnimind.server:create_shared_app --factory --proxy-headers \
  --forwarded-allow-ips=127.0.0.1 --host 127.0.0.1 --port 8765 --no-access-log
```

Preserve the original HTTP Host (including an explicit port), set `X-Forwarded-Proto` to the external scheme at the proxy, and overwrite incoming forwarded headers. Otherwise the browser's HTTPS Origin will disagree with the service URL and form submissions will be rejected. Do not trust forwarded headers from arbitrary clients.

## Verify a restored library

After restoring into a separate directory, point `OMNIMIND_HOME` at that copy. Select the correct tenant with `OMNIMIND_TENANT` in local mode, or provide the usual `OMNIMIND_ACCESS_FILE` and `OMNIMIND_TOKEN` in grant mode. Pause deletions during verification. The SQLite snapshot and filesystem reads occur at different times.

```sh
omnimind verify --quick
omnimind verify --collection exhibit --require-nonempty
```

The command opens the existing database read-only without loading a model. It checks visible revisions including retired ones, original file presence and size, segment positions and counts, vector dimensions and the presence of full-text index rows. A full run also computes original SHA-256 digests and checks vector norms. The JSON report includes up to 20 example document IDs. Exit status 2 indicates failed checks. With `--require-nonempty`, zero visible revisions also fail the check. Confirm the reported counts and check a current citation before [restarting a shared service](recovery.md#service-startup) with `omnimind serve --require-existing`. To check other tenants, repeat with their grants. A clean report does not check model semantics, the content of sparse postings or the accuracy of previews.

## Operational limits

- On Windows, the single-process server uses a selector with Python 3.11–3.13, 3.14 before 3.14.11 and 3.15 before 3.15.3. This lets it shut down after the browser [cancels a media transfer](https://github.com/python/cpython/issues/163645). The [selector supports up to 512 sockets](https://docs.python.org/3.12/library/asyncio-platforms.html#windows). For larger deployments use Linux or a Python version with the fix.
- Run one HTTP worker per library. For [folder sync](folder-sync.md) use the same library and model settings. A separate watcher loads its own models and caches. A file becomes searchable after its revision commits.
- Budget RAM for the encoder, SQLite, decoding, active requests and [vector blocks](vector-cache.md). Each worker has its own [query cache](query-cache.md). Temporary vector storage uses disk in the library. See the [scale measurements](scale.md) before selecting cache sizes or enabling an approximate index.
- For an [online snapshot](recovery.md) run `omnimind backup` from a separate local owner shell with volume access. Reads continue while publication and deletion wait during the copy. Use a destination outside the library and the sync root. To take a manual directory copy instead, stop all writers and include the catalog, sidecars and objects. Restore to a separate location with matching model settings. Preserve the pre-upgrade snapshot. For a [live switch](recovery.md#switch-to-a-restored-library), pause all writers, take a final backup and verify the new restore before reopening access.
- For shared deployments, terminate TLS at a trusted proxy. Align the host and origin sent to the service and enforce request size, rate and concurrency limits at the edge. Keep data volumes and model credentials outside the web root.
- Keep external inference disabled until data transfer is appropriate. Model endpoints can receive content from uploads and search probes. Restrict outgoing access to the endpoints you intend to use.
- The basic image omits optional neural dependencies. To use a local neural model, start with the [native setup](gemma.md) and allocate a separate library. Installing new weights does not re-encode an existing index.

## 中文说明

在 Windows 上使用 Python 3.11 至 3.13、3.14.0 至 3.14.10 或 3.15.0 至 3.15.2 时，单进程服务会采用 Selector，避免浏览器[中断音视频请求后服务无法退出](https://github.com/python/cpython/issues/163645)。此时[最多支持 512 个套接字](https://docs.python.org/3.12/library/asyncio-platforms.html#windows)。需要更多连接时可使用 Linux 或已修复的 Python 版本。

个人电脑可使用[本机启动器](local.md)。[Docker 示例](#docker-on-a-local-machine)会在新卷 `omnimind-data` 中建库，使用租户 `demo` 和集合 `exhibit`，只映射到宿主机回环地址。要[共享已有库](shared-library.md#共用一份资料库)，请沿用原库的目录、租户、集合和编码器。只给 Agent 授予所需集合的只读权限。

请长期保留 `$HOME/.omnimind-demo`。其中的 `owner.json` 含明文令牌，仅限本人读取。容器只挂载授权摘要所在的 `grants` 子目录。停止时用 `docker stop omnimind-local`，下次用同一账户执行上方带 `--require-existing` 的整段命令。启动后核对租户、文档数和一条已保存的引用。

轮换授权时，在宿主机 `grants` 目录内准备只含授权摘要的新文件，先将权限设为 `644`，再原子替换 `access.json`，确保容器用户 UID 10001 能读取。保持 `grants` 权限为 `755`，上级私有目录为 `700`。明文令牌始终放在挂载目录外。替换后检查 `/healthz` 和相关客户端权限。

[反向代理示例](#https-behind-a-local-reverse-proxy)在宿主机上直接启动服务，不会自动读取 Docker 卷。若要迁移容器中的资料，请先[备份并恢复](recovery.md)，再将 `OMNIMIND_HOME` 指向宿主机上的恢复库，沿用配套的编码器和授权文件。共享服务入口 `create_shared_app` 要求资料目录、授权文件均使用绝对路径，启动前会检查目录中的已有资料库。

`GET /healthz` 正常时返回空的 `204`，打不开原件目录、授权文件异常或索引身份不匹配时返回空的 `503`。它不占查询额度，也不调用模型。启用服务后，请再用只读身份访问 `/api/status`，核对租户、文档数，并提问一次、打开原文。出现异常时先检查挂载卷和目录权限，避免服务重启后指向空库。

在装有开发依赖的源码目录执行 `python -m benchmarks.container_smoke omnimind:local --output work/container.json`，可以用临时卷验收本地镜像。容器只使用内部回环地址，检查中文表格引用、读写权限、租户隔离、重启和备份恢复。选用尚不存在的输出文件。

一个库运行一个 HTTP 工作进程。部署[文件夹同步](folder-sync.md)时，另一个进程加载模型也会占用内存和显存。按授权设置[请求频率、并发数和审计](usage.md)。使用[在线备份](recovery.md)可继续查询，复制阶段发布和删除会等待。手工复制目录前需停掉写入，保留 SQLite 主文件、附属文件和原件。另存模型设置和授权配置，演练副本仅供核验。[正式切换](recovery.md#正式切换)前暂停写入，取最终快照，恢复到新目录并重新核验。
