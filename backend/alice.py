"""
Яндекс Алиса — обработчик навыка «Алиса Запись».

КОНЦЕПЦИЯ: Алиса — персональный ассистент пользователя.
Пользователь говорит своей Алисе («запиши меня в груминг на пятницу»),
Алиса знает его имя из профиля Яндекса и действует от его лица.

Изменения по сравнению с предыдущей версией:
- Приветствие от лица ассистента, не салона
- Имя клиента берётся из профиля Яндекса (session.user.username) или хранится в state
- Шаг S_BOOK_CLIENT убран из основного флоу — имя уже известно
- При отмене/переносе сразу ищем запись по имени пользователя, не спрашиваем
- Реплики переформулированы на «я запишу тебя», «твоя запись» и т.п.
- Добавлен S_SETUP_NAME — единоразовый ввод имени при первом использовании
"""
from __future__ import annotations
from datetime import date, datetime, timedelta
from typing import Any, Optional

from sqlalchemy.orm import Session

import crud
import intent as I
import schemas

# ─────────────────────────────────────────────
# Dialog states
# ─────────────────────────────────────────────

S_IDLE = "idle"

# Первичная настройка
S_SETUP_NAME = "setup_name"

# Booking flow
S_BOOK_DATE    = "book_date"
S_BOOK_PET     = "book_pet"
S_BOOK_ANIMAL  = "book_animal"
S_BOOK_BREED   = "book_breed"
S_BOOK_SERVICE = "book_service"
S_BOOK_TIME    = "book_time"
S_BOOK_CONFIRM = "book_confirm"   # S_BOOK_CLIENT убран — имя уже знаем

# Reschedule flow
S_RESCHEDULE_DATE    = "reschedule_date"
S_RESCHEDULE_TIME    = "reschedule_time"
S_RESCHEDULE_CONFIRM = "reschedule_confirm"

# Cancel flow
S_CANCEL_CONFIRM = "cancel_confirm"

# Owner mode
S_OWNER = "owner"
S_OWNER_DELETE_LIST = "owner_delete_list"   # показан список, ждём номер


# ─────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────

def _reply(text: str, state: dict, end_session: bool = False) -> dict:
    return {
        "response": {
            "text": text,
            "tts": text,
            "end_session": end_session,
        },
        "session_state": state,
        "version": "1.0",
    }


def _welcome_state() -> dict:
    return {
        "dialog_state": S_IDLE,
        "user_name": None,        # имя пользователя (клиента салона)
        "booking_data": {},
        "reschedule_data": {},
        "cancel_data": {},
        "mode": "client",
    }


def _slots_text(slots: list[str]) -> str:
    if not slots:
        return "свободных окон нет"
    if len(slots) == 1:
        return f"есть время в {slots[0]}"
    return f"есть время в {', '.join(slots[:-1])} и в {slots[-1]}"


def _pick_slot(slots: list[str], text: str) -> Optional[str]:
    parsed = I.parse_time(text)
    if parsed:
        if parsed in slots:
            return parsed
        for s in slots:
            if s >= parsed:
                return s
    if any(w in text.lower() for w in ["перв", "раньше", "пораньше"]):
        return slots[0] if slots else None
    if any(w in text.lower() for w in ["послед", "позже", "попозже"]):
        return slots[-1] if slots else None
    if len(slots) == 1:
        return slots[0]
    return None


def _service_size_map(size: str, services: list) -> list:
    if size == "small":
        return [s for s in services if "крупн" not in s.name.lower()]
    if size == "large":
        return [s for s in services if "малой" not in s.name.lower() and "маленьк" not in s.name.lower()]
    return services


def _match_service(text: str, services: list) -> Optional[Any]:
    t = text.lower()

    # 1. Прямое совпадение по имени услуги (полное или частичное)
    #    Сначала ищем наиболее длинное совпадение, чтобы "стрижка крупная"
    #    не перебивалась просто "стрижкой"
    best = None
    best_len = 0
    for s in services:
        name_lc = s.name.lower()
        # Проверяем, содержит ли текст значимую часть имени услуги
        # (берём слова длиннее 3 букв, чтобы игнорировать предлоги)
        words = [w for w in name_lc.split() if len(w) > 3]
        matched_words = sum(1 for w in words if w in t or any(w.startswith(tw[:4]) for tw in t.split() if len(tw) > 3))
        if matched_words > 0 and matched_words >= best_len:
            best_len = matched_words
            best = s
    if best:
        return best

    # 2. Фоллбэк: категорийные ключевые слова
    for kws, category in [
        (["полный", "комплекс", "всё", "все"],   "комплекс"),
        (["стрижк", "подстрич"],                  "стрижк"),
        (["мытьё", "мыть", "купание", "помыть"],  "мытьё"),
        (["расчёска", "расческа"],                "расчёс"),
        (["лап", "коготки", "когти"],             "лап"),
    ]:
        if any(k in t for k in kws):
            for s in services:
                if category in s.name.lower():
                    return s
    return None


def _format_date_ru(d: date) -> str:
    months = [
        "", "января", "февраля", "марта", "апреля", "мая", "июня",
        "июля", "августа", "сентября", "октября", "ноября", "декабря",
    ]
    days = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
    return f"{days[d.weekday()]}, {d.day} {months[d.month]}"


def _extra_summary(bd: dict) -> str:
    parts = []
    if bd.get("pet_name"):
        parts.append(bd["pet_name"])
    if bd.get("breed"):
        parts.append(bd["breed"])
    return ", ".join(parts) if parts else ""


def _get_user_name(session: dict, state: dict) -> Optional[str]:
    """
    Получаем имя пользователя в порядке приоритета:
    1. Уже сохранено в state (из предыдущих сессий)
    2. username из профиля Яндекса (если авторизован и указан)
    3. None → запросим через S_SETUP_NAME
    """
    if state.get("user_name"):
        return state["user_name"]
    # Яндекс может передавать display_name или username
    user = session.get("user", {})
    username = user.get("username") or user.get("display_name")
    if username:
        return username.split()[0].capitalize()  # берём первое слово (имя)
    return None


# ─────────────────────────────────────────────
# Main handler
# ─────────────────────────────────────────────

def handle_alice_request(body: dict, db: Session) -> dict:
    session   = body.get("session", {})
    request   = body.get("request", {})
    raw_state = body.get("state", {}).get("session", {})

    utterance: str      = request.get("command", "") or request.get("original_utterance", "")
    is_new_session: bool = session.get("new", False)

    user_id = session.get("user", {}).get("user_id", "")
    is_owner_user = user_id == "owner"

    # ── Новая сессия ──────────────────────────────────────────────────
    if is_new_session or not raw_state:
        if is_owner_user:
            state = _welcome_state()
            state["dialog_state"] = S_OWNER
            state["mode"] = "owner"
            return _reply(
                "Режим администратора. Спросите: «записи на сегодня», «выручка», "
                "«свободные окна», «отмени запись Марины» или «новая запись».",
                state,
            )

        state = _welcome_state()
        user_name = _get_user_name(session, state)

        if user_name:
            state["user_name"] = user_name
            return _reply(
                f"Слушаю, {user_name}. Записать тебя куда-нибудь, узнать цены или перенести запись?",
                state,
            )
        else:
            # Первый запуск — не знаем имя
            state["dialog_state"] = S_SETUP_NAME
            return _reply(
                "Привет! Как тебя зовут? Буду записывать тебя под этим именем.",
                state,
            )

    state: dict = raw_state.copy()
    ds  = state.get("dialog_state", S_IDLE)
    bd  = state.get("booking_data", {})
    rd  = state.get("reschedule_data", {})
    cd  = state.get("cancel_data", {})

    # Имя пользователя — обновляем из профиля если появилось
    user_name = _get_user_name(session, state)
    if user_name:
        state["user_name"] = user_name

    # Владелец принудительно в owner-стейт
    if is_owner_user and ds == S_IDLE:
        ds = S_OWNER
        state["dialog_state"] = S_OWNER
        state["mode"] = "owner"

    services = crud.get_services(db)

    # ─── СБРОС ДИАЛОГА — перехватываем из любого состояния ────────────
    # Фразы «стоп», «сброс», «начать заново» и т.п. сбрасывают диалог
    # в S_IDLE, кроме:
    #   • S_IDLE и S_SETUP_NAME — там сброс бессмысленен;
    #   • режима владельца (owner) — у него свои команды выхода.
    _NON_RESETTABLE = {S_IDLE, S_SETUP_NAME}
    if ds not in _NON_RESETTABLE and state.get("mode") != "owner" and I.is_reset(utterance):
        prev_state = ds
        state["dialog_state"] = S_IDLE
        state["booking_data"]    = {}
        state["reschedule_data"] = {}
        state["cancel_data"]     = {}
        state.pop("owner_delete_list", None)
        state.pop("owner_delete_data", None)
        uname = state.get("user_name", "")
        greeting = f"{uname}, начнём сначала. " if uname else "Начнём сначала. "
        return _reply(
            greeting + "Что хочешь сделать? Записать тебя, перенести или узнать цены?",
            state,
        )


    if ds == S_SETUP_NAME:
        name = utterance.strip().capitalize()
        if len(name) < 2:
            return _reply("Не расслышала. Как тебя зовут?", state)
        state["user_name"] = name
        state["dialog_state"] = S_IDLE
        return _reply(
            f"Запомнила, {name}. Куда записать или что узнать?",
            state,
        )

    # ─── IDLE — определяем намерение ──────────────────────────────────
    if ds == S_IDLE:
        intent = I.detect_intent(utterance)
        uname  = state.get("user_name", "")

        if intent == "owner_mode":
            state["dialog_state"] = S_OWNER
            state["mode"] = "owner"
            return _reply(
                "Режим администратора активирован. «Записи на сегодня», «выручка», «свободные окна»?",
                state,
            )

        if intent == "book":
            state["booking_data"] = {}
            bd = {}

            # Пробуем вытащить дату, время, услугу и питомца прямо из первой фразы
            d   = I.parse_date(utterance)
            t   = I.parse_time(utterance)
            svc = _match_service(utterance, services)
            pet_name = None
            animal   = I.detect_animal_type(utterance)

            if d:
                bd["date"] = d.isoformat()
            if t:
                bd["hint_time"] = t   # будет использован при выборе слота
            if svc:
                bd["service_id"]       = svc.id
                bd["service_name"]     = svc.name
                bd["service_price"]    = svc.price
                bd["service_duration"] = svc.duration_min
            if animal:
                bd["animal_type"] = animal

            state["booking_data"] = bd

            # Решаем с какого шага начинать
            if d and svc and uname:
                # Дата и услуга известны — сразу к питомцу
                state["dialog_state"] = S_BOOK_PET
                return _reply(
                    f"Окей, {svc.name} в {_format_date_ru(d)}. Как зовут питомца?",
                    state,
                )
            if d and uname:
                state["dialog_state"] = S_BOOK_PET
                return _reply(
                    f"{_format_date_ru(d)} — понял. Как зовут питомца?",
                    state,
                )
            if not d:
                state["dialog_state"] = S_BOOK_DATE
                return _reply("На какую дату?", state)

            state["dialog_state"] = S_BOOK_PET
            return _reply("Как зовут питомца?", state)

        if intent == "reschedule":
            uname = state.get("user_name", "")
            if not uname:
                state["dialog_state"] = S_SETUP_NAME
                return _reply("Как тебя зовут? Найду твою запись.", state)

            # Ищем запись по имени пользователя
            client = crud.find_client_by_name(db, uname)
            if client:
                import models as _m
                appt = crud.find_latest_appointment_by_client(db, client.id)
                if appt:
                    svc = db.get(_m.Service, appt.service_id)
                    rd = {
                        "client_name":      client.name,
                        "client_id":        client.id,
                        "appointment_id":   appt.id,
                        "service_duration": svc.duration_min if svc else 60,
                        "service_name":     svc.name if svc else "услуга",
                    }
                    state["reschedule_data"] = rd
                    state["dialog_state"]    = S_RESCHEDULE_DATE
                    return _reply(
                        f"Нашла: {appt.datetime_slot.strftime('%d.%m')} в "
                        f"{appt.datetime_slot.strftime('%H:%M')}, {rd['service_name']}. "
                        "На какую дату перенести?",
                        state,
                    )
                state["dialog_state"] = S_IDLE
                return _reply(f"Активных записей не нашла. Записать тебя заново?", state)

            state["dialog_state"] = S_IDLE
            return _reply("Тебя нет в базе салона. Сначала запишись.", state)

        if intent == "cancel":
            uname = state.get("user_name", "")
            if not uname:
                state["dialog_state"] = S_SETUP_NAME
                return _reply("Как тебя зовут? Найду твою запись.", state)

            client = crud.find_client_by_name(db, uname)
            if client:
                appt = crud.find_latest_appointment_by_client(db, client.id)
                if appt:
                    enriched = crud.get_appointment(db, appt.id)
                    cd = {
                        "client_name":    client.name,
                        "appointment_id": appt.id,
                        "appt_dt":        appt.datetime_slot.strftime("%d.%m в %H:%M"),
                        "appt_svc":       enriched.service_name if enriched else "услуга",
                    }
                    state["cancel_data"]  = cd
                    state["dialog_state"] = S_CANCEL_CONFIRM
                    return _reply(
                        f"Твоя запись: {cd['appt_dt']}, {cd['appt_svc']}. "
                        "Отменить?",
                        state,
                    )
                state["dialog_state"] = S_IDLE
                return _reply("Активных записей нет. Записать тебя?", state)

            state["dialog_state"] = S_IDLE
            return _reply("Тебя нет в базе салона. Сначала запишись.", state)

        if intent == "price":
            if not services:
                return _reply("В салоне пока нет услуг.", state)
            lines = [f"{s.name} — {s.price} руб. ({s.duration_min} мин.)" for s in services]
            return _reply("Вот цены в «Белках»:\n" + "\n".join(lines) + "\nЗаписать тебя?", state)

        if intent == "schedule":
            target = date.today()
            if "завтра" in utterance.lower():
                target = date.today() + timedelta(days=1)
            uname = state.get("user_name", "")
            if uname:
                client = crud.find_client_by_name(db, uname)
                if client:
                    appt = crud.find_latest_appointment_by_client(db, client.id)
                    if appt:
                        d_str    = appt.datetime_slot.strftime("%d.%m в %H:%M")
                        enriched = crud.get_appointment(db, appt.id)
                        svc_name = enriched.service_name if enriched else "услуга"
                        return _reply(
                            f"Ближайшая запись: {d_str}, {svc_name}.",
                            state,
                        )
                    return _reply("Записей нет. Записать тебя?", state)
            return _reply("Записей нет. Записать тебя?", state)

        return _reply(
            "Не поняла. Скажи, например: «запиши меня на стрижку в пятницу», "
            "«перенеси мою запись» или «сколько стоит мытьё».",
            state,
        )

    # ─── BOOKING FLOW ──────────────────────────────────────────────────

    if ds == S_BOOK_DATE:
        d = I.parse_date(utterance)
        if not d:
            return _reply(
                "Не понял дату. Скажи, например: «в субботу», «завтра» или «16 июня».",
                state,
            )
        bd["date"] = d.isoformat()
        state["booking_data"] = bd
        state["dialog_state"] = S_BOOK_PET
        return _reply(f"{_format_date_ru(d)} — понял. Как зовут питомца?", state)

    if ds == S_BOOK_PET:
        pet_name = utterance.strip().capitalize()
        bd["pet_name"] = pet_name
        animal = I.detect_animal_type(utterance)
        if animal:
            bd["animal_type"] = animal
            state["booking_data"] = bd
            state["dialog_state"] = S_BOOK_BREED
            return _reply(f"{pet_name} — понял. Какая порода?", state)
        state["booking_data"] = bd
        state["dialog_state"] = S_BOOK_ANIMAL
        return _reply(f"{pet_name} — собака или кошка?", state)

    if ds == S_BOOK_ANIMAL:
        animal = I.detect_animal_type(utterance)
        if not animal:
            return _reply("Не понял. Скажи «собака» или «кошка».", state)
        bd["animal_type"] = animal
        state["booking_data"] = bd
        state["dialog_state"] = S_BOOK_BREED
        return _reply("Порода?", state)

    if ds == S_BOOK_BREED:
        breed = utterance.strip().capitalize()
        bd["breed"] = breed
        size = I.detect_size(breed)
        bd["size"] = size
        state["booking_data"] = bd
        state["dialog_state"] = S_BOOK_SERVICE

        relevant = _service_size_map(size, services)
        size_label = {"small": "маленькая", "large": "крупная", "medium": "средняя"}.get(size, "")
        lines_svc = chr(10).join(
            f"{i}. {s.name} — {s.price} руб."
            for i, s in enumerate(relevant, 1)
        )
        return _reply(
            f"{breed}, {size_label} порода — понял. Что делаем?" + chr(10) + lines_svc,
            state,
        )

    if ds == S_BOOK_SERVICE:
        import re as _re2
        relevant = _service_size_map(bd.get("size", "medium"), services)
        svc = _match_service(utterance, relevant)
        if not svc:
            # Попробуем выбор по номеру
            _word_num2 = {
                "первый": 1, "первую": 1, "первое": 1, "один": 1, "одну": 1,
                "второй": 2, "вторую": 2, "второе": 2, "два": 2,
                "третий": 3, "третью": 3, "третье": 3, "три": 3,
                "четвёртый": 4, "четвёртую": 4, "четыре": 4,
                "пятый": 5, "пятую": 5, "пять": 5,
            }
            mn = _re2.search(r"\b(\d+)\b", utterance)
            num = int(mn.group(1)) if mn else None
            if num is None:
                for w, n in _word_num2.items():
                    if w in utterance.lower():
                        num = n
                        break
            if num and 1 <= num <= len(relevant):
                svc = relevant[num - 1]

        if not svc:
            lines = "\n".join(
                f"{i}. {s.name} — {s.price} руб. ({s.duration_min} мин.)"
                for i, s in enumerate(relevant, 1)
            )
            return _reply(
                f"Выбери услугу — назови название или номер:\n{lines}",
                state,
            )

        bd["service_id"]       = svc.id
        bd["service_name"]     = svc.name
        bd["service_price"]    = svc.price
        bd["service_duration"] = svc.duration_min
        state["booking_data"]  = bd
        state["dialog_state"]  = S_BOOK_TIME

        target_d = date.fromisoformat(bd["date"])
        slots = crud.get_free_slots(db, target_d, svc.duration_min)
        bd["available_slots"] = slots
        state["booking_data"] = bd

        if not slots:
            state["dialog_state"] = S_BOOK_DATE
            return _reply(
                f"На {_format_date_ru(target_d)} в салоне уже нет мест для этой услуги. "
                "Назови другую дату.",
                state,
            )

        # Если пользователь уже называл время — пробуем сразу подобрать слот
        if bd.get("hint_time"):
            chosen = _pick_slot(slots, bd["hint_time"])
            if chosen:
                bd["time"] = chosen
                state["booking_data"] = bd
                state["dialog_state"] = S_BOOK_CONFIRM
                uname = state.get("user_name", "")
                target_d2 = date.fromisoformat(bd["date"])
                extra = _extra_summary(bd)
                name_part = f"{uname}, " if uname else ""
                return _reply(
                    f"Итого: {name_part}{extra}, "
                    f"{bd['service_name']}, {_format_date_ru(target_d2)} в {chosen}. "
                    f"Цена — {bd['service_price']} руб. Записать?",
                    state,
                )

        return _reply(
            f"На {_format_date_ru(target_d)} {_slots_text(slots[:4])}. "
            "Какое время?",
            state,
        )

    if ds == S_BOOK_TIME:
        slots = bd.get("available_slots", [])
        chosen = _pick_slot(slots, utterance)
        if not chosen:
            return _reply(
                f"Доступные слоты: {', '.join(slots[:4])}. Выбери время.",
                state,
            )
        bd["time"] = chosen
        state["booking_data"] = bd
        state["dialog_state"] = S_BOOK_CONFIRM

        uname    = state.get("user_name", "")
        target_d = date.fromisoformat(bd["date"])
        extra    = _extra_summary(bd)
        name_part = f"{uname}, " if uname else ""
        return _reply(
            f"Итого: {name_part}{extra}, "
            f"{bd.get('service_name', '')}, {_format_date_ru(target_d)} в {chosen}. "
            f"Цена — {bd.get('service_price', 0)} руб. Записать?",
            state,
        )

    if ds == S_BOOK_CONFIRM:
        if I.is_no(utterance):
            state["dialog_state"] = S_IDLE
            state["booking_data"] = {}
            return _reply("Ладно, отменяю. Скажи, если передумаешь.", state)

        if I.is_yes(utterance):
            uname   = state.get("user_name", "")
            client_name = uname or bd.get("client_name", "Клиент")
            target_dt = datetime.fromisoformat(bd["date"] + "T" + bd["time"])
            data = schemas.AppointmentCreate(
                client_name=client_name,
                service_id=bd["service_id"],
                datetime_slot=target_dt,
                extra_data={
                    "pet_name":    bd.get("pet_name"),
                    "animal_type": bd.get("animal_type"),
                    "breed":       bd.get("breed"),
                    "size":        bd.get("size"),
                },
                created_via="alice",
            )
            crud.create_appointment(db, data)
            state["dialog_state"] = S_IDLE
            state["booking_data"] = {}
            target_d = date.fromisoformat(bd["date"])
            return _reply(
                f"Записала. {_format_date_ru(target_d)} в {bd['time']} — в календарь.",
                state,
            )

        return _reply("Скажи «да» — записать, «нет» — отменить.", state)

    # ─── RESCHEDULE FLOW ───────────────────────────────────────────────

    if ds == S_RESCHEDULE_DATE:
        d = I.parse_date(utterance)
        t = I.parse_time(utterance)
        if not d:
            return _reply(
                "Не понял дату. Скажи, например: «на субботу», «завтра» или «16 июня».",
                state,
            )
        rd["new_date"] = d.isoformat()
        dur = rd.get("service_duration", 60)
        slots = crud.get_free_slots(db, d, dur)
        rd["available_slots"]    = slots
        state["reschedule_data"] = rd

        if t:
            chosen = t if t in slots else _pick_slot(slots, utterance)
            if chosen:
                rd["new_time"] = chosen
                state["dialog_state"] = S_RESCHEDULE_CONFIRM
                state["reschedule_data"] = rd
                return _reply(
                    f"Перенесу на {_format_date_ru(d)} в {chosen}. Подтвердить?",
                    state,
                )

        if not slots:
            state["dialog_state"] = S_RESCHEDULE_DATE
            return _reply(
                f"На {_format_date_ru(d)} в салоне нет мест. Другая дата?",
                state,
            )

        state["dialog_state"] = S_RESCHEDULE_TIME
        shown = slots[:5]
        return _reply(
            f"На {_format_date_ru(d)}: {', '.join(shown)}"
            + (" и другие" if len(slots) > 5 else "") + ". Какое время?",
            state,
        )

    if ds == S_RESCHEDULE_TIME:
        slots = rd.get("available_slots", [])
        t = I.parse_time(utterance)
        chosen = None

        if t and t in slots:
            chosen = t
        elif t:
            for s in slots:
                if s >= t:
                    chosen = s
                    break
        if not chosen:
            chosen = _pick_slot(slots, utterance)

        if not chosen:
            return _reply(
                f"Не расслышала время. Свободно: {', '.join(slots[:5])}.",
                state,
            )

        rd["new_time"] = chosen
        state["reschedule_data"] = rd
        state["dialog_state"]    = S_RESCHEDULE_CONFIRM
        d = date.fromisoformat(rd["new_date"])
        return _reply(
            f"Перенесу на {_format_date_ru(d)} в {chosen}. Подтвердить?",
            state,
        )

    if ds == S_RESCHEDULE_CONFIRM:
        if I.is_no(utterance):
            state["dialog_state"] = S_RESCHEDULE_DATE
            return _reply("Хорошо, другая дата или время?", state)
        if I.is_yes(utterance):
            new_dt = datetime.fromisoformat(rd["new_date"] + "T" + rd["new_time"])
            crud.update_appointment(
                db, rd["appointment_id"],
                schemas.AppointmentUpdate(datetime_slot=new_dt, status="confirmed"),
            )
            state["dialog_state"]    = S_IDLE
            state["reschedule_data"] = {}
            d = date.fromisoformat(rd["new_date"])
            return _reply(
                f"Перенесла. {_format_date_ru(d)} в {rd['new_time']} — запись обновлена.",
                state,
            )
        return _reply("«Да» — подтвердить, «нет» — выбрать другое время.", state)

    # ─── CANCEL FLOW ───────────────────────────────────────────────────

    if ds == S_CANCEL_CONFIRM:
        if I.is_no(utterance):
            state["dialog_state"] = S_IDLE
            return _reply("Ладно, оставляю как есть.", state)
        if I.is_yes(utterance):
            crud.cancel_appointment(db, cd["appointment_id"])
            state["dialog_state"] = S_IDLE
            state["cancel_data"]  = {}
            return _reply(
                "Отменила. Если захочешь снова записаться — скажи.",
                state,
            )
        return _reply("«Да» — отменить, «нет» — оставить.", state)

    # ─── OWNER MODE ─────────────────────────────────────────────────────

    if ds == S_OWNER:
        t = utterance.lower()

        if any(kw in t for kw in ["выход", "клиентский режим", "режим клиента"]) and not is_owner_user:
            state["dialog_state"] = S_IDLE
            state["mode"] = "client"
            return _reply("Переключаю на режим клиента.", state)

        target = I.parse_date(utterance) or (
            date.today() + timedelta(days=1) if "завтра" in t else date.today()
        )

        if any(kw in t for kw in ["записи", "расписание", "что у меня", "план", "кто", "список"]):
            summary = crud.get_dashboard(db, target)
            active = [a for a in summary.appointments if a.status != "cancelled"]
            if not active:
                slots_hint = f" Свободные слоты: {', '.join(summary.free_slots[:3])}." if summary.free_slots else ""
                return _reply(f"На {_format_date_ru(target)} записей нет.{slots_hint}", state)
            lines = []
            for a in active:
                pet   = a.extra_data.get("pet_name", "")
                breed = a.extra_data.get("breed", "")
                lines.append(
                    f"{a.datetime_slot.strftime('%H:%M')} — {a.client_name}"
                    + (f" ({pet}, {breed})" if pet and breed else f" ({pet})" if pet else "")
                    + f", {a.service_name}, {a.service_price} руб."
                )
            n     = len(active)
            decl  = "запись" if n == 1 else "записи" if 2 <= n <= 4 else "записей"
            result = (
                f"На {_format_date_ru(target)} {n} {decl}:\n"
                + "\n".join(lines)
                + f"\nВыручка — {summary.expected_revenue} руб."
            )
            if summary.free_slots:
                result += f" Свободно: {', '.join(summary.free_slots[:4])}."
            return _reply(result, state)

        if any(kw in t for kw in ["выручка", "деньги", "заработок", "доход", "сколько заработ"]):
            summary = crud.get_dashboard(db, target)
            return _reply(
                f"Выручка на {_format_date_ru(target)}: {summary.expected_revenue} руб. "
                f"Записей: {summary.total_appointments}.",
                state,
            )

        if any(kw in t for kw in ["свободн", "окна", "слоты", "время есть", "когда можно"]):
            slots = crud.get_free_slots(db, target, 60)
            if not slots:
                return _reply(f"На {_format_date_ru(target)} свободных окон нет.", state)
            return _reply(f"Свободно на {_format_date_ru(target)}: {', '.join(slots)}.", state)

        if any(kw in t for kw in ["следующ", "ближайш", "кто следующий", "кто дальше"]):
            summary = crud.get_dashboard(db, date.today())
            nx = summary.next_appointment
            if not nx:
                return _reply("Ближайших записей нет.", state)
            pet = nx.extra_data.get("pet_name", "")
            return _reply(
                f"Следующий клиент: {nx.client_name}"
                + (f" с {pet}" if pet else "")
                + f", {nx.service_name}, {nx.datetime_slot.strftime('%d.%m в %H:%M')}.",
                state,
            )

        if any(kw in t for kw in ["отмени", "отменить", "удали", "удалить", "убери", "убрать", "удали запись", "убери запись"]):
            # Показываем нумерованный список активных записей на сегодня и ближайшие дни
            from datetime import date as _date
            target_del = I.parse_date(utterance) or _date.today()
            summary = crud.get_dashboard(db, target_del)
            active = [a for a in summary.appointments if a.status not in ("cancelled",)]
            if not active:
                # Попробуем завтра
                tomorrow = _date.today() + timedelta(days=1)
                summary2 = crud.get_dashboard(db, tomorrow)
                active = [a for a in summary2.appointments if a.status not in ("cancelled",)]
            if not active:
                return _reply("Активных записей нет — удалять нечего.", state)

            lines = []
            appt_index = []
            for i, a in enumerate(active, 1):
                pet = a.extra_data.get("pet_name", "")
                lines.append(
                    f"{i}. {a.datetime_slot.strftime('%d.%m %H:%M')} — {a.client_name}"
                    + (f" ({pet})" if pet else "")
                    + f", {a.service_name}"
                )
                appt_index.append(a.id)

            state["owner_delete_list"] = appt_index
            state["dialog_state"] = S_OWNER_DELETE_LIST
            return _reply(
                "Какую запись удалить? Назови номер:\n" + "\n".join(lines),
                state,
            )

        if any(kw in t for kw in ["новая запись", "запиши клиента", "добавь запись", "запись вручную"]):
            state["dialog_state"] = S_BOOK_DATE
            state["booking_data"] = {"created_via": "owner"}
            return _reply("Хорошо, создаём запись вручную. На какую дату?", state)

        if any(kw in t for kw in ["выходной", "нерабочий", "закрыт", "выходные"]):
            d = I.parse_date(utterance)
            day_names = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
            if d:
                biz = crud.get_business(db)
                days_off = biz.days_off or []
                dn = day_names[d.weekday()]
                if dn not in days_off:
                    days_off.append(dn)
                    crud.update_business(db, schemas.BusinessUpdate(days_off=days_off))
                    return _reply(f"Поставил выходной на {_format_date_ru(d)} ({dn}).", state)
                else:
                    return _reply(f"{_format_date_ru(d)} уже выходной.", state)
            return _reply("Уточни дату выходного, например: «выходной в воскресенье».", state)

        if any(kw in t for kw in ["клиент", "сколько клиент", "база клиентов"]):
            clients = crud.get_clients(db)
            total = len(clients)
            top = sorted(clients, key=lambda c: c.appointment_count, reverse=True)[:3]
            top_str = ", ".join(f"{c.name} ({c.appointment_count} раз)" for c in top)
            return _reply(
                f"В базе {total} клиентов. Чаще всего приходят: {top_str}.",
                state,
            )

        return _reply(
            "Режим администратора. Скажи: «записи на сегодня», «выручка», «свободные окна», "
            "«отмени запись Марины» или «новая запись».",
            state,
        )

    # ─── OWNER DELETE LIST — ждём номер записи ───────────────────────────

    if ds == S_OWNER_DELETE_LIST:
        import re as _re
        appt_index = state.get("owner_delete_list", [])

        # Пробуем вытащить число из фразы
        m = _re.search(r"\b(\d+)\b", utterance)
        num = int(m.group(1)) if m else None

        # Слова-числа
        _word_num = {
            "один": 1, "первый": 1, "первую": 1, "первая": 1,
            "два": 2, "второй": 2, "вторую": 2, "вторая": 2,
            "три": 3, "третий": 3, "третью": 3, "третья": 3,
            "четыре": 4, "четвёртый": 4, "четвёртую": 4,
            "пять": 5, "пятый": 5, "пятую": 5,
        }
        if num is None:
            t_low = utterance.lower()
            for w, n in _word_num.items():
                if w in t_low:
                    num = n
                    break

        if I.is_no(utterance) or any(kw in utterance.lower() for kw in ["отмена", "стоп", "выход"]):
            state["dialog_state"] = S_OWNER
            state.pop("owner_delete_list", None)
            return _reply("Хорошо, ничего не удаляю.", state)

        if num is None or num < 1 or num > len(appt_index):
            shown = len(appt_index)
            return _reply(f"Назови номер от 1 до {shown}, или скажи «отмена».", state)

        appt_id = appt_index[num - 1]
        enriched = crud.get_appointment(db, appt_id)
        if not enriched:
            state["dialog_state"] = S_OWNER
            state.pop("owner_delete_list", None)
            return _reply("Запись не найдена — возможно, уже удалена.", state)

        # Сохраняем выбор и просим подтверждение
        state["owner_delete_data"] = {
            "appt_id": appt_id,
            "label": (
                f"{enriched.datetime_slot.strftime('%d.%m в %H:%M')}, "
                f"{enriched.client_name}, {enriched.service_name}"
            ),
        }
        state["dialog_state"] = "owner_delete_confirm"
        return _reply(
            f"Удалить запись: {state['owner_delete_data']['label']}? "
            "Это действие нельзя отменить.",
            state,
        )

    # ─── OWNER DELETE CONFIRM ────────────────────────────────────────────

    if ds == "owner_delete_confirm":
        odd = state.get("owner_delete_data", {})
        if I.is_yes(utterance):
            crud.delete_appointment(db, odd["appt_id"])
            state["dialog_state"] = S_OWNER
            state.pop("owner_delete_data", None)
            state.pop("owner_delete_list", None)
            return _reply(f"Удалено: {odd.get('label', '')}.", state)
        if I.is_no(utterance):
            state["dialog_state"] = S_OWNER
            state.pop("owner_delete_data", None)
            state.pop("owner_delete_list", None)
            return _reply("Хорошо, запись оставляю.", state)
        return _reply("«Да» — удалить безвозвратно, «нет» — отменить.", state)

    # ─── OWNER CANCEL WHO (устаревший, оставлен для совместимости) ──────────────────────────────────────────────

    if ds == "owner_cancel_who":
        name   = utterance.strip()
        client = crud.find_client_by_name(db, name)
        if not client:
            return _reply(f"Клиент «{name}» не найден. Попробуй другое имя.", state)
        appt = crud.find_latest_appointment_by_client(db, client.id)
        if not appt:
            state["dialog_state"] = S_OWNER
            return _reply(f"У {client.name} нет активных записей.", state)
        state["owner_cancel_data"] = {"appt_id": appt.id, "client_name": client.name}
        state["dialog_state"] = "owner_cancel_confirm"
        return _reply(
            f"Отменяем: {client.name}, {appt.datetime_slot.strftime('%d.%m в %H:%M')}, "
            f"{appt.service_name}. Подтвердить?",
            state,
        )

    # ─── OWNER CANCEL CONFIRM ─────────────────────────────────────────────

    if ds == "owner_cancel_confirm":
        ocd = state.get("owner_cancel_data", {})
        if I.is_yes(utterance):
            crud.cancel_appointment(db, ocd["appt_id"])
            state["dialog_state"] = S_OWNER
            state["owner_cancel_data"] = {}
            return _reply(f"Запись {ocd.get('client_name', '')} отменена.", state)
        if I.is_no(utterance):
            state["dialog_state"] = S_OWNER
            state["owner_cancel_data"] = {}
            return _reply("Хорошо, оставляем запись без изменений.", state)
        return _reply("Скажи «да» для отмены или «нет» для сохранения.", state)

    # ─── Fallback ─────────────────────────────────────────────────────────

    state["dialog_state"] = S_IDLE
    return _reply(
        "Не поняла. Скажи, например: «запиши меня на стрижку в пятницу» "
        "или «отмени мою запись».",
        state,
    )
