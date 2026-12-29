FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp/gcompute NO_COLOR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && pip check
COPY *.py *.html ui.js ui.css ./
COPY templates/ templates/
ARG REVISION=local
ENV REVISION=$REVISION
LABEL org.opencontainers.image.revision=$REVISION
USER 10001
CMD ["python","server.py"]
