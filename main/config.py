import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    api_id: int
    api_hash: str
    session_string: str
    bot_token: str
    target_channel: str
    admin_ids: frozenset
    data_dir: str


def load_config() -> Config:
    load_dotenv()
    names = ["API_ID", "API_HASH", "SESSION_STRING", "BOT_TOKEN",
             "TARGET_CHANNEL", "ADMIN_IDS"]
    values = {n: os.environ.get(n, "").strip() for n in names}
    missing = [n for n, v in values.items() if not v]
    if missing:
        raise SystemExit("Muhit o'zgaruvchilari yetishmayapti: " + ", ".join(missing))
    try:
        api_id = int(values["API_ID"])
        admins = frozenset(int(x) for x in values["ADMIN_IDS"].split(",") if x.strip())
    except ValueError:
        raise SystemExit("API_ID va ADMIN_IDS faqat raqamlardan iborat bo'lishi kerak")
    return Config(api_id, values["API_HASH"], values["SESSION_STRING"],
                  values["BOT_TOKEN"], values["TARGET_CHANNEL"], admins,
                  os.environ.get("DATA_DIR", "data").strip() or "data")
