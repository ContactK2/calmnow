import requests
import json

url = "http://localhost:11434/api/generate"
payload = {
  "model": "qwen2:1.5b",
  "prompt": "Why is the sky blue?",
  "stream": False
}

try:
    response = requests.post(url, data=json.dumps(payload))
    data = response.json()
    print(data['response'])
except Exception as e:
    print(f"An error occurred: {e}")