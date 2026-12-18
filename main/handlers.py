"""Bot buyruqlari va admin panel."""
import asyncio
import logging
from html import escape

from telethon import Button, events, utils
from telethon.errors import (ChannelPrivateError, FloodWaitError,
                             MessageNotModifiedError, UsernameInvalidError,
                             UsernameNotOccupiedError)

from analyzer import analyze, describe_burst, parse_link, status_for, subscriber_spike
from collector import normalize
from commenter import JOB_TIMEOUT

log = logging.getLogger("bot")

START_TEXT = (
    "👋 Assalomu alaykum! Men <b>Miradel Analizator</b>man.\n\n"
    "Tekshirish uchun menga istalgan Telegram post havolasini (linkini) yuboring "
    "yoki /status buyrug'idan foydalaning."
)
HELP_TEXT = (
    "ℹ️ <b>Yordam</b>\n\n"
    "• Post havolasini yuboring yoki kanaldagi postni forward qiling\n"
    "• /status — kanalning 24 soatlik holati\n"
    "• /panel — admin panel\n\n"
    "🟢 0–20% toza · 🟡 21–55% shubhali · 🔴 56–100% nakrutka\n\n"
    "<i>Natija statistik baho, isbot emas. Yopiq kanalni tekshirish uchun "
    "userbot akkaunt unga a'zo bo'lishi kerak.</i>"
)


def menu():
    return [
        [Button.inline("📊 Kanal holati", b"status"), Button.inline("🗂 Oxirgi postlar", b"posts")],
        [Button.inline("🔄 Hozir yig'ish", b"collect"), Button.inline("⚙️ Sozlamalar", b"settings")],
        [Button.inline("💬 Avto izoh", b"cm"), Button.inline("ℹ️ Yordam", b"help")],
    ]


BACK = [[Button.inline("⬅️ Bosh menyu", b"menu")]]


def error_text(e):
    if isinstance(e, FloodWaitError):
        return f"⏳ Telegram vaqtincha cheklov qo'ydi. {e.seconds} soniyadan keyin urinib ko'ring."
    if isinstance(e, ChannelPrivateError):
        return "🔒 Kanal yopiq. Userbot akkauntni kanalga a'zo qiling."
    if isinstance(e, (UsernameInvalidError, UsernameNotOccupiedError, ValueError)):
        return "❌ Kanal topilmadi. Havolani tekshiring (yopiq kanalga userbot a'zo bo'lishi kerak)."
    return "❌ Kutilmagan xatolik yuz berdi. Tafsilot Railway loglarida."


class Panel:
    def __init__(self, bot, collector, db, admin_ids, commenter):
        self.bot, self.collector, self.db, self.admins = bot, collector, db, admin_ids
        self.waiting_channel = set()
        self.waiting_posts = set()
        self.commenter = commenter
        collector.alert = self.alert
        self.tasks = set()

    def register(self):
        self.bot.add_event_handler(self.on_message, events.NewMessage(incoming=True))
        self.bot.add_event_handler(self.on_button, events.CallbackQuery())

    def allowed(self, event):
        return event.is_private and event.sender_id in self.admins

    # ---------- post tahlili ----------
    async def report(self, channel, post_id, fresh=False):
        key = str(channel).lower()
        if not fresh:
            cached = await self.db.cached_analysis(key, post_id)
            if cached:
                return cached
        entity = await self.collector.entity(channel)
        post = await self.collector.fetch_post(entity, post_id)
        if post is None:
            return None, "❌ Post topilmadi yoki unda ko'rishlar soni yo'q."
        history = await self.db.history(utils.get_peer_id(entity), post.post_id)
        subs = await self.collector.subscribers(entity)
        target = await self.collector.entity(await self.collector.target())
        if entity.id == target.id:  # shu postdan boshlab tarix yig'iladi
            await self.collector.watch(utils.get_peer_id(entity), post.post_id)
            if not history:
                await self.db.add_snapshots(utils.get_peer_id(entity), [post], subs)
                history = await self.db.history(utils.get_peer_id(entity), post.post_id)
        r = analyze(post, history, subs)
        if entity.username:
            link = f"https://t.me/{entity.username}/{post_id}"
        else:
            link = f"https://t.me/c/{entity.id}/{post_id}"
        text = (
            "📊 <b>MIRADEL ANALIZATOR — POST TAHLILI</b>\n\n"
            f"🔗 Post: {link}\n"
            f"👁 Ko'rishlar: {post.views}\n"
            f"❤️ Reaksiyalar: {post.reactions}\n"
            f"↗️ Ulashishlar: {post.forwards}\n"
            f"📈 Faollik (ER): {r.er:.2f}%\n\n"
            f"🚦 Holat: {r.emoji} <b>{r.status}</b>\n"
            f"⚠️ Nakrutka ehtimoli: {r.score}%\n\n"
            "🧠 Mantiqiy tahlil xulosasi:\n"
            + "\n".join(f"• {escape(b, quote=False)}" for b in r.bullets)
        )
        row_id = await self.db.save_analysis(key, post_id, r.score, text)
        return row_id, text

    async def send_report(self, message, channel, post_id, fresh=False):
        try:
            row_id, text = await asyncio.wait_for(self.report(channel, post_id, fresh), 60)
        except asyncio.TimeoutError:
            row_id, text = None, "⏳ Telegram javob bermadi. Qayta urinib ko'ring."
        except Exception as e:
            log.exception("Tahlil xatosi")
            row_id, text = None, error_text(e)
        buttons = list(BACK)
        if row_id:
            buttons.insert(0, [Button.inline("🔄 Qayta tekshirish", f"re:{row_id}".encode())])
        await self.edit(message, text, buttons)

    @staticmethod
    async def edit(target, text, buttons=None):
        try:
            await target.edit(text, buttons=buttons, parse_mode="html", link_preview=False)
        except MessageNotModifiedError:
            pass

    # ---------- kanal holati ----------
    async def channel_results(self):
        entity = await self.collector.entity(await self.collector.target())
        cid = utils.get_peer_id(entity)
        results = []
        for post_id in (await self.db.recent_post_ids(cid))[:30]:
            history = await self.db.history(cid, post_id)
            last = history[-1]
            post = type("P", (), dict(post_id=post_id, views=last["views"],
                                      reactions=last["total_reactions"],
                                      forwards=last["forwards"], date=last["post_date"]))
            results.append((post, analyze(post, history, last["subscriber_count"])))
        return entity, cid, results

    async def status_text(self):
        entity, cid, results = await self.channel_results()
        title = escape(entity.title, quote=False)
        if not results:
            return (f"📊 <b>{title}</b>\n\nHali ma'lumot yo'q. «Hozir yig'ish» tugmasini bosing."
                    + self.collector_note())
        avg = round(sum(r.score for _, r in results) / len(results))
        red = sum(r.score > 55 for _, r in results)
        yellow = sum(20 < r.score <= 55 for _, r in results)
        series = await self.db.subscriber_series(cid)
        spike = subscriber_spike(series)
        confirmed = sum(r.confirmed for _, r in results)
        if confirmed or avg > 55 or red / len(results) >= 0.2:
            overall = 80
        elif red or yellow or spike or avg > 20:
            overall = 40
        else:
            overall = 0
        emoji, name = status_for(overall)
        lines = [
            f"📊 <b>{title}</b> — 24 soatlik holat\n",
            f"🚦 Umumiy: {emoji} <b>{name}</b>",
            f"📝 Kuzatilgan postlar: {len(results)}",
            f"🟢 {len(results) - red - yellow}  🟡 {yellow}  🔴 {red}",
            f"⚠️ O'rtacha xavf: {avg}%",
        ]
        if confirmed:
            lines.append(f"🚨 Aniqlangan nakrutka: {confirmed} ta post")
        if series:
            diff = series[-1][1] - series[0][1]
            lines.append(f"👥 Obunachilar: {series[-1][1]} ({diff:+d})")
        if spike:
            lines.append(f"🚨 Obunachilar sakrashi: {spike[0]} → {spike[1]} ({spike[2]} daqiqada)")
        return "\n".join(lines) + self.collector_note()

    def collector_note(self):
        err = self.collector.last_error
        return f"\n\n❗️ Yig'uvchi xatosi: {escape(err, quote=False)}" if err else ""

    async def posts_view(self):
        entity, _, results = await self.channel_results()
        if not results:
            return "Hali ma'lumot yo'q. Avval «Hozir yig'ish» tugmasini bosing.", BACK
        buttons = [[Button.inline(f"{r.emoji} #{p.post_id} · 👁 {p.views} · {r.score}%",
                                  f"post:{p.post_id}".encode())] for p, r in results[:10]]
        return "🗂 <b>Oxirgi postlar</b>\nBatafsil ko'rish uchun tanlang:", buttons + BACK

    async def settings_view(self):
        channel = escape(str(await self.collector.target()), quote=False)
        text = (f"⚙️ <b>Sozlamalar</b>\n\nKuzatilayotgan kanal: <code>{channel}</code>\n"
                f"Yig'ish oralig'i: 5 daqiqa\nAdminlar soni: {len(self.admins)}")
        return text, [[Button.inline("✏️ Kanalni o'zgartirish", b"setch")]] + BACK

    async def alert(self, entity, post, bursts):
        link = (f"https://t.me/{entity.username}/{post.post_id}" if entity.username
                else f"https://t.me/c/{entity.id}/{post.post_id}")
        text = ("🚨 <b>NAKRUTKA ANIQLANDI — 100%</b>\n\n"
                f"🔗 {link}\n\n"
                + "\n".join(f"• {escape(describe_burst(b), quote=False)}" for b in bursts[:3])
                + "\n\nBunday bir zumlik o'sish tabiiy emas.")
        buttons = [[Button.inline("🔍 To'liq tahlil", f"post:{post.post_id}".encode())]]
        for admin in self.admins:
            try:
                await self.bot.send_message(admin, text, buttons=buttons,
                                            parse_mode="html", link_preview=False)
            except Exception:
                log.warning("Admin %s ga ogohlantirish yetmadi", admin)

    # ---------- avto izoh ----------
    async def comment_view(self, note=None):
        count = await self.commenter.count()
        risk = await self.commenter.show_risk()
        chosen = await self.commenter.selected()
        if chosen:
            state = "✅ tanlangan postlar: " + ", ".join(f"#{i}" for i in chosen)
        else:
            state = f"✅ yoqilgan, oxirgi {count} ta post" if count else "⛔️ o'chirilgan"
        text = ("💬 <b>Avto izoh</b>\n\n"
                f"Holat: {state}\nYangilanish: har 1 soatda\n"
                f"Xavf bahosi izohda: {'ko‘rsatiladi' if risk else 'yashirin'}\n\n"
                "Oxirgi postlar sonini tanlang yoki o‘zingiz postlarni kiriting:")
        note = note or self.commenter.last_report
        if note:
            text += f"\n\n{note}"
        buttons = [[Button.inline(f"{n} ta", f"cmn:{n}".encode()) for n in (1, 3, 5, 10)],
                   [Button.inline("🔄 Izohlarni hozir yangilash", b"cmrun")] if (count or chosen) else [],
                   [Button.inline("📌 Post tanlash", b"cmadd")],
                   *[[Button.inline(f"❌ #{i} ni olib tashlash", f"cmdel:{i}".encode())] for i in chosen],
                   [Button.inline("🙈 Bahoni yashirish" if risk else "👁 Bahoni ko'rsatish", b"cmrisk")],
                   [Button.inline("⛔️ O'chirish", b"cmn:0")]]
        return text, buttons + BACK

    async def run_comments(self, event):
        try:
            report = await asyncio.wait_for(self.commenter.run_once(), JOB_TIMEOUT)
        except asyncio.TimeoutError:
            log.error("Izoh yozish vaqti tugadi")
            report = "⚠️ Telegram 4 daqiqa javob bermadi. Qayta urinib ko'ring."
        except Exception as e:
            log.exception("Izoh yozishda xato")
            report = f"{error_text(e)}\n({type(e).__name__}: {escape(str(e)[:150], quote=False)})"
        try:
            await self.edit(event, *await self.comment_view(report))
        except Exception as e:
            log.exception("Panelni yangilab bo'lmadi")
            try:
                await self.edit(event, f"{report}\n\n⚠️ Panelni ko'rsatib bo'lmadi: {type(e).__name__}", BACK)
            except Exception:
                log.exception("Oxirgi urinish ham muvaffaqiyatsiz")

    def start_comments(self, message):
        task = asyncio.create_task(self.run_comments(message))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def add_posts(self, event, text):
        target = await self.collector.entity(await self.collector.target())
        chosen = await self.commenter.selected()
        bad = []
        for part in text.split():
            link = parse_link(part)
            if not link:
                bad.append(part)
                continue
            try:
                entity = await self.collector.entity(link[0])
                post = (await self.collector.fetch_post(entity, link[1])
                        if entity.id == target.id else None)
            except FloodWaitError:
                raise
            except Exception:
                post = None
            if not post:
                bad.append(part)
            elif post.post_id not in chosen:
                chosen.append(post.post_id)
        cancel = [[Button.inline("✖️ Bekor qilish", b"cm")]]
        if not chosen or (bad and len(bad) == len(text.split())):
            await event.respond("❌ Havola qabul qilinmadi. Faqat kuzatilayotgan kanaldagi "
                                "post havolalarini yuboring.", buttons=cancel)
            return
        self.waiting_posts.discard(event.sender_id)
        await self.commenter.set_selected(chosen[-10:])  # ko'pi bilan 10 ta
        await self.db.set_setting("comment_count", "0")
        self.commenter.last_report = None
        note = f" ({len(bad)} ta havola qabul qilinmadi)" if bad else ""
        msg = await event.respond(f"⏳ Izohlar yozilmoqda...{note}")
        self.start_comments(msg)

    # ---------- xabarlar ----------
    async def on_message(self, event):
        if not self.allowed(event):
            return
        try:
            await self.handle_message(event)
        except Exception as e:
            log.exception("Xabarni qayta ishlashda xato")
            await event.respond(error_text(e))

    async def handle_message(self, event):
        text = (event.raw_text or "").strip()
        uid = event.sender_id
        command = text.split()[0].split("@")[0].lower() if text.startswith("/") else None

        if command:
            self.waiting_channel.discard(uid)
            self.waiting_posts.discard(uid)
            if command == "/start":
                await event.respond(START_TEXT, buttons=menu(), parse_mode="html")
            elif command == "/panel":
                await event.respond("🛠 <b>Admin panel</b>", buttons=menu(), parse_mode="html")
            elif command == "/status":
                msg = await event.respond("⏳ Hisoblanmoqda...")
                try:
                    await self.edit(msg, await self.status_text(), BACK)
                except Exception as e:
                    log.exception("Status xatosi")
                    await self.edit(msg, error_text(e), BACK)
            else:
                await event.respond(HELP_TEXT, buttons=BACK, parse_mode="html")
            return

        if uid in self.waiting_channel:
            await self.change_channel(event, text)
            return

        if uid in self.waiting_posts:
            await self.add_posts(event, text)
            return

        link = parse_link(text)
        if not link:
            # havola tugma/matn ostida yashiringan bo'lishi mumkin
            for entity in event.message.entities or []:
                link = parse_link(getattr(entity, "url", None))
                if link:
                    break
        fwd = event.message.fwd_from
        if not link and fwd and fwd.channel_post and fwd.from_id:
            chat = event.message.forward.chat
            channel = getattr(chat, "username", None) or utils.get_peer_id(fwd.from_id)
            link = channel, fwd.channel_post
        if not link:
            await event.respond("Post havolasini yuboring yoki /panel ni oching.")
            return
        msg = await event.respond("🔍 Miradel Analizator postni tekshirmoqda...")
        await self.send_report(msg, *link)

    async def change_channel(self, event, text):
        msg = await event.respond("⏳ Kanal tekshirilmoqda...")
        try:
            channel = normalize(text)
            entity = await self.collector.entity(channel)
        except Exception as e:
            await self.edit(msg, error_text(e) + "\n\nQayta yuboring yoki bekor qiling.",
                            [[Button.inline("✖️ Bekor qilish", b"menu")]])
            return
        await self.db.set_setting("target_channel", str(channel))
        await self.db.set_setting("comment_count", "0")  # yangi kanalda qayta yoqiladi
        await self.commenter.set_selected([])
        self.commenter.last_report = None
        self.waiting_channel.discard(event.sender_id)
        self.collector.last_error = None
        await self.edit(msg, f"✅ Kuzatuv kanali: <b>{escape(entity.title, quote=False)}</b>", menu())

    # ---------- tugmalar ----------
    async def on_button(self, event):
        if not self.allowed(event):
            await event.answer()
            return
        data = event.data.decode()
        uid = event.sender_id
        try:
            await event.answer()
            self.waiting_channel.discard(uid)
            self.waiting_posts.discard(uid)
            if data == "menu":
                await self.edit(event, "🛠 <b>Admin panel</b>", menu())
            elif data == "help":
                await self.edit(event, HELP_TEXT, BACK)
            elif data == "status":
                await self.edit(event, "⏳ Hisoblanmoqda...")
                await self.edit(event, await self.status_text(), BACK)
            elif data == "posts":
                await self.edit(event, *await self.posts_view())
            elif data == "collect":
                await self.edit(event, "⏳ Yig'ilmoqda...")
                count = await asyncio.wait_for(self.collector.collect_once(), 60)
                self.collector.last_error = None
                await self.edit(event, f"✅ {count} ta post yangilandi.", menu())
            elif data == "settings":
                await self.edit(event, *await self.settings_view())
            elif data == "cm":
                await self.edit(event, *await self.comment_view())
            elif data == "cmrun":
                if not await self.commenter.active():
                    await self.edit(event, *await self.comment_view("Avval postlarni tanlang."))
                    return
                await self.edit(event, "⏳ Izohlar yangilanmoqda...", BACK)
                self.start_comments(event)
            elif data == "cmadd":
                self.waiting_posts.add(uid)
                await self.edit(event, "📌 Post havolalarini yuboring. Bir nechta bo‘lsa, har birini yangi qatorga yozing (10 tagacha).",
                                [[Button.inline("✖️ Bekor qilish", b"cm")]])
            elif data.startswith("cmdel:"):
                removed = int(data[6:])
                await self.commenter.set_selected(
                    [i for i in await self.commenter.selected() if i != removed])
                self.commenter.last_report = None
                await self.edit(event, *await self.comment_view())
            elif data == "cmrisk":
                value = "0" if await self.commenter.show_risk() else "1"
                await self.db.set_setting("comment_risk", value)
                await self.edit(event, *await self.comment_view())
            elif data.startswith("cmn:"):
                count = int(data[4:])
                await self.db.set_setting("comment_count", str(count))
                await self.commenter.set_selected([])
                self.commenter.last_report = None
                if not count:
                    await self.edit(event, *await self.comment_view())
                    return
                await self.edit(event, "⏳ Izohlar yozilmoqda...", BACK)
                self.start_comments(event)
            elif data == "setch":
                self.waiting_channel.add(uid)
                await self.edit(event, "✏️ Yangi kanal @username, havolasi yoki -100... ID sini yuboring:",
                                [[Button.inline("✖️ Bekor qilish", b"menu")]])
            elif data.startswith("post:"):
                await self.edit(event, "🔍 Tekshirilmoqda...")
                await self.send_report(event, await self.collector.target(), int(data[5:]))
            elif data.startswith("re:"):
                found = await self.db.analysis_by_id(int(data[3:]))
                if not found:
                    await self.edit(event, "Eskirgan tugma. Havolani qayta yuboring.", menu())
                    return
                channel, post_id = found
                await self.edit(event, "🔍 Qayta tekshirilmoqda...")
                await self.send_report(event, normalize(channel), post_id, fresh=True)
        except Exception as e:
            log.exception("Tugma xatosi: %s", data)
            await self.edit(event, error_text(e), BACK)
