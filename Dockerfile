FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY common.py daily_report.py fire_alert.py loop_daily.py loop_hourly.py ./

# Command is overridden per-service in docker-compose.yml
CMD ["python3", "loop_hourly.py"]
