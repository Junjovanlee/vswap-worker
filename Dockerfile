# Paket pekerja Remix: ComfyUI + plugin OpenJutsu sudah terpasang (versi dikunci = yang dites 1 Des 2026).
# Model (±75 GB) tetap diunduh saat GPU menyala (start.sh), supaya paket kecil & tanpa biaya loker.
FROM runpod/pytorch:2.8.0-py3.11-cuda12.8.1-cudnn-devel-ubuntu22.04

ENV PYTHONUNBUFFERED=1 HF_HOME=/root/hf HF_HUB_ENABLE_HF_TRANSFER=1 PIP_NO_CACHE_DIR=1
WORKDIR /root

RUN git clone -q https://github.com/comfyanonymous/ComfyUI.git \
 && cd ComfyUI && git checkout -q a277b5bf213e8a44fa34817b7770b54f86ef4cea \
 && pip install -q -r requirements.txt runpod requests "huggingface_hub[hf_transfer]"

RUN cd /root/ComfyUI/custom_nodes \
 && set -e; for spec in \
      "Kosinkadink/ComfyUI-VideoHelperSuite 775ae691ecbab6a6d09a2c186f95d130cf8a10d3" \
      "kijai/ComfyUI-KJNodes 3775437db9f8ab0cca54d1afc79d589a9a27feb7" \
      "D3voz/comfyui-h3-oneclick-swap e44a56e92920000e675d14be484aea0d7498d63e" \
      "ethanfel/ComfyUI-MiniMaxH3-Context-Loop 43afeffcc570beb5f7382593e79e4b211c7e02f6" \
      "Adudeguyman/ComfyUI-Fantastic-MiniMaxH3-PromptBuilder 22e719fe89336c628383363182a4da3cb58d4f9b"; do \
      set -- $spec; d=$(basename "$1"); git clone -q "https://github.com/$1.git" "$d"; (cd "$d" && git checkout -q "$2"); \
      if [ -f "$d/requirements.txt" ]; then pip install -q -r "$d/requirements.txt"; fi; \
    done

RUN curl -sfL -o /root/simple.api.json https://raw.githubusercontent.com/D3voz/openjutsu/7fe118bb5a61fcfac0148e1bfea3dd29884dbf26/workflows/simple.api.json \
 && curl -sfL -o /root/advanced.api.json https://raw.githubusercontent.com/D3voz/openjutsu/7fe118bb5a61fcfac0148e1bfea3dd29884dbf26/workflows/advanced.api.json

COPY handler.py start.sh /root/
RUN chmod +x /root/start.sh
CMD ["/root/start.sh"]
