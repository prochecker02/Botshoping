import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()

@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_chat_id: int
    shop_name: str
    support_username: str
    bank_transfer_text: str
    currency: str

def load_config() -> Config:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("BOT_TOKEN is missing in .env")

    admin = os.getenv("ADMIN_CHAT_ID", "").strip()
    if not admin or not admin.lstrip("-").isdigit():
        raise RuntimeError("ADMIN_CHAT_ID is missing/invalid in .env")

    return Config(
        bot_token=token,
        admin_chat_id=int(admin),
        shop_name=os.getenv("SHOP_NAME", "My Shop").strip(),
        support_username=os.getenv("SUPPORT_USERNAME", "support").strip().lstrip("@"),
        bank_transfer_text=os.getenv("BANK_TRANSFER_TEXT", "Bank transfer details...").strip(),
        currency=os.getenv("CURRENCY", "USD").strip(),
    )
