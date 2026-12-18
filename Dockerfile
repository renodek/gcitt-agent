FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN useradd --create-home --uid 1000 gcitt
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY gcitt_agent ./gcitt_agent
RUN mkdir -p /data /app/data && chown -R gcitt:gcitt /data /app/data
USER gcitt
ENV GCITT_DB_PATH=/data/gcitt.db HOME=/home/gcitt
EXPOSE 8000
CMD ["python", "-m", "gcitt_agent", "serve", "--host", "0.0.0.0", "--port", "8000"]
