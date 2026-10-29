FROM python:latest
COPY requirements.txt /.
run python -m pip install -r requirements.txt
copy client_params.py client.py api_client.py no_mqtt_server.py consumption.py consumption2.py tb_entsoe_data_daily.py thingsboard_send_data.py config.py prepare_data.py devices.json graph.py algo.py ./
cmd ["python" ,"-u", "no_mqtt_server.py"]