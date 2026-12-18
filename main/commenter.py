"""Oxirgi postlar izohiga kanal nomidan soatlik tahlil yozish."""
import asyncio
import json
import logging
import random
import time
from datetime import datetime, timedelta, timezone
from html import escape

from telethon import utils
from telethon.errors import (FloodWaitError, MessageEditTimeExpiredError,
                             MessageIdInvalidError, MessageNotModifiedError)
from telethon.extensions import html
from telethon.tl import types
from telethon.tl.functions.channels import GetSendAsRequest
from telethon.tl.functions.messages import GetDiscussionMessageRequest, SendMessageRequest

from analyzer import analyze, describe_burst, find_burst

log = logging.getLogger("commenter")
INTERVAL = 3600
PAUSE = 5
PUBLISH_TIMEOUT = 40
JOB_TIMEOUT = 240
TASHKENT = timezone(timedelta(hours=5))
TITLES = ["⚡️ Post pulsi", "🛰 Jonli statistika", "🔬 Post rentgeni",
          "📡 Soatlik signal", "🧭 Post yo'nalishi"]


def bar(er):
    filled = min(10, round(er))  # 10 katak = 10% ER
    return "▰" * filled + "▱" * (10 - filled)


def mood(er):
    if er >= 8:
        return "🔥 Auditoriya juda faol!"
    if er >= 4:
        return "🚀 Faollik yaxshi sur'atda."
    if er >= 1:
        return "🌿 Sokin, barqaror qiziqish."
    return "🌱 Fikringizni reaksiya bilan bildiring!"


def build_text(post, result, history, rank, total, show_risk, now=None, label="Oxirgi"):
    now = now or time.time()
    bursts = find_burst(history)
    title = "🚨 <b>NAKRUTKA ANIQLANDI — 100%</b>" if bursts else f"<b>{random.choice(TITLES)}</b>"
    lines = [
        f"{title}\n",
        f"👁 <b>{post.views:,}</b>   ❤️ <b>{post.reactions:,}</b>   ↗️ <b>{post.forwards:,}</b>".replace(",", " "),
        f"{bar(result.er)}  faollik {result.er:.1f}%",
    ]
    older = [h for h in history if now - h["timestamp"] >= 55 * 60]
    if older:
        old = older[-1]
        lines.append(
            f"\n⏱ So'nggi soatda: 👁 {post.views - old['views']:+d}, "
            f"❤️ {post.reactions - old['total_reactions']:+d}, "
            f"↗️ {post.forwards - old['forwards']:+d}")
    if total > 1:
        lines.append(f"🏆 {label} {total} post ichida ko'rishlar bo'yicha {rank}-o'rin")
    if bursts:
        lines.append("")
        lines += [f"⛔️ {escape(describe_burst(b), quote=False)}" for b in bursts[:2]]
        lines.append("Bunday bir zumlik o'sish tabiiy emas.")
    else:
        lines.append(f"\n{mood(result.er)}")
    if show_risk and not bursts:
        lines.append(f"{result.emoji} Sun'iy faollik ehtimoli: {result.score}%")
    stamp = datetime.fromtimestamp(now, TASHKENT).strftime("%d.%m %H:%M")
    lines.append(f"\n<i>Yangilandi: {stamp} · Miradel Analizator</i>")
    return "\n".join(lines)


class Commenter:
    def __init__(self, client, db, collector):
        self.client, self.db, self.collector = client, db, collector
        self.lock = asyncio.Lock()
        self.last_report = None

    async def count(self):
        return int(await self.db.get_setting("comment_count", "0"))

    async def selected(self):
        return json.loads(await self.db.get_setting("comment_posts", "[]"))

    async def set_selected(self, ids):
        await self.db.set_setting("comment_posts", json.dumps(ids))

    async def active(self):
        return bool(await self.count() or await self.selected())

    async def show_risk(self):
        return await self.db.get_setting("comment_risk", "0") == "1"

    async def saved(self):
        return json.loads(await self.db.get_setting("comments", "{}"))

    async def send_as_peer(self, group, channel):
        result = await self.client(GetSendAsRequest(peer=group))
        for item in result.peers:
            if utils.get_peer_id(item.peer) == utils.get_peer_id(channel):
                return await self.client.get_input_entity(channel)
        raise PermissionError(
            "Userbot kanal nomidan yoza olmaydi. Uni kanalga admin qiling.")

    async def publish(self, channel, post_id, text, saved):
        key = f"{utils.get_peer_id(channel)}:{post_id}"
        if key in saved:
            chat_id, msg_id = saved[key]
            try:
                await self.client.edit_message(chat_id, msg_id, text,
                                               parse_mode="html", link_preview=False)
                return
            except MessageNotModifiedError:
                return
            except MessageIdInvalidError:
                del saved[key]  # izoh o'chirilgan, qaytadan yoziladi

        found = await self.client(GetDiscussionMessageRequest(peer=channel, msg_id=post_id))
        root = found.messages[0]
        chat_id = utils.get_peer_id(root.peer_id)
        group = await self.client.get_input_entity(root.peer_id)
        send_as = await self.send_as_peer(group, channel)
        message, entities = html.parse(text)
        updates = await self.client(SendMessageRequest(
            peer=group, message=message, entities=entities, no_webpage=True,
            reply_to=types.InputReplyToMessage(reply_to_msg_id=root.id),
            send_as=send_as))
        for update in updates.updates:
            if isinstance(update, types.UpdateMessageID):
                saved[key] = [chat_id, update.id]
        await self.db.set_setting("comments", json.dumps(saved))

    async def run_once(self):
        if self.lock.locked():
            return "⏳ Oldingi yangilash hali davom etmoqda. Bir ozdan keyin qayta bosing."
        async with self.lock:
            count, chosen = await self.count(), await self.selected()
            if not (count or chosen):
                return "Izoh yozish o'chirilgan."
            channel = await self.collector.entity(await self.collector.target())
            cid = utils.get_peer_id(channel)
            errors = []
            if chosen:
                posts = []
                for post_id in chosen:
                    post = await self.collector.fetch_post(channel, post_id)
                    if post:
                        posts.append(post)
                    else:
                        errors.append(f"#{post_id}: post topilmadi")
                # tanlangan eski postlar tarixi ham yig'ib boriladi
                await self.db.add_snapshots(cid, posts, await self.collector.subscribers(channel))
            else:
                posts = await self.collector.recent_posts(channel, count)
            subs = await self.collector.subscribers(channel)
            show_risk = await self.show_risk()
            ranking = sorted((p.views for p in posts), reverse=True)
            saved = await self.saved()
            done = 0
            for post in posts:
                if not await self.active():  # admin o'chirib qo'ydi
                    break
                history = await self.db.history(cid, post.post_id)
                text = build_text(post, analyze(post, history, subs), history,
                                  ranking.index(post.views) + 1, len(posts), show_risk,
                                  label="Tanlangan" if chosen else "Oxirgi")
                try:
                    await asyncio.wait_for(self.publish(channel, post.post_id, text, saved),
                                           PUBLISH_TIMEOUT)
                    done += 1
                except asyncio.TimeoutError:
                    errors.append(f"#{post.post_id}: Telegram javob bermadi")
                except FloodWaitError as e:
                    errors.append(f"Telegram cheklovi: {e.seconds} soniya")
                    break
                except PermissionError as e:
                    errors.append(str(e))
                    break
                except MessageIdInvalidError:
                    errors.append(f"#{post.post_id}: izohlar yopiq")
                except MessageEditTimeExpiredError:
                    errors.append(f"#{post.post_id}: izohni tahrirlash muddati o'tgan")
                except Exception as e:
                    log.exception("Izoh xatosi #%s", post.post_id)
                    errors.append(f"#{post.post_id}: {type(e).__name__}")
                await asyncio.sleep(PAUSE)
            await self.db.set_setting("comments", json.dumps(dict(list(saved.items())[-200:])))
            await self.db.set_setting("comment_last", str(int(time.time())))
            report = f"✅ Izoh yozildi/yangilandi: {done}/{len(posts)}"
            if errors:
                report += "\n" + "\n".join("⚠️ " + escape(x, quote=False) for x in errors[:5])
            self.last_report = report
            return report

    async def run(self):
        while True:
            try:
                last = int(await self.db.get_setting("comment_last", "0"))
                if await self.active() and time.time() - last >= INTERVAL:
                    log.info(await asyncio.wait_for(self.run_once(), 600))
            except Exception as e:
                log.exception("Soatlik izohda xato")
                self.last_report = f"⚠️ {escape(str(e), quote=False)}"
                await self.db.set_setting("comment_last", str(int(time.time())))
            await asyncio.sleep(60)
