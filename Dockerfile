# Backend image for Hugging Face Spaces (Docker SDK, free CPU: 2 vCPU / 16 GB RAM). Not built here (no Docker daemon
# in the build workspace) - first build happens on the Space. Secrets GEMINI_API_KEY / GROQ_API_KEY come from Space settings.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
RUN useradd -m -u 1000 user
WORKDIR /home/user/app
COPY requirements.txt .
RUN pip install --no-cache-dir torch==2.16.0 --index-url https://download.pytorch.org/whl/cpu && \
    pip install --no-cache-dir -r requirements.txt
COPY --chown=user . .
USER user
ENV HOME=/home/user PM_DATA=/home/user/app/data HF_HOME=/home/user/.cache/huggingface
# fetch model weights at build time so the first upload is not slowed by downloads
RUN python -c "from transformers import RTDetrForObjectDetection, AutoImageProcessor as P; m='PekingU/rtdetr_r50vd'; P.from_pretrained(m); RTDetrForObjectDetection.from_pretrained(m)" && \
    python -c "import open_clip; open_clip.create_model_and_transforms('ViT-B-32', pretrained='laion2b_s34b_b79k')"
EXPOSE 7860
CMD ["uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "7860"]
