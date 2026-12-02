# syntax=docker/dockerfile:1.4
# (1.4+: COPY --from a named build context, below.)
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

WORKDIR /app

COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.lock

COPY app.py vision_core.py rooms_core.py .
# config/models.json (Y17) lives outside this build context; pass the repo's
# config/ as a named one (BuildKit):
#   docker build --build-context config=config -t vision-picar-vision service/vision_analyze
COPY --from=config models.json .

EXPOSE 8080

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8080"]
