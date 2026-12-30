# How much time does the Gufo socket add?

On Strix Halo over loopback, the median time outside the native unit
timer was **1.63 ms on Q4_K_M and 1.51 ms on Q8_0** when the previous
unit had finished. The [moving desktop sweep](VIDEO.md#reproduce-the-moving-desktop-comparison)
sent 20 ms microphone packets in real time. Each decoder ran nine
16-second cases once with a six-slice ceiling, including audio alone.

Cells show median / p95 in milliseconds, followed by the number of units.

| Interval | Q4_K_M | Q8_0 |
| --- | ---: | ---: |
| Completion beyond native time, no backlog | 1.63 / 2.36 (62) | 1.51 / 2.18 (67) |
| PCM arrival beyond native time, no backlog | 1.26 / 1.96 (36) | 1.14 / 2.00 (44) |
| Processed receipt to first text | 0.19 / 0.33 (101) | 0.19 / 0.30 (104) |
| PCM arrival to response end | 0.53 / 0.96 (104) | 0.52 / 0.97 (107) |
| Native time remaining after the early timer on speaking units | 232.56 / 307.52 (104) | 233.04 / 261.91 (107) |

Start at the last packet sent for that second. Finish at `response.done`
or the processed receipt for a silent step. Subtract the final
`[mcpmo-unit]` duration from the server log. The processed receipt can
precede speech synthesis, so using its timer would charge the remaining
native work to the socket. For the first two rows, exclude units whose
predecessor was still outstanding at the last send.

The difference includes client scheduling, loopback, resampling, Gufo
and output serialization. Work overlapping capture or inference can be
hidden. The native timer can span the early text callback. These are
latency estimates for the local path. They cannot isolate Gufo CPU time,
predict remote latency or measure time to audible playback.

## Check for a backlog

For all 144 units per decoder, predict each finish by taking the later
of the last packet send and the **previous predicted finish**, then
adding the native duration. Restart at zero for each connection.
At 1080p and one picture per second, the measured lag after 16 seconds
was 11.62 s on Q4 and 10.00 s on Q8. The serial predictions came within
12.36 ms and 15.62 ms respectively. Reducing picture detail or cadence
is the first change to try on this workload.

Run [host_cost.py](host_cost.py) from the extension root with the raw
captures, WAVs and matching server logs from [VIDEO.md](VIDEO.md).
The script runs the video verifier first. Add `--fixtures /tmp/video-scenes`
to compare against the original inputs. JSON distributions include
sample count and [median, nearest-rank p95, maximum] in milliseconds.

```bash
python3 bench/host_cost.py vid4 vid4.log --order video
python3 bench/host_cost.py vid8 vid8.log --order reverse
python3 -B -m unittest discover -s bench -p 'test_host_cost.py'
```
