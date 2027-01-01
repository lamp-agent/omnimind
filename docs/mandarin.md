# 普通话录音里的原话定位

[English](#mandarin-quote-retrieval) · [在工作台查找](moment-quotes.md#音视频原话定位) · [评测程序](../benchmarks/mandarin_timeline.py) · [数据处理](../benchmarks/mandarin_data.py)

拿到一份简体笔记，怎样回到录音里说这句话的时间？如果转写写成“核對綠色標籤”，查“核对绿色标签”时可以在「逐字定位」里选择「简繁通查」。命中时会展示转写原文。点击播放前后几秒，听清这句话是要求、建议还是提醒。

这里测的是在长音轨中找回一句话，区分找对音轨、找对录音段和没找到。参考文本没有逐字时间，无法据此确认某个词开始于第几秒。

## 测法

数据来自 Conneau 等人的 [FLEURS 语音集](https://huggingface.co/datasets/google/fleurs)，任务和数据采集见[原论文](https://arxiv.org/abs/2205.12446)。使用普通话简体中文分支 `cmn_hans_cn`，按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 署名。此处对语音做采样格式转换、分组和拼接，从参考文本抽取检索短语，结果仅发布汇总数字。这项定时文本查找实验由 OmniMind 定义，和 FLEURS 原有的语音识别任务不同。

| 固定文件 | 录音条数 | 独立句子 | 音轨 | 每种条件的问题数 | 文件 SHA-256 |
| --- | ---: | ---: | ---: | ---: | --- |
| [验证集](https://huggingface.co/datasets/google/fleurs/resolve/be675a8bc08e10d67498831e25d9f87e7e498336/cmn_hans_cn/validation-00000-of-00001.parquet) | 409 | 150 | 19 | 147 | `18698ffdd46c36c54af641821684d3f0313a7b64e0a49615597ec61a98f2b57e` |
| [测试集](https://huggingface.co/datasets/google/fleurs/resolve/be675a8bc08e10d67498831e25d9f87e7e498336/cmn_hans_cn/test-00000-of-00001.parquet) | 945 | 349 | 44 | 343 | `87c0aebbe183f3a36ac87b5c3421b6ab57036824744ff695029a3f858e7622fd` |

1. 按文件顺序，每个句子取第一次出现的录音。保留 16 kHz 单声道，转成 16 位有符号 PCM。每八段放在同一音轨，前后和段间各留 0.75 秒静音。最后一组按实际数量处理。入库时统一标题，参考文本不参与转写和索引。
2. 在每句的参考文本里找最靠近中央、连续出现且能唯一标明来源的八个汉字。距中央一样时取靠前的短语。忽略非汉字并统一简繁后仍须唯一。九句没有合适短语，仍保留在音轨中。选择过程、测试题和音轨内容均在转写前固定。
3. 每个短语查三次。首次保留全部音轨。第二次把末字换为不同的常见字，替换后的短语在该组全部参考文本中均不存在。第三次保持原问，从读者可查的版本中移除正确音轨。两种反例分别计数。
4. 关键词模式找相关片段。原文和简繁模式定位在同一条定时转写中的完整连续短语。三种方式用相同音频和同一次转写，均按前五条计分。从同一读者身份重新打开每条返回的证据，核对文档版本、时间范围、引用文字和可见性。
5. 主指标为首条结果的时间中点落在正确录音内的题数。另记整段落在正确录音内的题数、误点到同一音轨中另一段的题数、两类反例返回空列表的次数。简繁与原文按题配对，以整条音轨为单位重采样一万次，给出主指标差值的 95% 区间。

## Mandarin quote retrieval

The two pinned FLEURS Mandarin splits above contain several speakers reading the same sentences. We take the first recording per sentence in file order and build tracks of eight recordings each, with 0.75 seconds of silence between them and at both ends. All tracks use the same title. Only the audio is indexed. The 16 kHz mono float samples are rounded to signed 16-bit PCM. The [data preparation code](../benchmarks/mandarin_data.py) checks the source SHA-256 and a second manifest covering the rows, intervals, audio and queries.

Before transcription, select the unique eight-character Han phrase nearest the center of each raw reference, breaking ties to the left. Require uniqueness even after removing separators and converting to simplified Chinese. Each of the 147 validation and 343 test queries has two negative controls. One replaces the last character with a frequent alternative absent in that context. The other repeats the original query with the entire source track excluded from the reader's scope. All 499 recordings remain in the index for their respective splits, including the nine without a suitable query.

Use the same transcription and top-five budget for keyword retrieval, literal quotation and the optional Han script conversion. Reopen the evidence as the requesting reader and verify the exact transcript, time range and revision. A keyword hit identifies a candidate. A quotation must point back to a continuous substring in a timed transcript. The primary measure is whether the first interval's midpoint falls inside the correct recording. Also count fully contained intervals and empty returns on each negative control. Subtract literal from Han midpoint accuracy on paired questions. Resample whole tracks with replacement 10,000 times, retaining all queries on each selected track. The percentile interval uses NumPy's default generator with seed 131.

## 录音定位结果 · Results

[验证集 147 题 · Validation](../benchmarks/results/moment/mandarin-validation.json) · [测试集 343 题 · Test](../benchmarks/results/moment/mandarin-test.json) · OmniMind 0.46.0 · Whisper Small · Windows · CPU int8

| 数据 Split | 方法 Method | 音轨 Track | 中点 Midpoint | 整段 Inside | 未找到 Empty | 秒 Median s | 改字为空 Edited | 隐藏为空 Withheld |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 验证 Validation | 关键词 Keywords | 144 | 144 | 66 | 1 | 7.3 | 1 | 20 |
| 验证 Validation | 原文 Literal | 45 | 45 | 45 | 102 | 1.5 | 147 | 147 |
| 验证 Validation | 简繁 Han | 74 | 74 | 74 | 73 | 1.48 | 147 | 147 |
| 测试 Test | 关键词 Keywords | 327 | 326 | 127 | 0 | 7.395 | 0 | 18 |
| 测试 Test | 原文 Literal | 134 | 134 | 134 | 209 | 1.5 | 343 | 343 |
| 测试 Test | 简繁 Han | 184 | 184 | 184 | 159 | 1.5 | 343 | 343 |

「音轨」「中点」「整段」都只看第一条。秒数是首条中点正确时，返回区间长度的中位数。最后两列是分别对改字和隐藏来源两组反例返回空结果的题数，每组的分母和原题相同。

- **需要原话时**，简繁通查在 343 句测试题中命中 184 句，原文模式命中 134 句。多找到 50 句，保留原先的全部命中，293 题结果同为命中或同为未命中。中点命中率提升 14.58 个百分点，按音轨重采样的 95% 区间为 10.43 至 19.06 个百分点。两种方式命中的区间均完整落在目标录音里。两组反例各 343 题均返回空。
- **只记得大意时**，先用关键词缩小范围。测试集首条中点命中 326 次，另有 16 次指向其他音轨，1 次指向同一音轨的错误位置。换掉一个字，343 次仍然有候选。关键词命中需要回听确认。
- **没有命中时**，可能是转写漏字、断句或与笔记写法不同。简繁通查仍有 159 句没找到，不能据此判断录音里没说过。

All counts refer to the first result except the two negative controls, which count empty lists. The median length is measured on first hits whose midpoint lands inside the correct recording. On validation, Han conversion gained 29 hits with no losses, a 19.73 percentage point gain [13.51, 26.03]. On test, it gained 50 with no losses and 293 ties, a **14.58 percentage point** gain [10.43, 19.06]. Both intervals use paired resampling of whole tracks. All 184 first hits with Han conversion fell entirely inside the target recording. Neither quotation mode returned any matches on either test control. Keyword retrieval placed 326 midpoints correctly but still proposed a candidate for all 343 edited phrases. Use it to explore the audio, then listen before quoting.

## 离线复测 · Reproduce locally

Save the two files above under `work/fleurs-zh` without renaming. Prepare the [multilingual Small model](https://huggingface.co/Systran/faster-whisper-small/tree/536b0662742c02347bc0e980a01041f333bce120) under `work/whisper-small`. The [speech setup](enrich.md) describes local weights. The program uses the CPU with int8 computation, four threads, language `zh`, VAD and word timestamps. Use `--check-data` in place of `--model` to check the data without running speech recognition. After installation and data preparation both modes work offline.

从项目根目录运行下列命令。将表格中的两个文件按原名放在 `work/fleurs-zh`。Small 模型放在 `work/whisper-small`，包含配置、权重、词表与分词文件。程序使用本机 CPU 转写，语种指定为中文，开启语音活动检测和逐词时间。每份报告指定新文件名，输入文件、问题、音轨与本地路径均不会写入报告。

~~~sh
python -m pip install ".[asr]" pyarrow==26.0.1 opencc==1.4.2
python -m benchmarks.mandarin_timeline --data work/fleurs-zh --split validation --check-data
python -m benchmarks.mandarin_timeline --data work/fleurs-zh --split test --check-data
python -m benchmarks.mandarin_timeline --data work/fleurs-zh --split validation --model work/whisper-small --output work/mandarin-validation.json
python -m benchmarks.mandarin_timeline --data work/fleurs-zh --split test --model work/whisper-small --output work/mandarin-test.json
~~~

The recordings are read speech with artificial gaps. The recording boundaries give no independent word-level alignment. Spelling errors, different word choices and background conversations in a real meeting will affect results. A phrase can appear in a warning or a correction. Replay the recording before using a quote to justify action.

朗读语音和人为插入的静音，不能代表多人抢话、口音变化和噪声较大的会议。转写可能漏字，简繁转换也可能混淆不同含义。使用前请回听原件。
