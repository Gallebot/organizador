FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    ORGANIZADOR_DATA_DIR=/data ORGANIZADOR_HOST=0.0.0.0 ORGANIZADOR_PORT=8410
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY manage.py seed_data.py ./
EXPOSE 8410
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request as u;u.urlopen('http://127.0.0.1:8410/login',timeout=4)"
CMD ["python", "manage.py", "run"]
