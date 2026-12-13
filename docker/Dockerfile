# FinSight API + Streamlit app (one image, two services in docker-compose.yml, profile "app").
#
# - CPU PyTorch: the CUDA build would make the image about 6 GB. Embeddings and the reranker run on CPU here; the
#   LLM still runs on the host GPU through Ollama (OLLAMA_HOST=http://host.docker.internal:11434).
# - Only code goes into the image. data/, models/ and the Hugging Face model cache are mounted at run time, so no
#   PDFs, NSE files, trained models or secrets are baked in (.env is passed by compose, never copied).
# - Dependencies are the exact versions of the tested .venv (scripts/docker_requirements.py).
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    HF_HOME=/hf \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    UV_NO_CACHE=1

RUN pip install --no-cache-dir uv==0.12.9 \
 && useradd -m -u 1000 finsight

WORKDIR /app
COPY docker/requirements.txt /tmp/requirements.txt
RUN uv pip install --system torch==2.11.0+cpu -r /tmp/requirements.txt \
        --extra-index-url https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match \
 && rm /tmp/requirements.txt

COPY --chown=finsight pyproject.toml ./
COPY --chown=finsight config config
COPY --chown=finsight sql sql
COPY --chown=finsight finsight finsight
COPY --chown=finsight app app
COPY --chown=finsight web web

USER finsight
EXPOSE 8000 8501
CMD ["uvicorn", "finsight.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
