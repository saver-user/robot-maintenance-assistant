# 默认启动统一多模态工作台；本机源码运行仍只监听 127.0.0.1。
FROM python:3.12-slim
WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    WORKBENCH_HOST=0.0.0.0 \
    WORKBENCH_PORT=8765

RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 libglib2.0-0 curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt requirements-vision.txt ./
# 使用 CPU 版，避免为本地演示下载 CUDA 依赖。
RUN pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements.txt -r requirements-vision.txt

COPY pyproject.toml LICENSE THIRD_PARTY_NOTICES.md ./
COPY main.py ./
COPY src/ ./src/
COPY ui/ ./ui/
COPY frontend/ ./frontend/
COPY scripts/ ./scripts/
COPY data/knowledge/ ./data/knowledge/
COPY evals/eval_set.json ./evals/eval_set.json
COPY docs/ ./docs/
COPY .env.example ./.env
RUN mkdir -p data/workbench data/models evals/reports

EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -f http://127.0.0.1:8765/api/health || exit 1
CMD ["python", "main.py", "workbench"]
