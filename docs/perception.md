# Reviewing original media · 原始音画复核

`perceive` sends selected source pixels and sound to an **explicitly configured**
multimodal Chat Completions service. It can inspect an image, a PDF page, a
recording or aligned samples of a video. The separate [answer](answers.md) path
can answer from text without this service.

## Select a reviewer

By default there is no perception endpoint configured and no media is sent.
Choose an inference server you control. Enable only the input types that the
model and its API actually support. A visual-only model should use `image`.
A model that accepts interleaved images and WAV clips can use `image,audio`.

```sh
export OMNIMIND_PERCEPTION_URL=http://127.0.0.1:8000/v1/chat/completions
export OMNIMIND_PERCEPTION_MODEL=your-served-model
export OMNIMIND_PERCEPTION_INPUTS=image,audio
omnimind perceive "Which color appears as the music changes?" --collection lessons
```

These example settings assume an existing model server. No weights are
downloaded by this command. For an HTTP deployment, set the variables before
starting the OmniMind process serving the requests.

| Setting | Behavior |
| --- | --- |
| `OMNIMIND_PERCEPTION_URL` | Full `/chat/completions` URL. Only loopback is accepted by default. Redirects and environment proxy settings are disabled for this request. |
| `OMNIMIND_PERCEPTION_MODEL` | Model identifier required by that server. |
| `OMNIMIND_PERCEPTION_INPUTS` | Explicit `image`, `audio` or `image,audio`. This also controls which channels can be transmitted. |
| `OMNIMIND_PERCEPTION_API_KEY` | Optional bearer key managed by the service operator. |
| `OMNIMIND_PERCEPTION_ALLOW_REMOTE` | Set to `1` to permit a non-loopback HTTPS endpoint. This sends evidence outside the host. |
| `OMNIMIND_PERCEPTION_FRAMES` | Video frames per segment, 1–4. Default 3. |
| `OMNIMIND_PERCEPTION_SECONDS` | Maximum seconds from each audio or video segment, 1–8. Default 8. |
| `OMNIMIND_PERCEPTION_IMAGE_EDGE` | Longest JPEG edge, 256–1536 pixels. Default 1024. |
| `OMNIMIND_PERCEPTION_MAX_MIB` | Total serialized request size, 1–12 MiB. Default 5. Reduce the result limit or sampling settings for larger media. |

One process uses the same reviewer for all users. Ensure its operator has
permission to receive evidence across all eligible collections. A loopback URL
identifies the immediate peer only. Verify that the peer itself handles data as
intended. Visible page contents, faces, speech and ambient sounds can be private
even when file names and metadata are omitted.

## Review an exact source

Use a returned search hit's `id` as `evidence_id`. This pins a single segment,
including an earlier document version if explicitly selected and still
authorized. A supplied `collection` must match the pinned record.

```sh
omnimind perceive "What can you hear in this clip?" --evidence-id "$EVIDENCE_ID"
```

The equivalent authorized HTTP request uses `POST /api/perceive`.

```json
{"query":"What can you hear in this clip?", "evidence_id":"<hit id>", "collection":"lessons"}
```

Omit the ID for a ranked search. The question is required and limited to 4096
characters. The default candidate limit is 4, with a maximum of 6. An alternative
`POST /api/perceive/media` accepts a multipart `file`, `query`, optional
`collection` and `limit`. The uploaded file is a search probe. The reviewer
receives retrieved library evidence, never the probe as a citation. A
[remote embedding service](embeddings.md) can separately receive query inputs
during retrieval. Do not combine `media` with `evidence_id`.

## What reaches the model

* Photos and scanned pages are decoded from the archived source and rendered
  as resized JPEGs without original EXIF. Embedded Office pictures use their
  stored, normalized preview. Multiple hits on one PDF page send it only once.
  The whole selected page may be visible, including text outside a search hit.
* Video sampling seeks into the selected time interval and uses timestamps to
  discard earlier frames. The model sees discrete images. Motion between frames
  can be missed. Sound is read from the same interval as mono, 16 kHz,
  16-bit PCM in a WAV container. Missing channels do not create placeholder
  observations.
* The prompt contains a question and numbered observations. The service
  receives no original paths, catalog identifiers, access grants, document
  titles or stored captions as prompt fields. Attachments use Chat Completions
  [image_url](https://github.com/openai/openai-python/blob/main/src/openai/types/chat/chat_completion_content_part_image_param.py)
  and [input_audio](https://github.com/openai/openai-python/blob/main/src/openai/types/chat/chat_completion_content_part_input_audio_param.py)
  parts. Each attachment is preceded by a JSON text label with a unique
  `ref`, a segment group and the server-determined location.

The service must produce a JSON object in `choices[0].message.content`.
For example, if `m1` identifies the first frame and `m4` an audio excerpt:

```json
{"claims":[{"text":"The display is blue while a tone plays.","refs":["m1","m4"]}]}
```

OmniMind rejects unrecognized observation references and builds the citation
list in first-use order. Multiple observations from the same segment share one
citation. Its `meta.reviewed` lists the cited channels, page, sampled frame
times or audio range. Time values are seconds on the original source timeline.
The catalog remains unchanged.

`grounded: true` means the model's claims were bound to supplied observations.
The binding cannot verify the truth of a visual or acoustic interpretation.
Inspect the original evidence when the answer matters. Missing observations,
an empty claims array or invalid citations yield `grounded: false` and no
citations. Provider errors and oversized requests are surfaced separately.

Run `python -m pytest -q tests/test_perception.py` to exercise the actual HTTP
payload with generated media. The test peer checks transport and provenance.
It cannot measure a real review model's answer quality.

## Local image model smoke test

A Windows x64 CPU run used the Q8_0 model and Q8_0 projector from
[SmolVLM-256M-Instruct](https://huggingface.co/ggml-org/SmolVLM-256M-Instruct-GGUF/tree/b9e4379657e1450d04d02eec8e345667265b0a00)
(278,824,384 bytes combined) with [llama.cpp b13171](https://github.com/ggml-org/llama.cpp/releases/tag/b13171).
The in-process HTTP client uploaded temporary 256 × 256 PNGs with numeric names
and called `POST /api/perceive` once per pinned segment. The model ran as a
separate loopback HTTP server. All seven replies cited the correct document and
segment. **One of those replies was wrong.**

| Question | Inputs in order | Model answers in order |
| --- | --- | --- |
| What color fills the image? | Solid red, blue, green, yellow | red, blue, green, yellow |
| What shape is shown? | Black circle, triangle, square on white | circle, **circle**, square |

Both questions ended with `Reply with one English word.` The reported answers
are the predicted color or shape extracted from each sentence. Requests took
4.92–7.09 seconds each on this host after model startup. The inference process
peaked at about 362 MiB of working set. These examples check the image path.
They do not evaluate search, source selection, video, audio or general accuracy.

Without constrained decoding the first red image yielded no accepted answer.
An early grammar also let the model echo the example in the system prompt.
The run above used the following `single.gbnf` after tuning on the color inputs.
It permits abstention or one English sentence beginning with `The` and binds
the only possible attachment `m1`. It supplies no color or shape vocabulary.
Use this grammar only in an isolated single-image test.

```gbnf
root ::= "{\"claims\":[" ("{\"text\":\"The " [A-Za-z ,]{1,80} ".\",\"refs\":[\"m1\"]}")? "]}"
```

To repeat the check, use matching `LLAMA_API_KEY` and
`OMNIMIND_PERCEPTION_API_KEY` values in the two processes. Start the model
server with the following flags and adjust the port if needed.

```sh
llama-server -m SmolVLM-256M-Instruct-Q8_0.gguf \
  --mmproj mmproj-SmolVLM-256M-Instruct-Q8_0.gguf --grammar-file single.gbnf \
  --host 127.0.0.1 --port 8000 --offline --alias smol --no-ui --no-warmup \
  -ngl 0 --no-mmproj-offload -t 2 -tb 2 -np 1 -c 1536 -b 128 -ub 64 --cache-ram 16
```

Use the example URL above with `OMNIMIND_PERCEPTION_MODEL=smol`,
`OMNIMIND_PERCEPTION_INPUTS=image` and `OMNIMIND_PERCEPTION_IMAGE_EDGE=256`.
Pass each image segment's `id` as `evidence_id` and stop the test server when done.

## 中文说明

`perceive` 用于回看原图、PDF 页面、短时间内的视频帧和同步声音。默认关闭。
启用时必须指定模型服务地址、模型名和允许传送的通道。只支持图片的模型请设
`OMNIMIND_PERCEPTION_INPUTS=image`。非回环模型服务需要 HTTPS，并需显式设置
`OMNIMIND_PERCEPTION_ALLOW_REMOTE=1`。请先确认整个服务实例内可检索资料的
对外传输权限。

在检索结果中选择一条证据，把其 ID 传给 `evidence_id`，即可只核对该段原件。
上传图片、音频或视频进行检索时，上传文件仅用于找出相似证据。复核模型看到的是
命中的资料片段。若单独启用了远端向量服务，检索阶段仍可能传送查询内容。

引用中的 `meta.reviewed` 记录被引用的页码、帧时间或音频区间。程序会校验模型引用
是否确实对应已发送的证据。抽样可能遗漏快速动作，模型也可能误判声音或图像内容。
重要结论请回看原件。

本地 CPU 实测用 SmolVLM-256M 配合单图、单句输出约束，四张纯色图均识别正确。
另三张图中，模型把三角形误判为圆形，引用仍指向正确原图。这组样例只验证单图
复核链路，无法代表通用视觉、音频或视频问答能力。
