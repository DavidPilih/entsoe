"""Pošiljanje setpointa za Marsigroup na MQTT (enaka oblika kot BHEE_simon_MQTT.py)."""
import json
import os

import paho.mqtt.client as mqtt

from config import MQTT_HOST, MQTT_PORT

TOPIC = "controllers/IQFleks/Entsoe/energy_prices/no_params/res/{name}"


class MarsiMqtt:
    def __init__(self, name):
        self.name = name
        self.topic = TOPIC.format(name=name)
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.client.username_pw_set(os.getenv("USER_MQTT"), os.getenv("PASSWORD_MQTT"))

    def connect(self):
        self.client.connect(MQTT_HOST, MQTT_PORT, 60)
        self.client.loop_start()  # paho se ob izpadu sam ponovno poveže

    def close(self):
        self.client.loop_stop()
        self.client.disconnect()

    def publish(self, slot_ms, operation, setpoint, message=None):
        """power_setpoint[kW] = moč na števcu omrežje–objekt (+ odjem, − oddaja, None pri idle)."""
        payload = {"success": operation is not None, "unique_id": self.name, "timestamp": slot_ms,
                   "power_setpoint[kW]": setpoint, "operation": operation}
        if message:
            payload["message"] = message
        info = self.client.publish(self.topic, json.dumps(payload, ensure_ascii=False), retain=False)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(f"MQTT objava ni uspela: {mqtt.error_string(info.rc)}")
        return payload
