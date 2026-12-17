"""SESSION_STRING olish. FAQAT o'z kompyuteringizda bir marta ishga tushiring."""
from telethon.sync import TelegramClient
from telethon.sessions import StringSession

api_id = int(input("API_ID: "))
api_hash = input("API_HASH: ").strip()

with TelegramClient(StringSession(), api_id, api_hash) as client:
    print("\nSESSION_STRING (hech kimga bermang!):\n")
    print(client.session.save())
