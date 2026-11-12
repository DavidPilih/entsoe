"""Edino mesto za MQTT (povezava, pošiljanje, poslušanje)."""
import json
import os

import paho.mqtt.client as mqtt

from config import MQTT_HOST, MQTT_PORT


class Mqtt:
    def __init__(self):
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.client.username_pw_set(os.getenv("USER_MQTT"), os.getenv("PASSWORD_MQTT"))

    def connect(self):
        self.client.connect(MQTT_HOST, MQTT_PORT, 60)
        self.client.loop_start()  # paho se ob izpadu sam ponovno poveže

    def close(self):
        self.client.loop_stop()
        self.client.disconnect()

    def publish(self, topic, payload):
        info = self.client.publish(topic, json.dumps(payload, ensure_ascii=False), retain=False)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(f"MQTT objava ni uspela: {mqtt.error_string(info.rc)}")
        return payload

    def subscribe(self, topic, callback):
        """callback(topic, payload_dict) za vsako sporočilo na temi."""
        def on_message(client, userdata, message):
            callback(message.topic, json.loads(message.payload.decode("utf-8")))
        self.client.message_callback_add(topic, on_message)
        self.client.subscribe(topic)


def setpoint_payload(name, slot_ms, operation, setpoint, message=None):
    """Enaka oblika kot BHEE_simon_MQTT.py: power_setpoint[kW] = moč na števcu omrežje–objekt."""
    payload = {"success": operation is not None, "unique_id": name, "timestamp": slot_ms,
               "power_setpoint[kW]": setpoint, "operation": operation}
    if message:
        payload["message"] = message
    return payload
