#!/bin/bash
# Pekerja serverless Remix (RunPod) — OpenJutsu (MiniMax H3) di ComfyUI.
# Image: runpod/pytorch:2.8.0-py3.11-cuda12.8.1-cudnn-devel-ubuntu22.04, tanpa loker (model diunduh saat menyala).
# Dijalankan lewat dockerArgs: bash -c 'echo $BOOT | base64 -d > /boot.sh && bash /boot.sh'
# Env: BOOT (skrip ini), HANDLER (handler.py base64), HF_TOKEN (opsional).
set -e
T0=$(date +%s); t() { echo $(( $(date +%s)-T0 )); }
echo "[boot] mulai $(date)"; nvidia-smi --query-gpu=name,memory.total --format=csv,noheader || true
cd /root
echo "$HANDLER" | base64 -d > /root/handler.py

# --- ComfyUI + plugin (versi dikunci = yang sudah dites 1 Des 2026) ---
if [ ! -d /root/ComfyUI ]; then
  git clone -q https://github.com/comfyanonymous/ComfyUI.git && cd ComfyUI && git checkout -q a277b5bf213e8a44fa34817b7770b54f86ef4cea && cd ..
  pip install -q -r ComfyUI/requirements.txt runpod requests "huggingface_hub[hf_transfer]"
  cd ComfyUI/custom_nodes
  while read -r REPO SHA; do
    D=$(basename "$REPO"); git clone -q "https://github.com/$REPO.git" "$D" && (cd "$D" && git checkout -q "$SHA")
    [ -f "$D/requirements.txt" ] && pip install -q -r "$D/requirements.txt"
  done <<'NODES'
Kosinkadink/ComfyUI-VideoHelperSuite 775ae691ecbab6a6d09a2c186f95d130cf8a10d3
kijai/ComfyUI-KJNodes 3775437db9f8ab0cca54d1afc79d589a9a27feb7
D3voz/comfyui-h3-oneclick-swap e44a56e92920000e675d14be484aea0d7498d63e
ethanfel/ComfyUI-MiniMaxH3-Context-Loop 43afeffcc570beb5f7382593e79e4b211c7e02f6
Adudeguyman/ComfyUI-Fantastic-MiniMaxH3-PromptBuilder 22e719fe89336c628383363182a4da3cb58d4f9b
NODES
  cd /root
  curl -sfL -o /root/simple.api.json https://raw.githubusercontent.com/D3voz/openjutsu/7fe118bb5a61fcfac0148e1bfea3dd29884dbf26/workflows/simple.api.json
fi
echo "[boot] pasang selesai $(t) dtk"

# --- Model (versi penuh, yang hasilnya disetujui ) ---
export HF_HOME=/root/hf
cd /root/ComfyUI
dl() { python3 -c "
from huggingface_hub import hf_hub_download as d; import os
p=d('$1','$2'); os.makedirs('models/$3',exist_ok=True); t='models/$3/'+os.path.basename('$2')
os.path.lexists(t) or os.symlink(p,t)"; }
P=()
dl Comfy-Org/MiniMax-H3 diffusion_models/minimax_h3_ref2va_int8_convrot.safetensors diffusion_models & P+=($!)
dl Comfy-Org/MiniMax-H3 text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors text_encoders & P+=($!)
dl ZhengmingYu/DMAD minimax_h3/dmad_minimax_h3_4step_full_critic_comfyui.safetensors loras & P+=($!)
dl Comfy-Org/Qwen3-VL text_encoders/qwen3vl_8b_int8_convrot.safetensors text_encoders & P+=($!)
dl Comfy-Org/MiniMax-H3 vae/minimax_h3_video_vae_int8_convrot.safetensors vae & P+=($!)
dl Comfy-Org/MiniMax-H3 vae/minimax_h3_audio_vae_fp32.safetensors vae & P+=($!)
dl Comfy-Org/sam3.1 checkpoints/sam3.1_multiplex_fp16.safetensors checkpoints & P+=($!)
for p in "${P[@]}"; do wait "$p"; done
echo "[boot] model siap $(t) dtk"

python3 main.py --listen 127.0.0.1 --port 8188 > /root/comfy.log 2>&1 &
until curl -s -o /dev/null http://127.0.0.1:8188/system_stats; do sleep 2; done
echo "[boot] ComfyUI nyala $(t) dtk"
export BOOT_SECONDS=$(t)
exec python3 -u /root/handler.py
