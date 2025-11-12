FROM python:3.11-slim
WORKDIR /app
RUN pip install --no-cache-dir requests==2.32.3
COPY tools/traffic_gen/load.py /app/load.py
CMD ["python", "/app/load.py"]
