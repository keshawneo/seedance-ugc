#!/usr/bin/env python3
"""Queue partner-node jobs on the local Comfy Desktop server and download results.

The comfy.org key comes from COMFY_API_KEY or the macOS Keychain (see key()) at
run time and sent only in the request body to the local ComfyUI (127.0.0.1;
another host is refused unless COMFY_ALLOW_REMOTE=1). It is never printed or
written to disk. Standard library only.

Usage: python3 -I comfy_run.py <jobs.json> [--only id,id]
jobs.json: {"out": "<folder>", "jobs": [{"id", "kind", "model", ...}]}
kinds: image (Seedream), nb (Nano Banana), t2v, flf, ref, h3ref (MiniMax H3), h3ir, tts (ElevenLabs)
"""
import json, os, subprocess, sys, time, urllib.parse, urllib.request, uuid

BASE = os.environ.get("COMFY_URL", "http://127.0.0.1:8188")
_host = urllib.parse.urlparse(BASE).hostname or ""
if _host not in ("127.0.0.1", "localhost", "::1") and os.environ.get("COMFY_ALLOW_REMOTE") != "1":
    sys.exit(f"COMFY_URL points at {_host!r}, not this computer. The comfy.org key is only sent to a local "
             "ComfyUI; set COMFY_ALLOW_REMOTE=1 if you really mean to send it there.")
NB_SYSTEM = ("You are an image-generation engine. Always produce exactly one image that follows the "
             "prompt literally, as an ordinary unedited phone photo.")


def key():
    """comfy.org API key: COMFY_API_KEY if set, else the macOS Keychain item named by
    UGC_KEYCHAIN_SERVICE (default comfy-org-api-key). Never printed or written to disk."""
    if os.environ.get("COMFY_API_KEY"):
        return os.environ["COMFY_API_KEY"]
    service = os.environ.get("UGC_KEYCHAIN_SERVICE", "comfy-org-api-key")
    return subprocess.run(
        ["security", "find-generic-password", "-s", service, "-w"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def call(path, data=None, headers=None, raw=False):
    req = urllib.request.Request(BASE + path, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=120) as r:
        body = r.read()
    return body if raw else json.loads(body or b"{}")


def upload(path, ctype="image/png"):
    name = "ugc_" + os.path.basename(path)
    b = uuid.uuid4().hex
    with open(path, "rb") as f:
        content = f.read()
    body = (
        f"--{b}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{name}\"\r\n"
        f"Content-Type: {ctype}\r\n\r\n"
    ).encode() + content + (
        f"\r\n--{b}\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\ntrue\r\n--{b}--\r\n"
    ).encode()
    return call("/upload/image", body, {"Content-Type": f"multipart/form-data; boundary={b}"})["name"]


def graph(job, out):
    kind, g = job["kind"], {}

    def load(path, nid):
        p = path if os.path.isabs(path) else os.path.join(out, path)
        g[nid] = {"class_type": "LoadImage", "inputs": {"image": upload(p)}}
        return [nid, 0]

    prefix = "ugc/" + job["id"]
    if kind == "image":
        inp = {
            "prompt": job["prompt"], "model": job["model"],
            "model.size_preset": job.get("size", "(1.5K) 1152x2048 (9:16)"),
            "model.width": 1152, "model.height": 2048, "model.background": "opaque",
            "model.seed": job.get("seed", 42), "model.watermark": False,
        }
        for i, p in enumerate(job.get("refs", []), 1):
            inp[f"model.images.image_{i}"] = load(p, f"r{i}")
        g["1"] = {"class_type": "ByteDanceSeedreamNodeV3", "inputs": inp}
        g["2"] = {"class_type": "SaveImage", "inputs": {"images": ["1", 0], "filename_prefix": prefix}}
        return g
    if kind == "nb":
        # Nano Banana through the GeminiNanoBanana2V2 node ("Nano Banana 2.1" in the UI);
        # job["model"] picks the model inside it, e.g. "Nano Banana 2 (Gemini 3.1 Flash Image)".
        inp = {
            "prompt": job["prompt"], "model": job["model"],
            "model.aspect_ratio": job.get("aspect", "9:16"),
            "model.resolution": job.get("resolution", "2K"),
            "model.thinking_level": job.get("thinking", "HIGH"),
            "seed": job.get("seed", 42), "response_modalities": "IMAGE",
            "system_prompt": job.get("system_prompt", NB_SYSTEM),
        }
        for i, p in enumerate(job.get("refs", []), 1):
            inp[f"model.images.image_{i}"] = load(p, f"r{i}")
        g["1"] = {"class_type": "GeminiNanoBanana2V2", "inputs": inp}
        g["2"] = {"class_type": "SaveImage", "inputs": {"images": ["1", 0], "filename_prefix": prefix}}
        return g

    if kind == "h3ref":
        # MiniMax H3 Reference to Video (partner node). References are @Image1..@Image9 in order.
        inp = {
            "model": job["model"], "model.prompt": job["prompt"],
            "model.resolution": job.get("resolution", "768P"),
            "model.ratio": job.get("ratio", "9:16"),
            "model.duration": job.get("duration", 13),
            "seed": job.get("seed", 42), "watermark": False,
        }
        if job["model"] != "MiniMax H3":  # only the Max models have these
            inp["model.prompt_expansion_mode"] = job.get("expansion", "balanced")
            inp["model.reference_detail"] = job.get("reference_detail", "standard")
        for i, p in enumerate(job["refs"], 1):
            inp[f"model.reference_images.image_{i}"] = load(p, f"r{i}")
        g["1"] = {"class_type": "MinimaxHailuo03ReferenceNode", "inputs": inp}
        g["2"] = {"class_type": "SaveVideo", "inputs": {"video": ["1", 0], "filename_prefix": prefix,
                                                        "format": "auto", "codec": "auto"}}
        return g

    if kind == "h3ir":
        # MiniMax H3 Context IR: returns MiniMax's rewritten prompt, no video.
        inp = {"model": "MiniMax H3", "model.prompt": job["prompt"],
               "model.duration": job.get("duration", 13), "model.ratio": job.get("ratio", "9:16")}
        for i, p in enumerate(job["refs"], 1):
            inp[f"model.reference_images.image_{i}"] = load(p, f"r{i}")
        g["1"] = {"class_type": "MinimaxHailuo03ContextIRNode", "inputs": inp}
        g["2"] = {"class_type": "PreviewAny", "inputs": {"source": ["1", 0]}}
        return g

    if kind == "tts":
        # ElevenLabs Text to Speech partner node (billed to comfy.org credits; no ElevenLabs key).
        g["0"] = {"class_type": "ElevenLabsVoiceSelector", "inputs": {"voice": job["voice"]}}
        g["1"] = {"class_type": "ElevenLabsTextToSpeech", "inputs": {
            "voice": ["0", 0], "text": job["text"], "stability": job.get("stability", 0.5),
            "apply_text_normalization": "auto", "model": job.get("model", "eleven_v4"),
            "model.similarity_boost": job.get("similarity_boost", 0.75),
            "language_code": "en", "seed": job.get("seed", 1), "output_format": "mp3_44100_192"}}
        g["2"] = {"class_type": "SaveAudio", "inputs": {"audio": ["1", 0], "filename_prefix": prefix}}
        return g

    node = {"t2v": "ByteDance2TextToVideoNode", "flf": "ByteDance2FirstLastFrameNode",
            "ref": "ByteDance2ReferenceNodeV2"}[kind]
    inp = {
        "model": job["model"], "model.prompt": job["prompt"],
        "model.resolution": job.get("resolution", "480p"),
        "model.duration": job.get("duration", 5), "model.generate_audio": True,
        "model.output_format": "mp4", "seed": job.get("seed", 42), "watermark": False,
    }
    if kind in ("t2v", "ref"):
        inp["model.ratio"] = "9:16"
    if kind == "ref":
        inp.update({"model.task_type": "auto", "model.auto_downscale": True, "model.auto_upscale": False})
        for i, p in enumerate(job["refs"], 1):
            inp[f"model.reference_images.image_{i}"] = load(p, f"r{i}")
    for i, p in enumerate(job.get("audio_refs", []), 1):
        ap = p if os.path.isabs(p) else os.path.join(out, p)
        g[f"a{i}"] = {"class_type": "LoadAudio", "inputs": {"audio": upload(ap, "audio/flac")}}
        inp[f"model.reference_audios.audio_{i}"] = [f"a{i}", 0]
    if kind == "flf":
        inp["first_frame"] = load(job["first_frame"], "f1")
        if job.get("last_frame"):
            inp["last_frame"] = load(job["last_frame"], "f2")
    g["1"] = {"class_type": node, "inputs": inp}
    g["2"] = {"class_type": "SaveVideo", "inputs": {"video": ["1", 0], "filename_prefix": prefix,
                                                    "format": "auto", "codec": "auto"}}
    if job["model"].endswith("Draft"):
        # Keeps draft_task_id in the log; Draft to Final needs it (drafts expire in 7 days).
        g["3"] = {"class_type": "PreviewAny", "inputs": {"source": ["1", 1]}}
    return g


def run(job, out, api_key):
    payload = {"prompt": graph(job, out), "client_id": "ugc-engine",
               "extra_data": {"api_key_comfy_org": api_key}}
    try:
        res = call("/prompt", json.dumps(payload).encode(), {"Content-Type": "application/json"})
    except urllib.error.HTTPError as e:
        return {"status": "rejected_by_server", "error": e.read().decode()[:1500]}
    pid, start = res["prompt_id"], time.time()
    while time.time() - start < 1800:
        h = call("/history/" + pid)
        if pid in h:
            break
        time.sleep(5)
    else:
        return {"status": "timeout", "prompt_id": pid}
    h = h[pid]
    result = {"prompt_id": pid, "seconds": round(time.time() - start), "files": []}
    status = h.get("status", {})
    for kind, msg in status.get("messages", []):
        if kind == "execution_error":
            result["error"] = msg.get("exception_message", "")[:1500]
    result["status"] = "error" if "error" in result else status.get("status_str", "unknown")
    for node_out in h.get("outputs", {}).values():
        for v in node_out.values():
            if not isinstance(v, list):
                continue
            for f in v:
                if not (isinstance(f, dict) and "filename" in f):
                    continue
                q = urllib.parse.urlencode({k: f.get(k, "") for k in ("filename", "subfolder", "type")})
                ext = os.path.splitext(f["filename"])[1]
                dest = os.path.join(out, job["id"] + ext)
                n = 2
                while os.path.exists(dest):
                    dest = os.path.join(out, f"{job['id']}-{n}{ext}")
                    n += 1
                with open(dest, "wb") as fh:
                    fh.write(call("/view?" + q, raw=True))
                result["files"].append(dest)
        for t in node_out.get("text", []):
            result.setdefault("text", []).append(str(t)[:20000])
    return result


def main():
    spec = json.load(open(sys.argv[1]))
    out = os.path.expanduser(spec["out"])
    os.makedirs(out, exist_ok=True)
    only = None
    if "--only" in sys.argv:
        only = sys.argv[sys.argv.index("--only") + 1].split(",")
    api_key = key()
    for job in spec["jobs"]:
        if only and job["id"] not in only:
            continue
        result = run(job, out, api_key)
        record = {"job": job["id"], "model": job["model"], "at": time.strftime("%F %T"), **result}
        with open(os.path.join(out, "jobs.log.jsonl"), "a") as fh:
            fh.write(json.dumps(record) + "\n")
        print(json.dumps(record).replace(api_key, "[key]"), flush=True)


if __name__ == "__main__":
    main()
