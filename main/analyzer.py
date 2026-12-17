import re
from dataclasses import dataclass

LINK_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me)/"
    r"(?:s/)?(?:c/(?P<cid>\d+)|(?P<user>[A-Za-z][A-Za-z0-9_]{3,31}))"
    r"(?:/\d+(?=/\d))?/(?P<post>\d+)", re.IGNORECASE)

MIN_VIEWS = 50


@dataclass
class Post:
    post_id: int
    views: int
    reactions: int
    forwards: int
    date: int  # unix vaqt


@dataclass
class Result:
    score: int
    emoji: str
    status: str
    er: float
    bullets: list


def parse_link(text):
    """(kanal, post_id) yoki None. Yopiq kanal uchun kanal = int (-100...)."""
    m = LINK_RE.search(text or "")
    if not m:
        return None
    channel = int("-100" + m["cid"]) if m["cid"] else m["user"]
    return channel, int(m["post"])


def status_for(score):
    if score <= 20:
        return "🟢", "TOZA (ORGANIK)"
    if score <= 55:
        return "🟡", "SHUBHALI"
    return "🔴", "XAVFLI (NAKRUTKA)"


def find_spike(history):
    """10-31 daqiqalik oraliqda >200% sakrash (ya'ni 3 baravardan ko'p).

    Post chiqqan birinchi soatda tez o'sish tabiiy, shuning uchun
    u hisobga olinmaydi. Kichik sonlar ham e'tiborga olinmaydi.
    """
    for i, old in enumerate(history):
        if old["timestamp"] - old["post_date"] < 3600:
            continue
        for new in history[i + 1:]:
            gap = new["timestamp"] - old["timestamp"]
            if gap > 31 * 60:
                break
            if gap < 10 * 60:
                continue
            for key, name, base in (("views", "ko'rishlar", 100),
                                    ("total_reactions", "reaksiyalar", 10)):
                if old[key] >= base and new[key] > old[key] * 3:
                    growth = (new[key] - old[key]) / old[key]
                    fwd_growth = (new["forwards"] - old["forwards"]) / max(old["forwards"], 1)
                    if fwd_growth < growth / 2:
                        return (name, old[key], new[key], round(gap / 60))
    return None


def analyze(post, history, subscribers):
    score = 0
    bullets = []
    er = post.reactions / post.views * 100 if post.views else 0.0
    enough = post.views > MIN_VIEWS

    # 1-qoida: faollik
    if not enough:
        bullets.append(f"Ko'rishlar {MIN_VIEWS} tadan kam — xulosa uchun ma'lumot yetarli emas.")
    elif er > 30:
        score += 60
        bullets.append(f"ER {er:.1f}% — 30% dan yuqori, reaksiya nakrutkasining kuchli belgisi.")
    elif er > 15:
        score += 35
        bullets.append(f"ER {er:.1f}% — odatdagidan (1–8%) ancha yuqori, shubhali.")
    elif er > 8:
        score += 10
        bullets.append(f"ER {er:.1f}% — me'yordan biroz yuqori.")
    elif er < 1:
        bullets.append(f"ER {er:.1f}% — faollik past (bu o'zi nakrutka belgisi emas).")
    else:
        bullets.append(f"ER {er:.1f}% — organik me'yor ichida (1–8%).")

    # 2-qoida: ulashishlar
    fwd_ratio = post.forwards / post.views if post.views else 0
    if post.views >= 500 and fwd_ratio < 0.002:
        score += 20
        bullets.append(f"Ulashishlar juda kam ({fwd_ratio * 100:.2f}%) — ko'rishlar tarqalish orqali kelmagan bo'lishi mumkin.")
    else:
        bullets.append(f"Ulashish/ko'rish nisbati {fwd_ratio * 100:.2f}% — aniq anomaliya yo'q.")

    # 3-qoida: o'sish tezligi
    spike = find_spike(history)
    if spike:
        name, old, new, minutes = spike
        score += 45
        bullets.append(f"Sun'iy sakrash: {name} {minutes} daqiqada {old} → {new}, ulashishlar mutanosib o'smagan.")
    elif len(history) >= 2:
        bullets.append(f"O'sish tarixi ({len(history)} ta o'lchov) bo'yicha keskin sakrash topilmadi.")
    else:
        bullets.append("O'sish tarixi hali yo'q — tezlik tekshirilmadi.")

    # 4-qoida: ko'rish/obunachi
    if subscribers and enough and post.views > subscribers and fwd_ratio < 0.01:
        ratio = post.views / subscribers
        score += 45 if ratio >= 1.5 else 30
        bullets.append(f"Ko'rishlar obunachilardan {ratio:.1f} baravar ko'p, tashqi ulashish esa kam.")

    score = min(score, 100)
    emoji, status = status_for(score)
    return Result(score, emoji, status, er, bullets)


def subscriber_spike(series):
    """1 soat ichida obunachilar >10% va kamida 50 taga oshganmi."""
    for i, (t1, s1) in enumerate(series):
        for t2, s2 in series[i + 1:]:
            if t2 - t1 > 3600:
                break
            if s2 - s1 >= 50 and s2 > s1 * 1.10:
                return s1, s2, round((t2 - t1) / 60)
    return None
