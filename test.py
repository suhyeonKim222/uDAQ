import requests

# Telegram Bot Configuration
TELEGRAM_TOKEN = "8959501415:AAGtAgNDijABpOHBl82i63BxoFDJ6FEbQOU"
TELEGRAM_CHAT_ID = "6280067309"

def send_telegram_alert(message):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID: return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": message}
    try:
        requests.post(url, json=payload, timeout=5)
    except Exception as e:
        print(f"WARNING: Failed to send Telegram alert - {e}")

