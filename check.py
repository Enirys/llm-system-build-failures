import requests

token = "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"
headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
r = requests.get("https://api.github.com/rate_limit", headers=headers)
print(r.json())
