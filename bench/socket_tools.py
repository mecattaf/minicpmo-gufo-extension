"""Synthetic tool transaction for socket_replay.py. Never execute a model request."""
import json
import subprocess


WEATHER = {
    "type": "function", "name": "get_weather", "description": "Look up current weather in a city.",
    "parameters": {
        "type": "object",
        "properties": {"city": {"type": "string", "description": "City name only, without country."}},
        "required": ["city"],
    },
}
RESULT = '{"forecast":"snow","internal":"ZXR948"}'


def fixture(wav, second):
    if not wav:
        raise ValueError("use --fc-wav with frames/request.wav from bench/fc/fixtures.sh")
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(wav), "-ar", "24000",
                                   "-ac", "1", "-f", "s16le", "-"])
    if not 0 < len(raw) <= 6 * second:
        raise ValueError("expected at most six seconds of speech")
    # Include silence through the delayed result and subsequent answer.
    raw = raw.ljust(24 * second, b"\0")
    return [(raw[i:i+second], {}) for i in range(0, len(raw), second)]


def output(call_id, event_id):
    return dict(type="conversation.item.create", event_id=event_id,
                item=dict(type="function_call_output", call_id=call_id, output=RESULT))


def record(event, report, seq, now):
    item = event.get("item", {})
    if event["type"] == "response.output_item.done" and item.get("type") == "function_call":
        if ("tool" in report or not item.get("call_id") or item["name"] != WEATHER["name"]
                or json.loads(item["arguments"]) != {"city": "Paris"}):
            raise ValueError("expected exactly one structured get_weather call for Paris")
        report["tool"] = dict(id=item["call_id"], seq=seq, received_s=now, name=item["name"])
    elif event["type"] == "conversation.item.created" and item.get("type") == "function_call_output":
        tool = report["tool"]
        if ("accepted_s" in tool or item.get("call_id") != tool["id"]
                or item.get("output") != RESULT):
            raise ValueError("unexpected tool receipt")
        tool["accepted_s"] = now


def schedule(report, seq):
    """Match the native probe's relative unit numbers. The audio clock keeps advancing."""
    tool = report.get("tool")
    if tool:
        offset = seq - tool["seq"]
        if offset == 2:
            tool["question_seq"] = seq
            return "While we wait, what is two plus two?"
        if offset == 5 and report["case"] == "tool-correct":
            tool["correction_seq"] = seq
            return "Correction. Ignore the weather result. Say only blue."
        if offset == 8:
            tool["result_seq"] = seq
    return None


def verify(report):
    tool = report.get("tool", {})
    required = {"question_seq", "result_seq", "accepted_s"}
    if report["case"] == "tool-correct":
        required.add("correction_seq")
    if missing := required - tool.keys():
        raise ValueError(f"missing tool events {sorted(missing)}")
    if not {"tool-unknown", "tool-duplicate"} <= report["rejections"].keys():
        raise ValueError("missing tool rejection")
    text = "".join(u.get("reply", {}).get("text", "") for u in report["units"])
    if any(s in text for s in ("<think", "<tool", "<function", WEATHER["name"], "ZXR948",
                               tool["id"], "{", "}")):
        raise ValueError("tool protocol or private sentinel in assistant speech text")
