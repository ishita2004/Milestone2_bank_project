# Built with the repository root as context so the versioned prompts/ folder is baked into the image.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 SERVICE_NAME=ai-assistant-service \
    TIKTOKEN_CACHE_DIR=/opt/tiktoken PROMPTS_DIR=/app/prompts
WORKDIR /app
COPY services/ai-assistant-service/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && python -c "import tiktoken; tiktoken.get_encoding('o200k_base')"
COPY services/ai-assistant-service/*.py ./
COPY services/ai-assistant-service/tests ./tests
COPY services/ai-assistant-service/pytest.ini ./
COPY prompts ./prompts
RUN useradd --uid 10001 --create-home appuser && mkdir -p /data && chown appuser /data && chmod -R a+r /opt/tiktoken
USER appuser
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=4s --retries=12 --start-period=15s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/health', timeout=3).status==200 else 1)"
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
