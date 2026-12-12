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
