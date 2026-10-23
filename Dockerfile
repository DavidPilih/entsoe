FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Europe/Ljubljana

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt

# Strežnik + dnevne skripte (consumption, consumption2, tb_entsoe_data_daily) v istem kontejnerju.
COPY no_mqtt_server.py client.py config.py prepare_data.py algo.py api_client.py graph.py \
     thingsboard_send_data.py consumption.py consumption2.py tb_entsoe_data_daily.py devices.json ./

RUN mkdir -p cache sun_data graph_imgs output

CMD ["python", "-u", "no_mqtt_server.py"]

# docker build -t iqfleks-urnik .
# docker run -d --restart unless-stopped --env-file .env -v iqfleks-cache:/app/cache --name iqfleks-urnik iqfleks-urnik
