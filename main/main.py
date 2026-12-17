import asyncio
import logging
import os

from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl import functions, types

from collector import Collector
from commenter import Commenter
from config import load_config
from database import Database
from handlers import Panel

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("telethon").setLevel(logging.WARNING)
log = logging.getLogger("main")


async def main():
    cfg = load_config()
    os.makedirs(cfg.data_dir, exist_ok=True)
    db = Database(os.path.join(cfg.data_dir, "analizator.db"))
    await db.open()

    user = TelegramClient(StringSession(cfg.session_string), cfg.api_id, cfg.api_hash)
    # Bot sessiyasi faylda saqlanadi: har restartda qayta login qilinmaydi
    bot = TelegramClient(os.path.join(cfg.data_dir, "bot"), cfg.api_id, cfg.api_hash)
    tasks = []
    try:
        # connect() hech qachon konsoldan raqam/kod so'ramaydi
        await user.connect()
        if not await user.is_user_authorized():
            raise SystemExit("SESSION_STRING yaroqsiz. generate_session.py bilan yangisini oling.")
        await user.get_dialogs()  # yopiq kanallarni ID orqali topish uchun

        await bot.start(bot_token=cfg.bot_token)
        await bot(functions.bots.SetBotCommandsRequest(
            scope=types.BotCommandScopeDefault(), lang_code="",
            commands=[types.BotCommand("start", "Boshlash"),
                      types.BotCommand("panel", "Admin panel"),
                      types.BotCommand("status", "Kanal holati"),
                      types.BotCommand("help", "Yordam")]))

        collector = Collector(user, db, cfg.target_channel)
        commenter = Commenter(user, db, collector)
        Panel(bot, collector, db, cfg.admin_ids, commenter).register()
        tasks = [asyncio.create_task(collector.run()), asyncio.create_task(commenter.run())]
        log.info("Miradel Analizator ishga tushdi")
        await bot.run_until_disconnected()
    finally:
        for task in tasks:
            task.cancel()
        await bot.disconnect()
        await user.disconnect()
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())
