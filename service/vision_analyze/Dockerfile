# syntax=docker/dockerfile:1.4
# (1.4+: COPY --from a named build context, below.)
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

WORKDIR /app

COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.lock

COPY app.py vision_core.py .
# config/models.json (Y17) and the two files shared with the brain (3.440)
# live outside this build context; pass the repo's config/ and brain/ as named
# ones (BuildKit). rooms.py and vision_text.py in this directory are symlinks
# for local runs, and a COPY of them from here would copy a broken link.
#   docker build --build-context config=config --build-context brain=brain \
#     -t vision-picar-vision service/vision_analyze
COPY --from=config models.json .
COPY --from=brain rooms.py vision_text.py .
# A broken link or a module left out stops the build here, not the first
# request.
RUN python -c "import app"

EXPOSE 8080

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8080"]
