"""Userbot orqali kanaldan ma'lumot olish va fon rejimida yig'ish."""
import asyncio
import json
import logging
import time

from telethon import utils
from telethon.errors import FloodWaitError
from telethon.tl import types
from telethon.tl.functions.channels import GetFullChannelRequest

from analyzer import Post, find_burst

log = logging.getLogger("collector")
INTERVAL = 300


def count_reactions(msg):
    if not msg.reactions:
        return 0
    # Pullik (Stars) reaksiyalar ER hisobiga qo'shilmaydi
    return sum(r.count for r in msg.reactions.results
               if not isinstance(r.reaction, getattr(types, "ReactionPaid", ())))


def merge(messages):
    """Albom (bir nechta rasm) bitta post sifatida hisoblanadi."""
    return Post(
        post_id=min(m.id for m in messages),
        views=max(m.views or 0 for m in messages),
        reactions=sum(count_reactions(m) for m in messages),
        forwards=max(m.forwards or 0 for m in messages),
        date=int(messages[0].date.timestamp()),
    )


def normalize(channel):
    """'@kanal', 't.me/kanal', '-100123' -> Telethon tushunadigan ko'rinish."""
    text = str(channel).strip()
    if text.lstrip("-").isdigit():
        return int(text)
    text = text.split("t.me/")[-1].strip("/@ ")
    return text


class Collector:
    def __init__(self, client, db, default_channel):
        self.client = client
        self.db = db
        self.default_channel = default_channel
        self.last_error = None
        self.last_run = None
        self.alert = None  # Panel o'rnatadi: async (entity, post, bursts)
        self._lock = asyncio.Lock()

    async def target(self):
        return normalize(await self.db.get_setting("target_channel", self.default_channel))

    async def entity(self, channel):
        entity = await self.client.get_entity(channel)
        if not isinstance(entity, types.Channel):
            raise ValueError("Bu kanal emas")
        return entity

    async def subscribers(self, entity):
        try:
            full = await self.client(GetFullChannelRequest(entity))
            return full.full_chat.participants_count
        except FloodWaitError:
            raise
        except Exception as e:
            log.warning("Obunachilar soni olinmadi: %s", e)
            return None

    async def recent_posts(self, entity, limit=15):
        messages = await self.client.get_messages(entity, limit=60)
        groups = {}
        for m in messages:
            if isinstance(m, types.MessageService) or m.views is None:
                continue
            groups.setdefault(m.grouped_id or -m.id, []).append(m)
        return [merge(g) for g in list(groups.values())[:limit]]

    async def fetch_post(self, entity, post_id):
        msg = await self.client.get_messages(entity, ids=post_id)
        if msg is None or isinstance(msg, types.MessageService) or msg.views is None:
            return None
        if not msg.grouped_id:
            return merge([msg])
        ids = [i for i in range(post_id - 9, post_id + 10) if i > 0]
        near = await self.client.get_messages(entity, ids=ids)
        return merge([m for m in near if m and getattr(m, "grouped_id", None) == msg.grouped_id])

    async def watch(self, cid, post_id):
        ids = json.loads(await self.db.get_setting("watch", "[]"))
        item = [cid, post_id]
        if item not in ids:
            ids.append(item)
            await self.db.set_setting("watch", json.dumps(ids[-50:]))

    async def extra_posts(self, entity, cid, known):
        """Kuzatuv ro'yxatidagi va izoh uchun tanlangan eski postlar."""
        watch = json.loads(await self.db.get_setting("watch", "[]"))
        chosen = json.loads(await self.db.get_setting("comment_posts", "[]"))
        ids = {p for c, p in watch if c == cid} | set(chosen)
        ids = sorted(ids - known)
        if not ids:
            return []
        result, gone = [], set()
        messages = await self.client.get_messages(entity, ids=ids)
        for post_id, m in zip(ids, messages):
            if m is None or isinstance(m, types.MessageService) or m.views is None:
                gone.add(post_id)
            elif (time.time() - m.date.timestamp()) > 7 * 86400 and post_id not in chosen:
                gone.add(post_id)  # 7 kundan eski postni kuzatish to'xtatiladi
            elif m.grouped_id:
                post = await self.fetch_post(entity, post_id)
                if post:
                    result.append(post)
            else:
                result.append(merge([m]))
        if gone:
            await self.db.set_setting("watch", json.dumps([w for w in watch if w[1] not in gone][-50:]))
        return result

    async def collect_once(self):
        async with self._lock:
            entity = await self.entity(await self.target())
            cid = utils.get_peer_id(entity)
            posts = await self.recent_posts(entity)
            posts += await self.extra_posts(entity, cid, {p.post_id for p in posts})
            subs = await self.subscribers(entity)
            await self.db.add_snapshots(cid, posts, subs)
            await self.check_bursts(entity, cid, posts)
            return len(posts)

    async def check_bursts(self, entity, cid, posts):
        if not self.alert:
            return
        alerted = json.loads(await self.db.get_setting("alerted", "[]"))
        for post in posts:
            key = f"{cid}:{post.post_id}"
            if key in alerted:
                continue
            bursts = find_burst(await self.db.history(cid, post.post_id))
            if not bursts:
                continue
            alerted.append(key)
            await self.db.set_setting("alerted", json.dumps(alerted[-300:]))
            try:
                await self.alert(entity, post, bursts)
            except Exception:
                log.exception("Ogohlantirish yuborilmadi")

    async def run(self):
        loop = asyncio.get_running_loop()
        while True:
            delay = INTERVAL
            started = loop.time()
            try:
                count = await self.collect_once()
                self.last_run, self.last_error = count, None
                log.info("Snapshot saqlandi: %s ta post", count)
                delay = max(1, INTERVAL - (loop.time() - started))
            except FloodWaitError as e:
                self.last_error = f"Telegram cheklovi: {e.seconds} soniya"
                delay = e.seconds + 5
                log.warning(self.last_error)
            except Exception as e:
                self.last_error = str(e)
                log.exception("Yig'ishda xato")
            await asyncio.sleep(delay)
