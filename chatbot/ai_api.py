import os
from pathlib import Path

import requests
from dotenv import load_dotenv

# Ključ je v .env (mapa Weintek), nikoli v kodi. V Dockerju pride prek env_file.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

API_URL = "https://api.anthropic.com/v1/messages"
MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
MAX_TOKENS = 1024

SYSTEM_PROMPT = (
    "Si pomočnik za upravljanje baterijskih hranilnikov in porabe energije v ThingsBoardu. "
    "Odgovarjaj v slovenščini, kratko in jasno. Za odgovor uporabi podatke iz metapodatkov naprave "
    "(atributi, urnik, cene, napovedi). Če podatka ni v metapodatkih, to povej in ga ne izmišljuj."
)


def main(metadata, message):
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        print("NAPAKA: manjka ANTHROPIC_API_KEY v .env")
        return None

    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    data = {
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "system": SYSTEM_PROMPT,
        "messages": [
            {
                "role": "user",
                "content": f"Metapodatki naprave:\n{metadata}\n\nVprašanje uporabnika: {message}",
            }
        ],
    }

    response = None
    try:
        response = requests.post(API_URL, headers=headers, json=data, timeout=60)
        response.raise_for_status()

        result = response.json()
        answer = "".join(
            block.get("text", "") for block in result.get("content", []) if block.get("type") == "text"
        )

        print("REZULTAT:")
        print(answer)

        return answer

    except requests.exceptions.HTTPError:
        print("NAPAKA:")
        print(response.text if response is not None else "")
        return None

    except Exception as e:
        print("NAPAKA:")
        print(type(e).__name__, "-", str(e))
        return None
