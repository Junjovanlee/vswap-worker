"""Pekerja serverless Remix: ganti orang di video sampel dengan foto pelanggan (OpenJutsu / MiniMax H3).

Input job (RunPod):
  video_url   link unduh video sampel (R2, bertanda tangan)
  photo_url   link unduh foto pelanggan
  photo_urls  (opsional) 2–4 link foto, urut sesuai orang di template → resep OpenJutsu "advanced".
              Tidak ada / 1 foto → resep "simple" 1 orang (jalur lama, tidak berubah).
  roles       (opsional) keterangan tiap orang di video, urutan sama dengan photo_urls
  upload_url  link PUT bertanda tangan untuk menyimpan hasil (video/mp4) ke R2
  note        catatan template untuk AI penulis adegan (opsional), mis. "rokok tetap di mulut"
  lip_sync    true = mulut ikut suara/lagu; false (bawaan) = mulut diam seperti aslinya
  outfit      "video" = baju & aksesori tetap seperti video sampel (hanya wajah & rambut diganti);
              tidak ada / "foto" = cara asli resep: baju & aksesori ikut foto pelanggan
  resolution  "736p" (bawaan) / "480p"
  steps       4 (bawaan, LoRA DMAD 4 langkah)
  clip_seconds 10 (2 potongan untuk video 15 dtk; 1 potongan 15 dtk kehabisan memori)
  seed        0 = acak
Hasil: {"ok": true, "seconds": <lama proses>, "boot_seconds": <lama menyala>}
"""
import copy
import json
import os
import re
import time
import uuid

import requests
import runpod

COMFY = "http://127.0.0.1:8188"
ROOT = "/root/ComfyUI"
RECIPES = os.environ.get("RECIPE_DIR", "/root")
with open(f"{RECIPES}/simple.api.json") as f:
    BASE = json.load(f)
# Resep 2–4 orang (OpenJutsu "advanced", versi terkunci sama dengan simple). Tidak ada = hanya 1 orang.
_ADV = f"{RECIPES}/advanced.api.json"
ADVANCED = json.load(open(_ADV)) if os.path.exists(_ADV) else None
MAX_PEOPLE = 4
BOOT_SECONDS = int(os.environ.get("BOOT_SECONDS", "0"))
try:
    GPU = os.popen("nvidia-smi --query-gpu=name --format=csv,noheader").read().strip()
except Exception:  # noqa: BLE001
    GPU = ""
first_job = True

NOTE_PREFIX = "Important for this template: "

# Mulut ikut suara/lagu (lip sync). Sama dengan aplikasi resmi OpenJutsu (lib/simple.ts → dropNoLipSync):
# resep diekspor dalam mode "tanpa lip sync" — H3 mendengar suara yang DIREDAM (-100) dan wajah ditandai khusus.
# Untuk lip sync, peredam dilewati (H3 mendengar suara asli) dan node mode tanpa-lip-sync dibuang.
MUTE = re.compile(r"^Mute the (clip|reference) audio H3 hears$")
NO_LIP_SYNC = re.compile(r"^(No lip-sync in the prompt|SAM: faces|SAM 3\.1 track faces|Faces \(shown on the mannequins?\))$")


def drop_no_lip_sync(w):
    through = {}
    for i, node in w.items():
        title = node.get("_meta", {}).get("title", "")
        if MUTE.match(title):
            through[i] = node["inputs"].get("audio")
        elif NO_LIP_SYNC.match(title):
            through[i] = None
    if not any(v is not None for v in through.values()):
        raise RuntimeError("resep: node peredam suara (Mute the … audio H3 hears) tidak ditemukan")
    for i in through:
        del w[i]
    for i, node in w.items():
        for name, v in list(node["inputs"].items()):
            if not is_link(v) or v[0] not in through:
                continue
            if through[v[0]] is not None:
                node["inputs"][name] = through[v[0]]
            elif name in ("no_lip_sync", "faces", "face_size"):
                del node["inputs"][name]
            else:
                raise RuntimeError(f"resep: node {i}.{name} masih tersambung ke node lip-sync yang dibuang ({v[0]})")


# Baju & aksesori tetap seperti video (Admin → Remix → "Tetap seperti video"). Resep OpenJutsu menulis di banyak
# tempat bahwa baju diambil dari foto; kalimat-kalimat itu diganti di perintah tiap potongan supaya tidak ada perintah
# yang bertentangan (penyebab baju berganti di tengah video). Teks asal: comfyui-h3-oneclick-swap build_prompt (e44a56e).
KEEP_OUTFIT = [
    (r"Their face, hair, body and clothing all come from <Picture (\d)>\.",
     r"Their face and hair come from <Picture \1>; their clothing and accessories stay exactly as worn in <Video 1>."),
    (r"The grey figures supply movement only; faces, hair, skin and clothing come from the pictures\.",
     "The grey figures supply movement only; faces, hair and skin come from the pictures, while every replaced person keeps the clothing and accessories worn in the original <Video 1>."),
    (r"Identities and complete outfits come from the pictures\. ",
     "Identities come from the pictures; clothing and accessories stay as in the original <Video 1>. "),
    (r"hair, skin tone and complete outfit remain consistent",
     "hair and skin tone remain consistent, the clothing stays as in <Video 1>,"),
    (r"the replaced people's identities and outfits change;",
     "the replaced people's identities change while their clothing and accessories stay the same;"),
    (r"Their outfits replace the original clothing completely; no face, hair, skin, costume, fabric pattern or accessory of (.+?) remains\.",
     r"They keep exactly the clothing and accessories that \1 wears in <Video 1>; no face, hair or skin of \1 remains."),
]
# Deskripsi foto tanpa baju/aksesori (bawaan resep menyebut pakaian lengkap dari foto).
DESCRIBE_FACE_ONLY = ("Describe the person in this picture for a casting sheet, in one sentence of about 30 words: apparent age and gender, "
                      "hair, facial hair, skin tone and build. Do not mention clothing, glasses, jewellery or other accessories. No preamble, no background.")


def keep_video_outfit(w, fill, describers):
    """Sisipkan pengganti kalimat baju setelah node pengisi perintah (fill); semua yang membaca [fill, 0] dialihkan."""
    for d in describers:
        w[d]["inputs"]["prompt"] = DESCRIBE_FACE_ONLY
    src = [fill, 0]
    made = []
    for pattern, repl in KEEP_OUTFIT:
        k = str(max(int(x) for x in w if x.isdigit()) + 1)
        w[k] = {"class_type": "RegexReplace", "inputs": {"string": src, "regex_pattern": pattern, "replace": repl, "case_insensitive": False},
                "_meta": {"title": "Baju tetap seperti video"}}
        made.append(k)
        src = [k, 0]
    for i, node in w.items():
        if i in made:
            continue
        for name, v in node["inputs"].items():
            if is_link(v) and v[0] == fill and v[1] == 0:
                node["inputs"][name] = src
    return src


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
    w["68"]["inputs"]["value"] = True
    prompt_src = keep_video_outfit(w, "45", ["4"]) if inp.get("outfit") == "video" else ["45", 0]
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
            "inputs": {"string_a": prompt_src, "string_b": text, "delimiter": "\n"},
            "_meta": {"title": "Catatan template (perintah video)"},
        }
        w["30"]["inputs"]["prompt"] = ["98", 0]
        w["46"]["inputs"]["source"] = ["98", 0]
    if inp.get("lip_sync"):
        drop_no_lip_sync(w)
    return w


def node_by_title(w, title):
    ids = [k for k, n in w.items() if n.get("_meta", {}).get("title") == title]
    if len(ids) != 1:
        raise RuntimeError(f'resep: node "{title}" harus tepat 1, ketemu {len(ids)}')
    return ids[0]


def is_link(v):
    return isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and isinstance(v[1], int)


def ordinal(i, count):
    # Nama bawaan untuk orang tanpa keterangan (sama dengan aplikasi resmi OpenJutsu, lib/advanced.ts).
    return "the main person" if count == 1 else f"the person with the {['', 'second ', 'third ', 'fourth '][i]}most screen time"


def build_advanced(inp, video_name, photo_names, roles):
    """Resep OpenJutsu "advanced" untuk 2–4 orang: tiap foto dipasangkan ke satu orang (peran) di video; orang lain
    tidak diubah. Pemangkasan foto yang tidak dipakai mengikuti lib/advanced.ts resmi (pruneAdvanced).
    Kembalikan (workflow, id node pratinjau perintah video)."""
    if ADVANCED is None:
        raise RuntimeError("resep advanced tidak ada di paket pekerja")
    w = copy.deepcopy(ADVANCED)
    n = len(photo_names)
    available = sum(1 for node in w.values() if node["class_type"] == "LoadImage" and re.fullmatch(r"Picture \d", node.get("_meta", {}).get("title", "")))
    if not 2 <= n <= available:
        raise RuntimeError(f"resep advanced butuh 2–{available} foto, dapat {n}")
    removed = set()
    for k in range(n + 1, available + 1):
        load = node_by_title(w, f"Picture {k}")
        shrink = [i for i, node in w.items() if node["class_type"] == "ImageScaleToMaxDimension" and is_link(node["inputs"].get("image")) and node["inputs"]["image"][0] == load]
        removed.update([load, node_by_title(w, f"Describe picture {k}"), *shrink])
    for i in removed:
        del w[i]
    for i, node in w.items():
        for name, v in list(node["inputs"].items()):
            if is_link(v) and v[0] in removed:
                if re.match(r"picture_\d", name) or name.startswith("ref_images."):
                    del node["inputs"][name]
                else:
                    raise RuntimeError(f"resep: node {i}.{name} masih tersambung ke node yang dibuang ({v[0]})")
    # Model sama dengan resep 1 orang (versi penuh + LoRA DMAD 4 langkah).
    w[node_by_title(w, "H3 Diffusion Model")]["inputs"]["unet_name"] = "minimax_h3_ref2va_int8_convrot.safetensors"
    w[node_by_title(w, "DMAD LoRA")]["inputs"]["lora_name"] = "dmad_minimax_h3_4step_full_critic_comfyui.safetensors"
    w[node_by_title(w, "H3 Text Encoder")]["inputs"]["clip_name"] = "qwen3vl_32b_minimax_h3_int8_convrot.safetensors"
    plan = w[node_by_title(w, "Swap Plan (roles, seed, size)")]["inputs"]
    plan["steps"] = int(inp.get("steps") or 4)
    plan["clip_seconds"] = int(inp.get("clip_seconds") or 10)
    plan["resolution"] = inp.get("resolution") or "736p"
    plan["seed"] = int(inp.get("seed") or 0)
    peran = [" ".join(str(r or "").split()) for r in list(roles or [])[:n]]
    peran += [""] * (n - len(peran))
    plan["roles"] = "\n".join(r or ordinal(i, n) for i, r in enumerate(peran)) if any(peran) else ""
    for k, name in enumerate(photo_names, 1):
        w[node_by_title(w, f"Picture {k}")]["inputs"]["image"] = name
    w[node_by_title(w, "Source video (people get replaced)")]["inputs"]["video"] = video_name
    w[node_by_title(w, "No lip-sync in the prompt")]["inputs"]["value"] = True
    preview = node_by_title(w, "Swap: clip prompt (what H3 gets)")
    fill = node_by_title(w, "Swap: insert shot list into prompt")
    if inp.get("outfit") == "video":
        prompt_src = keep_video_outfit(w, fill, [node_by_title(w, f"Describe picture {k}") for k in range(1, n + 1)])
    else:
        prompt_src = [fill, 0]
    note = (inp.get("note") or "").strip()[:600]
    if note:
        text = NOTE_PREFIX + note
        writer = node_by_title(w, "Write this clip's shot list (Qwen3-VL)")
        cond = node_by_title(w, "Swap: reference conditioning")
        top = max(int(k) for k in w if k.isdigit())
        a, b = str(top + 1), str(top + 2)
        # 1) Ke AI penulis adegan. 2) Langsung ke perintah video (sama dengan resep 1 orang).
        w[a] = {"class_type": "StringConcatenate", "inputs": {"string_a": w[writer]["inputs"]["prompt"], "string_b": text + " Mention this clearly in every shot.", "delimiter": "\n\n"},
                "_meta": {"title": "Catatan template (penulis adegan)"}}
        w[writer]["inputs"]["prompt"] = [a, 0]
        w[b] = {"class_type": "StringConcatenate", "inputs": {"string_a": prompt_src, "string_b": text, "delimiter": "\n"}, "_meta": {"title": "Catatan template (perintah video)"}}
        w[cond]["inputs"]["prompt"] = [b, 0]
        w[preview]["inputs"]["source"] = [b, 0]
    if inp.get("lip_sync"):
        drop_no_lip_sync(w)
    # Data penelusuran (hanya dibaca, tidak mengubah hasil): siapa dikenali sebagai siapa, apa yang dilihat AI, area yang diganti.
    top = max(int(k) for k in w if k.isdigit())
    who = str(top + 1)
    w[who] = {"class_type": "PreviewAny", "inputs": {"source": [node_by_title(w, "Who is in the video"), 0]}, "_meta": {"title": "Penelusuran: siapa di video"}}
    debug = {"labels": node_by_title(w, "Track labels"), "who": who,
             "qwen_saw": node_by_title(w, "Who is each track (what Qwen saw)"), "mask": node_by_title(w, "Mask preview (white = regenerated)")}
    return w, preview, debug


def texts_of(h, node, limit=4000):
    out = []
    for v in (h.get("outputs", {}).get(node) or {}).values():
        if isinstance(v, list):
            out += [x[:limit] for x in v if isinstance(x, str)]
    return out[:6]


def images_of(h, node, n=6, side=512):
    """Gambar pratinjau kecil (base64 JPEG) dari node PreviewImage — untuk penelusuran saja."""
    import base64
    import io
    from PIL import Image
    hasil = []
    for img in ((h.get("outputs", {}).get(node) or {}).get("images") or [])[:n]:
        try:
            path = os.path.join(ROOT, img.get("type") or "temp", img.get("subfolder") or "", img["filename"])
            im = Image.open(path).convert("RGB")
            im.thumbnail((side, side))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=70)
            hasil.append(base64.b64encode(buf.getvalue()).decode())
        except Exception:  # noqa: BLE001
            continue
    return hasil


def debug_of(h, nodes):
    """Tidak pernah menggagalkan pekerjaan: tiap bagian dicoba sendiri-sendiri."""
    hasil = {}
    for kunci, ambil in (("track_labels", lambda: texts_of(h, nodes["labels"])), ("who_in_video", lambda: texts_of(h, nodes["who"])),
                         ("qwen_saw", lambda: images_of(h, nodes["qwen_saw"], n=4)), ("mask", lambda: images_of(h, nodes["mask"], n=6))):
        try:
            hasil[kunci] = ambil()
        except Exception as e:  # noqa: BLE001
            hasil[kunci + "_error"] = str(e)[:200]
    return hasil


def prompts_of(h, node="46"):
    """Teks perintah video tiap potongan (dari node pratinjau; 46 = resep 1 orang) — untuk memeriksa hasil."""
    out = []
    for v in (h.get("outputs", {}).get(node) or {}).values():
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
    urls = inp.get("photo_urls") if isinstance(inp.get("photo_urls"), list) else []
    multi = len(urls) >= 2
    if len(urls) > MAX_PEOPLE:
        return {"error": f"maksimal {MAX_PEOPLE} foto"}
    tag = uuid.uuid4().hex[:10]
    video_name, photo_name = f"remix_{tag}.mp4", f"remix_{tag}.jpg"
    video_path, photo_path = f"{ROOT}/input/{video_name}", f"{ROOT}/input/{photo_name}"
    # 2–4 orang: satu file per foto (urutan = urutan orang di template).
    multi_names = [f"remix_{tag}_{i + 1}.jpg" for i in range(len(urls))] if multi else []
    multi_paths = [f"{ROOT}/input/{n}" for n in multi_names]
    preview_node = "46"
    debug_nodes = None
    t0 = time.time()
    try:
        download(inp["video_url"], video_path)
        if multi:
            for url, path in zip(urls, multi_paths):
                download(url, path)
            workflow, preview_node, debug_nodes = build_advanced(inp, video_name, multi_names, inp.get("roles"))
        else:
            download(inp["photo_url"], photo_path)
            workflow = build(inp, video_name, photo_name)
        r = requests.post(f"{COMFY}/prompt", json={"prompt": workflow, "client_id": tag}, timeout=60)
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
        result = {"ok": True, "seconds": int(time.time() - t0), "boot_seconds": BOOT_SECONDS if first_job else 0, "gpu": GPU,
                  "prompts": prompts_of(h, preview_node), "people": len(urls) if multi else 1}
        if debug_nodes:
            result["debug"] = debug_of(h, debug_nodes)
        first_job = False
        cleanup([video_path, photo_path, out, *multi_paths])
        return result
    except Exception as e:  # noqa: BLE001
        cleanup([video_path, photo_path, *multi_paths])
        return {"error": str(e)[:1000]}


runpod.serverless.start({"handler": handler})
