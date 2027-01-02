# Conversations over Gufo's item events

Tested on 1 January 2027 on a Framework Desktop with a Ryzen AI Max+ 395
(gfx1151) and 128 GB, with both decoders. Gufo was main at 32bb4fd5 plus the
conversation items of [#2771](https://github.com/gufo-org/gufo/issues/2771),
without any patch from here. All speech and pictures are synthetic.

[run.py](run.py) sends pictures, messages and tool results while audio runs in
40 ms packets at real time. For each accepted item it checks that one
`conversation.item.consumed` arrives after its `conversation.item.created`
and never right after the `response.created` of its step. Messages must come
in the order of acceptance. Only a tool result may pass them. All 19 cases
met this on both decoders. It says nothing about the quality of an answer.

```bash
bash bench/items/serve.sh ./result/bin/gufo "$weights" Q4_K_M out --wav out/pcm
python3 bench/items/latency.py out/Q4_K_M-server.log out/Q4_K_M.jsonl
```

This needs Python 3.11+ with `websockets` and Pillow, eSpeak NG and FFmpeg.
Use `--cases` to select some.

## What happened

| Case | Q4_K_M | Q8_0 |
| --- | --- | --- |
| Spoken question | Paris | Paris |
| Weather call, then “two plus two” while it runs, result after 6.3 s | four, then snow | four, then snow |
| Cancel while counting, application message, spoken question about it | 42 matches | 42 matches |
| Cancel while counting, typed “two plus two” 0.2 s later | fourteen, then four | four |
| 1080p desktop at low detail, read a small number (7284) | 973, wrong | 2024, wrong |
| The same at high detail (6 slices) | 7284 | 7284 |
| Typed question and high-detail picture in one message | 7284 | 7284 |
| Weather result while three pictures and an application message wait | Told the weather, then the job result | Told the weather, never the job result, and called the tool again |
| “The background job finished” in a session with tools | Said so at once | Said so at once |
| The same without tools, asked later | 42 matches | 42 matches |
| Three pictures, a message and an application message at once, in silence | One event each over four steps | One event each over four steps |
| WebP, broken file, web link, 2,049 bytes of text | Refused | Refused |

After a cancel the model only listens for one step. The provider first let it
read a waiting message in that step. Both decoders then ignored the typed
question and went on counting, in two runs each. Now messages wait for the
next step, and both answer. Without a new question both resume the count after
a cancel. Without tools, both also start to talk about fear after a few
seconds of digital silence, with or without an item (`--cases quiet`).

## Step times

The same microphone and 1080p frames as in [VIDEO.md](../VIDEO.md), 16 steps
and one run each. The right column is the mean recorded there with v0.2.1.

| Decoder | Pictures | Mean step ms | Max ms | Steps over 1 s | v0.2.1 mean ms |
| --- | --- | ---: | ---: | ---: | ---: |
| Q4_K_M | None | 301 | 481 | 0 | 325 |
| Q4_K_M | Low, every second | 491 | 696 | 0 | 486 |
| Q4_K_M | High, every 4 s | 626 | 1652 | 4 | 614 |
| Q4_K_M | High, every second | 1619 | 1796 | 16 | 1663 |
| Q8_0 | None | 358 | 540 | 0 | 368 |
| Q8_0 | Low, every second | 525 | 733 | 0 | 527 |
| Q8_0 | High, every 4 s | 614 | 1603 | 4 | 680 |
| Q8_0 | High, every second | 1542 | 1709 | 16 | 1561 |

These are single runs, so small differences mean nothing. This counts steps
that take more than a second. VIDEO.md counts steps that end more than a
second after their audio, which also includes those waiting behind a slow one.

Reports: [Q4_K_M](results/Q4_K_M.jsonl), [Q8_0](results/Q8_0.jsonl). The
step lines of the server logs are next to them for `latency.py`.
