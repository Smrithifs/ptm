"""WhatsApp alert when a lender approves. Sends through Twilio when configured.

The wording is a fixed template per language, so no model can alter an amount
or a lender's name. Every message says it is a demo.
"""
from __future__ import annotations

import os
from urllib.parse import quote

import requests

from ai import llm

TEMPLATES = {
    "en": "Udaan demo: {business}, {lender} has approved an offer of {amount}. "
          "Open Udaan to compare your offers. Nothing is taken until you accept one.",
    "hi": "Udaan डेमो: {business}, {lender} ने {amount} का ऑफ़र मंज़ूर किया है। "
          "ऑफ़र देखने के लिए Udaan खोलें। आपके स्वीकार करने तक कुछ तय नहीं होता।",
    "kn": "Udaan ಡೆಮೊ: {business}, {lender} {amount} ಆಫರ್ ಅನುಮೋದಿಸಿದೆ. "
          "ಆಫರ್‌ಗಳನ್ನು ನೋಡಲು Udaan ತೆರೆಯಿರಿ. ನೀವು ಒಪ್ಪುವವರೆಗೆ ಏನೂ ನಿಗದಿಯಾಗುವುದಿಲ್ಲ.",
    "ta": "Udaan டெமோ: {business}, {lender} {amount} சலுகையை அங்கீகரித்துள்ளது. "
          "சலுகைகளைப் பார்க்க Udaan-ஐத் திறக்கவும். நீங்கள் ஏற்கும் வரை எதுவும் உறுதியில்லை.",
}
KEYS = ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_WHATSAPP_FROM")


def message(lang: str, business: str, lender: str, amount: str) -> str:
    return TEMPLATES.get(lang, TEMPLATES["en"]).format(
        business=business, lender=lender, amount=amount)


def chat_link(phone: str, body: str) -> str:
    """Opens WhatsApp with the message typed in; a person presses send. No account needed."""
    return f"https://wa.me/91{phone}?text={quote(body)}"


def configured() -> bool:
    return all(os.getenv(k, "").strip() for k in KEYS) and not llm.demo_mode()


def send(phone: str | None, body: str) -> str:
    """Returns a plain status line; never raises, so an approval is still saved."""
    if not phone:
        return "Not sent: the merchant has not given a WhatsApp number."
    if not configured():
        return "Not sent: WhatsApp is not set up (add the Twilio keys to .env)."
    sid, token, sender = (os.getenv(k, "").strip() for k in KEYS)
    try:
        resp = requests.post(
            f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
            auth=(sid, token), timeout=20,
            data={"From": f"whatsapp:{sender}", "To": f"whatsapp:+91{phone}", "Body": body})
    except requests.RequestException as exc:
        return f"Not sent: network error ({type(exc).__name__})."
    if resp.status_code >= 400:
        return f"Not sent: Twilio returned HTTP {resp.status_code}."
    return "Handed to Twilio for WhatsApp delivery."
