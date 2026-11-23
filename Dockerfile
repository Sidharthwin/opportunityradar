FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --uid 10001 --create-home radar && mkdir /data && chown radar /data
COPY radar ./radar
COPY config ./config
COPY frontend/dist ./frontend/dist
USER radar
ENV RADAR_DB=/data/radar.sqlite3 RADAR_CONFIG=/app/config
EXPOSE 8000
CMD ["uvicorn", "radar.api:app", "--host", "0.0.0.0", "--port", "8000"]
