"""Pekerja serverless Remix: ganti orang di video sampel dengan foto pelanggan (OpenJutsu / MiniMax H3).

Input job (RunPod):
  video_url   link unduh video sampel (R2, bertanda tangan)
  photo_url   link unduh foto pelanggan
  upload_url  link PUT bertanda tangan untuk menyimpan hasil (video/mp4) ke R2
  note        catatan template untuk AI penulis adegan (opsional), mis. "rokok tetap di mulut"
  lip_sync    true = mulut ikut suara/lagu; false (bawaan) = mulut diam seperti aslinya
  resolution  "736p" (bawaan) / "480p"
  steps       4 (bawaan, LoRA DMAD 4 langkah)
  clip_seconds 10 (2 potongan untuk video 15 dtk; 1 potongan 15 dtk kehabisan memori)
  seed        0 = acak
Hasil: {"ok": true, "seconds": <lama proses>, "boot_seconds": <lama menyala>}
"""
import copy
import json
import os
import time
import uuid

import requests
import runpod

COMFY = "http://127.0.0.1:8188"
ROOT = "/root/ComfyUI"
with open("/root/simple.api.json") as f:
    BASE = json.load(f)
BOOT_SECONDS = int(os.environ.get("BOOT_SECONDS", "0"))
try:
    GPU = os.popen("nvidia-smi --query-gpu=name --format=csv,noheader").read().strip()
except Exception:  # noqa: BLE001
    GPU = ""
first_job = True

NOTE_PREFIX = "Important for this template: "


def build(inp, video_name, photo_name):
    w = copy.deepcopy(BASE)
    # Model versi penuh + LoRA DMAD 4 langkah (hasil yang disetujui , 1 Des 2026).
    w["15"]["inputs"]["unet_name"] = "minimax_h3_ref2va_int8_convrot.safetensors"
    w["16"]["inputs"]["lora_name"] = "dmad_minimax_h3_4step_full_critic_comfyui.safetensors"
    w["19"]["inputs"]["clip_name"] = "qwen3vl_32b_minimax_h3_int8_convrot.safetensors"
    plan = w["11"]["inputs"]
    plan["steps"] = int(inp.get("steps") or 4)
    plan["clip_seconds"] = int(inp.get("clip_seconds") or 10)
    plan["resolution"] = inp.get("resolution") or "736p"
    plan["seed"] = int(inp.get("seed") or 0)
    w["2"]["inputs"]["image"] = photo_name
    w["5"]["inputs"]["video"] = video_name
    w["68"]["inputs"]["value"] = not bool(inp.get("lip_sync"))
    note = (inp.get("note") or "").strip()[:600]
    if note:
        text = NOTE_PREFIX + note
        # 1) Ke AI penulis adegan, supaya adegan ikut menyebutnya.
        w["99"] = {
            "class_type": "StringConcatenate",
            "inputs": {"string_a": ["43", 1], "string_b": text + " Mention this clearly in every shot.", "delimiter": "\n\n"},
            "_meta": {"title": "Catatan template (penulis adegan)"},
        }
        w["44"]["inputs"]["prompt"] = ["99", 0]
        # 2) Langsung ke perintah video tiap potongan. Penulis adegan kadang membuang benda kecil (mis. rokok)
        #    karena aturannya melarang menyebut aksesori, jadi catatan juga ditempel apa adanya di sini.
        w["98"] = {
            "class_type": "StringConcatenate",
            "inputs": {"string_a": ["45", 0], "string_b": text, "delimiter": "\n"},
            "_meta": {"title": "Catatan template (perintah video)"},
        }
        w["30"]["inputs"]["prompt"] = ["98", 0]
        w["46"]["inputs"]["source"] = ["98", 0]
    return w


def prompts_of(h):
    """Teks perintah video tiap potongan (dari node pratinjau 46) — untuk memeriksa hasil."""
    out = []
    for v in (h.get("outputs", {}).get("46") or {}).values():
        if isinstance(v, list):
            out += [x for x in v if isinstance(x, str)]
    return [x[-1500:] for x in out][:4]


def download(url, path):
    with requests.get(url, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(path, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)


def newest_output(since):
    folder = os.path.join(ROOT, "output", "h3_oneclick_swap")
    files = [os.path.join(folder, n) for n in os.listdir(folder)] if os.path.isdir(folder) else []
    files = [p for p in files if p.endswith(".mp4") and os.path.getmtime(p) >= since - 1]
    return max(files, key=os.path.getmtime) if files else None


def cleanup(paths):
    for p in paths:
        try:
            os.remove(p)
        except OSError:
            pass
    os.system(f"rm -rf {ROOT}/output/h3_chains {ROOT}/temp/*")


def handler(job):
    global first_job
    inp = job["input"]
    for k in ("video_url", "photo_url", "upload_url"):
        if not inp.get(k):
            return {"error": f"input {k} wajib"}
    tag = uuid.uuid4().hex[:10]
    video_name, photo_name = f"remix_{tag}.mp4", f"remix_{tag}.jpg"
    video_path, photo_path = f"{ROOT}/input/{video_name}", f"{ROOT}/input/{photo_name}"
    t0 = time.time()
    try:
        download(inp["video_url"], video_path)
        download(inp["photo_url"], photo_path)
        r = requests.post(f"{COMFY}/prompt", json={"prompt": build(inp, video_name, photo_name), "client_id": tag}, timeout=60)
        data = r.json()
        if data.get("node_errors"):
            raise RuntimeError(f"workflow tidak valid: {json.dumps(data['node_errors'])[:500]}")
        pid = data["prompt_id"]
        while True:
            time.sleep(5)
            h = requests.get(f"{COMFY}/history/{pid}", timeout=30).json().get(pid)
            if h and h.get("status", {}).get("completed") is not None and h["status"].get("status_str") in ("success", "error"):
                break
            runpod.serverless.progress_update(job, {"elapsed": int(time.time() - t0)})
        if h["status"]["status_str"] != "success":
            msgs = [m for m in h["status"].get("messages", []) if m[0] == "execution_error"]
            raise RuntimeError(f"gagal membuat video: {json.dumps(msgs)[:800]}")
        out = newest_output(t0)
        if not out:
            raise RuntimeError("video hasil tidak ditemukan")
        with open(out, "rb") as f:
            put = requests.put(inp["upload_url"], data=f, headers={"Content-Type": "video/mp4"}, timeout=300)
        put.raise_for_status()
        result = {"ok": True, "seconds": int(time.time() - t0), "boot_seconds": BOOT_SECONDS if first_job else 0, "gpu": GPU, "prompts": prompts_of(h)}
        first_job = False
        cleanup([video_path, photo_path, out])
        return result
    except Exception as e:  # noqa: BLE001
        cleanup([video_path, photo_path])
        return {"error": str(e)[:1000]}


runpod.serverless.start({"handler": handler})
