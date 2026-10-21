import os
import requests

API_KEY = os.getenv("GEMINI_API_KEY")

if not API_KEY:
    API_KEY = "AQ.Ab8RN6L8BvfGvhyv-4Ko5cs683PD0ISvN2sNtUdR6KT8g2RsrA"

MODEL = "gemini-3.6-flash"


def main(metadata, message):

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{MODEL}:generateContent?key={API_KEY}"
    )

    full_prompt = f"Metadata: {metadata}\n\nSporočilo: {message}"

    data = {
        "contents": [
            {
                "parts": [
                    {
                        "text": full_prompt
                    }
                ]
            }
        ]
    }

    try:
        response = requests.post(
            url,
            json=data,
            timeout=60
        )

        response.raise_for_status()

        result = response.json()
        answer = result["candidates"][0]["content"]["parts"][0]["text"]

        print("REZULTAT:")
        print(answer)

        return answer

    except requests.exceptions.HTTPError:
        print("NAPAKA:")
        print(response.text)
        return None

    except Exception as e:
        print("NAPAKA:")
        print(type(e).__name__, "-", str(e))
        return None