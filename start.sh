#!/bin/bash
# Saat GPU menyala: unduh model (bila belum ada), nyalakan ComfyUI, lalu jalankan handler RunPod.
set -e
T0=$(date +%s); t() { echo $(( $(date +%s)-T0 )); }
echo "[start] $(date) $(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>/dev/null)"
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
echo "[start] model siap $(t) dtk"
python3 main.py --listen 127.0.0.1 --port 8188 > /root/comfy.log 2>&1 &
until curl -s -o /dev/null http://127.0.0.1:8188/system_stats; do sleep 2; done
echo "[start] ComfyUI nyala $(t) dtk"
export BOOT_SECONDS=$(t)
exec python3 -u /root/handler.py
