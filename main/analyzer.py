import re
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

LINK_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me)/"
    r"(?:s/)?(?:c/(?P<cid>\d+)|(?P<user>[A-Za-z][A-Za-z0-9_]{3,31}))"
    r"(?:/\d+(?=/\d))?/(?P<post>\d+)", re.IGNORECASE)

MIN_VIEWS = 50
TASHKENT = timezone(timedelta(hours=5))

# Keskin sakrash (100% nakrutka) chegaralari — qattiq qilib qo'yilgan
BURST_MIN_PRIOR = 4        # sakrashdan oldin kamida 4 ta o'lchov (3 interval)
BURST_MIN_AGE = 1800       # post yoshi kamida 30 daqiqa
BURST_MAX_GAP = 12 * 60    # sakrash 12 daqiqadan qisqa oraliqda bo'lishi kerak
BURST_FACTOR = 20          # odatdagi tezlikdan kamida 20 baravar tez
VIEWS_MIN_JUMP = 300       # kamida +300 ko'rish
VIEWS_MIN_SHARE = 0.3      # va oldingi ko'rishlarning kamida 30% i
REACT_MIN_JUMP = 30        # kamida +30 reaksiya
REACT_MIN_SHARE = 0.5      # va oldingi reaksiyalarning kamida 50% i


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
    confirmed: bool = False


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


def _typical(prior, key):
    """Oldingi o'lchovlardagi 5 daqiqalik odatdagi o'sish (median)."""
    steps = []
    for a, b in zip(prior, prior[1:]):
        dt = b["timestamp"] - a["timestamp"]
        if dt > 0:
            steps.append(max(0, b[key] - a[key]) / (dt / 300))
    return statistics.median(steps) if steps else 0


def find_burst(history):
    """Bir zumda (<=12 daqiqa) bo'lgan keskin sakrashlar.

    Ulashishlar bilan birga o'smagan bo'lsa, tabiiy tarqalish emas deb olinadi.
    """
    found = []
    n = len(history)
    for j in range(1, n):
        for window in (1, 2):
            i = j - window
            if i < BURST_MIN_PRIOR - 1:
                continue
            old, new = history[i], history[j]
            gap = new["timestamp"] - old["timestamp"]
            if gap <= 0 or gap > BURST_MAX_GAP:
                continue
            if old["timestamp"] - old["post_date"] < BURST_MIN_AGE:
                continue
            prior = history[: i + 1]
            df = new["forwards"] - old["forwards"]
            for key, name, floor, share in (("views", "ko'rishlar", VIEWS_MIN_JUMP, VIEWS_MIN_SHARE),
                                            ("total_reactions", "reaksiyalar", REACT_MIN_JUMP, REACT_MIN_SHARE)):
                d = new[key] - old[key]
                typ = max(_typical(prior, key), 3)
                need = max(floor, BURST_FACTOR * typ * gap / 300)
                if d < need or d < share * old[key]:
                    continue
                if df >= max(5, 0.01 * d):
                    continue  # ulashishlar ham o'sgan: tashqi tarqalish bo'lishi mumkin
                if any(f["kind"] == name and abs(f["ts"] - new["timestamp"]) < 900 for f in found):
                    continue
                found.append(dict(kind=name, ts=new["timestamp"], minutes=max(1, round(gap / 60)),
                                  old=old[key], new=new[key], delta=d,
                                  factor=round(d / max(typ * gap / 300, 1)), forwards=df))
    return found


def describe_burst(b):
    when = datetime.fromtimestamp(b["ts"], TASHKENT).strftime("%d.%m %H:%M")
    return (f"{when} da {b['minutes']} daqiqa ichida {b['kind']} {b['old']} → {b['new']} "
            f"(+{b['delta']}), odatdagi tezlikdan ~{b['factor']} baravar tez; "
            f"ulashishlar +{b['forwards']}.")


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
    bursts = find_burst(history)
    spike = None if bursts else find_spike(history)
    if bursts:
        for b in bursts[:3]:
            bullets.insert(0, "⛔️ KESKIN SAKRASH: " + describe_burst(b))
        bullets.insert(1, "Bunday bir zumlik o'sish tabiiy emas — nakrutka qo'llanilgan.")
    elif spike:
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

    if bursts:
        return Result(100, "🔴", "100% NAKRUTKA (ANIQLANGAN)", er, bullets, confirmed=True)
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
