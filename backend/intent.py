"""
Intent detection and Russian date/time parsing for Alice dialog handler.
"""
from __future__ import annotations
import re
from datetime import date, datetime, time, timedelta
from typing import Optional


# ─────────────────────────────────────────────
# Intent detection
# ─────────────────────────────────────────────

_BOOK_KW = [
    "запис", "хочу попасть", "можно записаться", "запишите", "хочу записать",
    "запиши", "груминг", "стрижк", "мытьё", "комплекс",
]
_RESCHEDULE_KW = ["перенес", "перенести", "другое время", "сдвинуть", "перенесите"]
_CANCEL_KW = ["отмени", "отменить", "отмен", "не приду", "не смогу"]
_PRICE_KW = ["сколько стоит", "цена", "прайс", "стоимость", "сколько", "цены"]
_SCHEDULE_KW = [
    "расписание", "на завтра", "на сегодня", "мои записи", "что у меня",
    "какие записи", "план на", "загруженность",
]
_OWNER_KW = [
    "режим владельца", "режим администратора", "для владельца",
    "администратор", "хозяин",
]
_YES_KW = ["да", "верно", "подтверждаю", "ок", "хорошо", "согласен", "согласна", "конечно", "давайте"]
_NO_KW = ["нет", "не верно", "неверно", "не то"]

# Фразы, которые сбрасывают диалог в начало из любого состояния
_RESET_KW = [
    "стоп", "сброс", "начать заново", "начни заново", "с начала",
    "начало", "выход", "выйти", "отмена", "отменить всё",
    "всё отменить", "забудь", "забудьте", "рестарт", "restart",
    "хватит", "не надо",
]


def detect_intent(text: str) -> str:
    t = text.lower()
    if any(kw in t for kw in _OWNER_KW):
        return "owner_mode"
    if any(kw in t for kw in _CANCEL_KW):
        return "cancel"
    if any(kw in t for kw in _RESCHEDULE_KW):
        return "reschedule"
    if any(kw in t for kw in _SCHEDULE_KW):
        return "schedule"
    if any(kw in t for kw in _PRICE_KW):
        return "price"
    if any(kw in t for kw in _BOOK_KW):
        return "book"
    return "unknown"


def is_yes(text: str) -> bool:
    t = text.lower().strip()
    return any(kw in t for kw in _YES_KW)


def is_no(text: str) -> bool:
    t = text.lower().strip()
    return any(kw in t for kw in _NO_KW)


def is_reset(text: str) -> bool:
    """
    Возвращает True, если пользователь хочет выйти из текущего
    диалога и начать сначала («стоп», «сброс», «начать заново» и т.п.).
    Намеренно НЕ совпадает с короткими «нет» / «отмена», чтобы
    обычные отрицания внутри flow работали как раньше.
    """
    t = text.lower().strip()
    return any(kw in t for kw in _RESET_KW)


# ─────────────────────────────────────────────
# Date parsing
# ─────────────────────────────────────────────

_WEEKDAYS = {
    "понедельник": 0, "вторник": 1,
    "среда": 2, "среду": 2,
    "четверг": 3,
    "пятница": 4, "пятницу": 4,
    "суббота": 5, "субботу": 5,
    "воскресенье": 6, "воскресенья": 6, "воскресенье": 6,
}

_MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4,
    "мая": 5, "июня": 6, "июля": 7, "августа": 8,
    "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}


def parse_date(text: str, base: Optional[date] = None) -> Optional[date]:
    base = base or date.today()
    t = text.lower()

    if "сегодня" in t:
        return base
    if "послезавтра" in t:
        return base + timedelta(days=2)
    if "завтра" in t:
        return base + timedelta(days=1)

    for name, wd in _WEEKDAYS.items():
        if name in t:
            days_ahead = wd - base.weekday()
            if days_ahead <= 0:
                days_ahead += 7
            return base + timedelta(days=days_ahead)

    for mname, mnum in _MONTHS.items():
        if mname in t:
            m = re.search(r"(\d{1,2})\s*" + mname, t)
            if m:
                day = int(m.group(1))
                year = base.year
                try:
                    d = date(year, mnum, day)
                    if d < base:
                        d = date(year + 1, mnum, day)
                    return d
                except ValueError:
                    pass

    # DD.MM or DD.MM.YYYY
    m = re.search(r"(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?", t)
    if m:
        try:
            day, mon = int(m.group(1)), int(m.group(2))
            year = int(m.group(3)) if m.group(3) else base.year
            return date(year, mon, day)
        except ValueError:
            pass

    return None


# ─────────────────────────────────────────────
# Time parsing
# ─────────────────────────────────────────────

_WORD_HOURS = {
    "один": 1, "одного": 1, "раз": 1,
    "два": 2, "двух": 2, "двум": 2,
    "три": 3, "трёх": 3, "трём": 3,
    "четыре": 4, "четырёх": 4,
    "пять": 5, "пяти": 5,
    "шесть": 6, "шести": 6,
    "семь": 7, "семи": 7,
    "восемь": 8, "восьми": 8,
    "девять": 9, "девяти": 9,
    "десять": 10, "десяти": 10,
    "одиннадцать": 11, "одиннадцати": 11,
    "двенадцать": 12, "двенадцати": 12,
    "полдень": 12, "полночь": 0,
}


def parse_time(text: str) -> Optional[str]:
    t = text.lower()

    # HH:MM pattern
    m = re.search(r"\b(\d{1,2}):(\d{2})\b", t)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return f"{h:02d}:{mi:02d}"

    # "в 10" / "в 14" (without minutes)
    m = re.search(r"в\s+(\d{1,2})\b", t)
    if m:
        h = int(m.group(1))
        # Detect PM context
        if ("вечер" in t or "дня" in t) and h < 12:
            h += 12
        if 0 <= h <= 23:
            return f"{h:02d}:00"

    # Word-based hours — используем \b чтобы "пять" не матчилось внутри "пятницу"
    for word, h in _WORD_HOURS.items():
        if re.search(r"\b" + re.escape(word) + r"\b", t):
            # Не трогаем конструкцию "после двух" — её обработает следующий блок
            if re.search(r"после\s+" + re.escape(word), t):
                continue
            if ("вечер" in t or "дня" in t) and h < 12:
                h += 12
            if 0 <= h <= 23:
                return f"{h:02d}:00"

    # "после двух" / "после 14"
    m = re.search(r"после\s+(\d{1,2})", t)
    if m:
        h = int(m.group(1))
        if h < 12 and ("вечер" in t or "дня" in t):
            h += 12
        return f"{h:02d}:30"

    for word, h in _WORD_HOURS.items():
        if re.search(r"после\s+" + re.escape(word) + r"\b", t):
            return f"{h:02d}:30"

    return None


# ─────────────────────────────────────────────
# Breed → size mapping
# ─────────────────────────────────────────────

_SMALL_BREEDS = [
    "шпиц", "той", "чихуахуа", "йоркшир", "йорк", "мальтез", "папийон",
    "пекинес", "шитцу", "ши-тцу", "болон", "бишон", "пудель",
    "такса", "корги", "мопс", "бульдог франц",
]
_LARGE_BREEDS = [
    "лабрадор", "ретривер", "немецк", "овчарк", "хаски", "маламут",
    "самоед", "доберман", "боксёр", "ротвейлер", "сенбернар",
    "водолаз", "дог", "ирланд", "голден", "бордер",
]


def detect_size(breed: str) -> str:
    b = breed.lower()
    if any(s in b for s in _SMALL_BREEDS):
        return "small"
    if any(s in b for s in _LARGE_BREEDS):
        return "large"
    return "medium"


def detect_animal_type(text: str) -> Optional[str]:
    t = text.lower()
    if any(w in t for w in ["собак", "пёс", "пес", "щенок", "dog"]):
        return "dog"
    if any(w in t for w in ["кошк", "кот", "котёнок", "котенок", "cat"]):
        return "cat"
    return None
