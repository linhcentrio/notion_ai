import requests
import json

url = "http://127.0.0.1:7485/v1/chat/completions"
payload = {
    "model": "fable-5",
    "messages": [
        {"role": "user", "content": "Hi, please reply with a short greeting."}
    ],
    "stream": False
}

try:
    resp = requests.post(url, json=payload, timeout=30)
    print("Status:", resp.status_code)
    print("Response:", resp.text)
except Exception as e:
    print("Error:", e)
