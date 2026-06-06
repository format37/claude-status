FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
RUN useradd -m -u 10001 appuser && chown -R appuser /app
USER appuser
EXPOSE 8099
# --no-access-log: the webhook path carries STATUSPAGE_SECRET; the app emits its
# own structured, secret-free line per webhook instead (spec §11/§12).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8099", "--no-access-log"]
