FROM python:3.11-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-rus \
    && rm -rf /var/lib/apt/lists/*
ENV PYTHONUNBUFFERED=1 PIP_DEFAULT_TIMEOUT=120 DATA_DIR=/app/data
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bot.py config.py group_commands.py ./
COPY parsers/ parsers/
COPY storage/ storage/
RUN mkdir -p /app/data
VOLUME ["/app/data"]
CMD ["python", "bot.py"]
