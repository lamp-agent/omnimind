# Single-node deployment

The [Windows launcher](local.md) and `omnimind serve` both default to loopback. They are the simplest options on a trusted single-user computer. In a shared environment issue a collection grant per client. A person with direct access to the library directory can read or modify its contents, including original files. Keep that directory private.

## Docker on a local machine

Build the image from the checkout. The default CPU encoder runs without a model download. The image starts as UID 10001, uses `/data` for durable state and refuses a network listener without an access file. The example below runs in a POSIX shell with Docker and an installed OmniMind CLI. Choose a new, private configuration directory on the host.

```sh
docker build -t omnimind:local .
umask 077
config=$(mktemp -d)
omnimind grant demo owner --collection exhibit --write > "$config/owner.json"
mkdir "$config/grants"
python -c 'import sys,json; print(json.dumps(json.load(sys.stdin)["access_file"]))' \
  < "$config/owner.json" > "$config/grants/access.json"
# The container must be able to read the digest list. The private parent stays mode 700.
chmod 755 "$config/grants"
chmod 644 "$config/grants/access.json"
docker run --rm --name omnimind-local -d -p 127.0.0.1:8765:8765 \
  -v omnimind-data:/data -v "$config/grants:/grants:ro" \
  -e OMNIMIND_ACCESS_FILE=/grants/access.json omnimind:local
```

Keep `owner.json` private. It contains the generated client token. Only the digest directory is mounted into the container. Enter the token in the [workspace](http://127.0.0.1:8765/) and select the authorized collection `exhibit` for the first upload. You can also run this check in the same shell.

```sh
python - "$config/owner.json" <<'PY'
import json, sys, httpx
with open(sys.argv[1]) as f:
    token = json.load(f)["token"]
with httpx.Client(base_url="http://127.0.0.1:8765/api/", trust_env=False) as api:
    assert api.get("status").status_code == 401
    api.headers["Authorization"] = "Bearer " + token
    info = api.get("status").raise_for_status().json()
    print(info["tenant"], info["encoder"], info["documents"])
PY
docker stop omnimind-local
```

The named volume survives shutdown. Restart by repeating the `docker run` command with the same grant directory. To rotate grants, atomically replace the digest file on the host. A write grant also permits deletion of every revision of a source. Use separate read-only grants for agents. See [HTTP authorization](server.md), [MCP integration](mcp.md) and [LampOS deployment](../integrations/lampos/README.md).

## HTTPS behind a local reverse proxy

The CLI ignores proxy headers. To publish the workspace via a TLS proxy on the same host, set `OMNIMIND_ACCESS_FILE` first and run the ASGI server directly. The following assumes only your trusted proxy connects to this private loopback listener.

```sh
export OMNIMIND_ACCESS_FILE="$config/grants/access.json"
python -m uvicorn omnimind.server:create_app --factory --proxy-headers \
  --forwarded-allow-ips=127.0.0.1 --host 127.0.0.1 --port 8765 --no-access-log
```

Preserve the original HTTP Host (including an explicit port), set `X-Forwarded-Proto` to the external scheme at the proxy, and overwrite incoming forwarded headers. Otherwise the browser's HTTPS Origin will disagree with the service URL and form submissions will be rejected. Do not trust forwarded headers from arbitrary clients.

## Verify a restored library

After restoring into a separate directory, point `OMNIMIND_HOME` at that copy. Select the correct tenant with `OMNIMIND_TENANT` in local mode, or provide the usual `OMNIMIND_ACCESS_FILE` and `OMNIMIND_TOKEN` in grant mode. Pause deletions during verification. The SQLite snapshot and filesystem reads occur at different times.

```sh
omnimind verify --quick
omnimind verify --collection exhibit
```

The command opens the existing database read-only without loading a model. It checks visible revisions including retired ones, original file presence and size, segment positions and counts, vector dimensions and the presence of full-text index rows. A full run also computes original SHA-256 digests and checks vector norms. The JSON report includes up to 20 example document IDs. Exit status 2 indicates failed checks. Confirm that the reported counts match the expected library, since a valid empty grant can see zero items. To check other tenants, repeat with their grants. A clean report does not check model semantics, the content of sparse postings or the accuracy of previews.

## Operational limits

- Run a single process for a library. On large imports, allow time for CPU decoding, inference and the index commit. A file becomes searchable after that commit.
- Stop all writers before taking a full directory backup, including the SQLite catalog, sidecars and object storage. Restore to a separate directory with the same encoder configuration. Verify representative hits and open their sources before replacing any active directory.
- For shared deployments, terminate TLS at a trusted proxy. Align the host and origin sent to the service and enforce request size, rate and concurrency limits at the edge. Keep data volumes and model credentials outside the web root.
- Keep external inference disabled until data transfer is appropriate. Model endpoints can receive content from uploads and search probes. Restrict outgoing access to the endpoints you intend to use.
- The basic image omits optional neural dependencies. To use a local neural model, start with the [native setup](gemma.md) and allocate a separate library. Installing new weights does not re-encode an existing index.

## 中文说明

个人电脑可使用[本机启动器](local.md)。Docker 默认在容器内监听所有网卡，必须配置摘要授权文件。上方示例只把服务映射到宿主机回环地址，数据保存在独立卷中。请妥善保管宿主机上的 `owner.json`，其中包含访问令牌。只给 Agent 授予所需集合的只读权限。备份前请停掉所有写入，完整保存资料目录和模型配置。
