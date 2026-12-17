# Miradel Analizator

## 1. Kerakli ma'lumotlar
1. https://my.telegram.org → API development tools → `API_ID`, `API_HASH`.
2. @BotFather → /newbot → `BOT_TOKEN`.
3. @userinfobot → o'zingizning ID (`ADMIN_IDS`).

## 2. SESSION_STRING (faqat o'z kompyuteringizda)
    pip install telethon
    python generate_session.py
Telefon raqam, kod (va 2FA parol) kiritasiz, chiqqan uzun satrni nusxalaysiz.

- Asosiy shaxsiy raqamingizni emas, alohida akkauntni ishlating: satr akkauntga to'liq kirish beradi.
- Bitta satrni ikki joyda (kompyuter va Railway) bir vaqtda ishlatmang, sessiya bekor bo'ladi.
- Uni GitHub'ga yuklamang.

## 3. GitHub
    git init
    git add .
    git commit -m "Miradel Analizator"
    git branch -M main
    git remote add origin https://github.com/USERNAME/miradel-analizator.git
    git push -u origin main
Repozitoriyni **Private** qiling.

## 4. Railway
1. New Project → Deploy from GitHub repo.
2. Service → Volume qo'shing, mount path: `/data`.
3. Variables: `API_ID`, `API_HASH`, `SESSION_STRING`, `BOT_TOKEN`, `TARGET_CHANNEL`, `ADMIN_IDS`, `DATA_DIR=/data`.
4. Deploy. Logda «Miradel Analizator ishga tushdi» chiqishi kerak.
5. Replica soni 1 bo'lsin.

Volume bo'lmasa, har deploy'da tarix va sozlamalar o'chadi.

## 5. Tekshirish
Botga /start yuboring → «Hozir yig'ish» → «Kanal holati».
Userbot kanalni ko'ra olishi kerak (yopiq kanal bo'lsa a'zo qiling).

## Natijani qanday tushunish
Bu statistik baho, isbot emas. Mashhur joyda ulashilgan yoki juda faol auditoriyali post
ham sariq/qizil chiqishi mumkin. Chegaralar `analyzer.py` faylida.
Sakrash qoidasi post chiqqandan 1 soat o'tgach ishlaydi (boshida tez o'sish tabiiy).
