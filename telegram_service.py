import threading
from html import escape

import telebot
from telebot import types


class TelegramService:
    """Telegram Long Polling, интерактивный журнал и обновление закрепа."""

    PAGE_SIZE = 5
    MAX_MESSAGE_LENGTH = 3900
    DIVIDER = "✦ ━━━━━━━━━━━━━━━━━━━━━ ✦"

    def __init__(self, token: str, chat_id: int, database=None, on_status=None):
        self.chat_id = int(chat_id)
        self.database = database
        self.on_status = on_status
        self.bot = telebot.TeleBot(token, parse_mode="HTML", threaded=True)
        self._polling_thread = None
        self._polling_started = False
        self._stop_event = threading.Event()
        self._snapshot_lock = threading.Lock()
        self._handlers_registered = False

    def _status(self, text):
        if self.on_status:
            try:
                self.on_status(text)
            except Exception:
                pass

    @staticmethod
    def validate_connection(token: str, chat_id: int):
        bot = telebot.TeleBot(token)
        me = bot.get_me()
        chat = bot.get_chat(int(chat_id))
        return me, chat

    @staticmethod
    def _status_emoji(status):
        return {
            "Активен": "🟢", "Выполнен": "🏆", "Выполнено": "🏆",
            "Провален": "💀", "Заброшен": "📜", "Скрыт": "🔒",
        }.get(status, "⚪")

    @staticmethod
    def _visible(quest):
        return quest.get("status") != "Скрыт" and bool(quest.get("visible_to_players", 1)) and not quest.get("deleted_at")

    def _get_quests(self):
        if self.database is None:
            return []
        return [q for q in self.database.get_all_quests() if self._visible(q)]

    def _format_quest(self, quest):
        title = escape(str(quest.get("title") or "Безымянное задание"))
        description = escape(str(quest.get("description") or ""))
        status = escape(str(quest.get("status") or "Активен"))
        rewards = escape(str(quest.get("rewards") or ""))
        parts = [
            f"{self.DIVIDER}",
            f"📜 <b>ЗАПИСЬ ИЗ ЛЕТОПИСИ · #{quest['id']}</b>",
            f"<b>{title}</b>",
            f"{self._status_emoji(quest.get('status'))} <b>Состояние:</b> {status}",
        ]
        if description:
            parts.extend(["", "🖋 <b>Суть поручения</b>", description])
        meta = []
        for label, key in (("Категория", "category"), ("Приоритет", "priority"), ("Заказчик", "npc"), ("Место", "location"), ("Срок", "due_date")):
            if quest.get(key): meta.append(f"<b>{label}:</b> {escape(str(quest[key]))}")
        if meta: parts.extend(["", *meta])
        stages = self.database.get_stages(quest["id"]) if self.database and hasattr(self.database, "get_stages") else []
        if stages:
            completed = sum(bool(stage.get("is_completed")) for stage in stages)
            parts.extend(["", f"🧭 <b>Этапы:</b> {completed}/{len(stages)}"])
            for stage in stages:
                mark = "☑" if stage.get("is_completed") else "▫"
                parts.append(f"{mark} {escape(str(stage.get('title') or ''))}")
        if rewards:
            parts.extend(["", "💰 <b>Обещанная награда</b>", rewards])
        parts.extend(["", f"<i>Последняя запись: {escape(str(quest.get('updated_at') or '—'))}</i>", self.DIVIDER])
        return "\n".join(parts)

    def notify_event(self, title, detail):
        """Отправляет короткое уведомление о событии кампании."""
        text = f"🔔 <b>{escape(str(title))}</b>\n{escape(str(detail))}"
        return self.bot.send_message(self.chat_id, text)

    def send_quest(self, quest: dict):
        if not self._visible(quest):
            raise ValueError("Скрытые квесты нельзя отправлять игрокам.")
        return self.bot.send_message(self.chat_id, self._format_quest(quest))

    def _format_snapshot(self, quests):
        from datetime import datetime
        lines = [
            "✦ <b>ЛЕТОПИСЬ ПРИКЛЮЧЕНИЙ</b> ✦",
            "<i>Хроники вашей кампании</i>",
            self.DIVIDER,
            f"🕯 <i>Последнее обновление: {datetime.now().astimezone().strftime('%d.%m.%Y · %H:%M')}</i>",
            "",
            "<i>«Пусть ни одно деяние героев не канет в забвение»</i>",
            "",
        ]
        groups = [
            ("АКТИВНЫЕ ПОРУЧЕНИЯ", ["Активен"]),
            ("СОВЕРШЁННЫЕ ПОДВИГИ", ["Выполнен", "Выполнено"]),
            ("ПОТЕРЯННЫЕ НАДЕЖДЫ", ["Провален"]),
            ("ОСТАВЛЕННЫЕ ДЕЛА", ["Заброшен"]),
        ]
        total = 0
        for heading, variants in groups:
            group = [q for q in quests if q.get("status") in variants]
            if not group:
                continue
            lines.extend([self.DIVIDER, f"<b>✧ {heading} · {len(group)} ✧</b>", ""])
            for quest in group:
                total += 1
                lines.append(f"<b>◆ #{quest['id']} · {escape(str(quest.get('title') or 'Без названия'))}</b>")
                description = str(quest.get("description") or "").strip()
                if description:
                    # Сдерживаем размер журнала, но не теряем сам квест.
                    description = description[:650] + ("…" if len(description) > 650 else "")
                    lines.append(f"<i>{escape(description)}</i>")
                reward = str(quest.get("rewards") or "").strip()
                if reward:
                    lines.append(f"💰 {escape(reward[:250])}")
                lines.append("")
        known = {status for _, variants in groups for status in variants} | {"Скрыт"}
        other = [q for q in quests if q.get("status") not in known]
        if other:
            lines.extend([self.DIVIDER, f"<b>✧ ПРОЧИЕ ЗАПИСИ · {len(other)} ✧</b>", ""])
            for quest in other:
                total += 1
                lines.append(f"<b>◆ #{quest['id']} · {escape(str(quest.get('title') or 'Без названия'))}</b>")
                if quest.get("description"):
                    lines.append(f"<i>{escape(str(quest['description'])[:650])}</i>")
                lines.append("")
        if total == 0:
            lines.extend(["<i>Пока летопись пуста. Первое приключение ещё впереди…</i>", ""])
        lines.extend([self.DIVIDER, f"<b>Всего открытых записей: {total}</b>", "<i>Используйте /quests, чтобы открыть интерактивный указатель.</i>"])
        result = "\n".join(lines)
        # Telegram измеряет длину HTML-текста в UTF-16 code units, а не Python code points.
        telegram_length = len(result.encode("utf-16-le")) // 2
        if telegram_length > self.MAX_MESSAGE_LENGTH:
            raise ValueError(
                "Летопись превышает безопасный лимит Telegram. Сократи описания квестов или число записей. "
                f"Сейчас: {telegram_length} единиц UTF-16, допустимо примерно {self.MAX_MESSAGE_LENGTH}."
            )
        return result

    @staticmethod
    def _telegram_error_description(error):
        """Возвращает описание ошибки Telegram API, если оно доступно."""
        result = getattr(error, "result_json", None)
        if isinstance(result, dict):
            description = result.get("description")
            if description:
                return str(description).casefold()
        return str(error).casefold()

    @classmethod
    def _is_message_not_modified(cls, error):
        return "message is not modified" in cls._telegram_error_description(error)

    @classmethod
    def _is_snapshot_missing(cls, error):
        """True только для однозначных ответов Telegram, что старого сообщения нет."""
        description = cls._telegram_error_description(error)
        return any(marker in description for marker in (
            "message to edit not found",
            "message to be edited not found",
            "message_id_invalid",
        ))

    def send_snapshot(self, quests=None):
        """Обновляет закреплённую летопись, не создавая копии при временных ошибках."""
        with self._snapshot_lock:
            quests = self._get_quests() if quests is None else [q for q in quests if self._visible(q)]
            text = self._format_snapshot(quests)
            saved_id = self.database.get_setting("snapshot_msg_id") if self.database else None
            message = None

            if saved_id:
                try:
                    message_id = int(saved_id)
                except (TypeError, ValueError) as error:
                    raise RuntimeError(
                        "В настройках кампании сохранён некорректный ID закреплённой летописи. "
                        "Исправьте snapshot_msg_id или удалите его после проверки чата."
                    ) from error
                try:
                    message = self.bot.edit_message_text(
                        chat_id=self.chat_id, message_id=message_id,
                        text=text, parse_mode="HTML"
                    )
                except Exception as error:
                    if self._is_message_not_modified(error):
                        # Текст уже совпадает. Закрепление повторяем, но новое сообщение не создаём.
                        self.bot.pin_chat_message(
                            self.chat_id, message_id, disable_notification=True
                        )
                        self._status("Летопись уже актуальна и закреплена.")
                        return None
                    if not self._is_snapshot_missing(error):
                        # Сеть, права, flood limit и неизвестные ошибки не означают,
                        # что сообщение удалено. Сохраняем старый ID и ждём повтора.
                        raise RuntimeError(
                            "Не удалось обновить существующую летопись. Новое сообщение не создано, "
                            "чтобы не плодить дубликаты. Проверьте Telegram и повторите попытку. "
                            f"Причина: {error}"
                        ) from error
                    # Только явный ответ 'message not found' разрешает создать замену.
                    message = None

            if message is None:
                message = self.bot.send_message(self.chat_id, text, parse_mode="HTML")
                if self.database:
                    self.database.set_setting("snapshot_msg_id", str(message.message_id))

            try:
                self.bot.pin_chat_message(self.chat_id, message.message_id, disable_notification=True)
            except Exception:
                self._status("Летопись отправлена, но не закреплена: проверьте права бота администратора.")
                return message
            self._status("Летопись кампании обновлена и закреплена.")
            return message

    def _build_list(self, filter_status="ALL", page=0):
        quests = self._get_quests()
        if filter_status != "ALL":
            if filter_status == "Выполнен":
                quests = [q for q in quests if q.get("status") in ("Выполнен", "Выполнено")]
            else:
                quests = [q for q in quests if q.get("status") == filter_status]
        pages = max(1, (len(quests) + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        page = max(0, min(int(page), pages - 1))
        chunk = quests[page * self.PAGE_SIZE:(page + 1) * self.PAGE_SIZE]
        labels = {
            "ALL": "📖 Все записи", "Активен": "🟢 Активные",
            "Выполнен": "🏆 Завершённые", "Провален": "💀 Проваленные",
            "Заброшен": "📜 Заброшенные",
        }
        lines = [self.DIVIDER, "✦ <b>УКАЗАТЕЛЬ ЛЕТОПИСИ</b> ✦",
                 f"<i>{labels.get(filter_status, 'Все записи')} · найдено: {len(quests)}</i>", ""]
        if not chunk:
            lines.append("<i>В этом разделе пока нет записей.</i>")
        for quest in chunk:
            lines.append(f"{self._status_emoji(quest.get('status'))} <b>#{quest['id']}</b> · {escape(str(quest.get('title') or '')[:65])}")
        lines.extend(["", "<i>Выберите запись ниже, чтобы открыть подробности.</i>", self.DIVIDER])
        keyboard = types.InlineKeyboardMarkup(row_width=2)
        keyboard.add(
            types.InlineKeyboardButton("🟢 Активные", callback_data="l:Активен:0"),
            types.InlineKeyboardButton("🏆 Завершённые", callback_data="l:Выполнен:0"),
        )
        keyboard.add(
            types.InlineKeyboardButton("💀 Проваленные", callback_data="l:Провален:0"),
            types.InlineKeyboardButton("📜 Заброшенные", callback_data="l:Заброшен:0"),
        )
        keyboard.add(types.InlineKeyboardButton("📖 Все записи", callback_data="l:ALL:0"))
        for quest in chunk:
            label = f"✦ #{quest['id']} · {str(quest.get('title') or '')[:24]}"
            keyboard.add(types.InlineKeyboardButton(label, callback_data=f"q:{quest['id']}"))
        if pages > 1:
            nav = []
            if page > 0:
                nav.append(types.InlineKeyboardButton("◀ Назад", callback_data=f"l:{filter_status}:{page - 1}"))
            nav.append(types.InlineKeyboardButton(f"{page + 1} / {pages}", callback_data=f"l:{filter_status}:{page}"))
            if page < pages - 1:
                nav.append(types.InlineKeyboardButton("Вперёд ▶", callback_data=f"l:{filter_status}:{page + 1}"))
            keyboard.add(*nav)
        return "\n".join(lines), keyboard

    def _build_quest(self, quest_id):
        quest = self.database.get_quest(quest_id) if self.database else None
        if not quest or not self._visible(quest):
            return None
        visible = self._get_quests()
        ids = [q["id"] for q in visible]
        index = ids.index(quest_id) if quest_id in ids else -1
        keyboard = types.InlineKeyboardMarkup()
        row = []
        if index > 0:
            row.append(types.InlineKeyboardButton("◀ Предыдущий свиток", callback_data=f"q:{ids[index - 1]}"))
        row.append(types.InlineKeyboardButton("📖 К указателю", callback_data="l:ALL:0"))
        if index >= 0 and index + 1 < len(ids):
            row.append(types.InlineKeyboardButton("Следующий ▶", callback_data=f"q:{ids[index + 1]}"))
        keyboard.add(*row)
        return self._format_quest(quest), keyboard

    def _register_handlers(self):
        if self._handlers_registered:
            return
        self._handlers_registered = True

        @self.bot.message_handler(commands=["start", "quests", "quest", "help", "search", "active"])
        def handle_command(message):
            if message.chat.id != self.chat_id:
                return
            parts = (message.text or "").split()
            command = parts[0].split("@")[0].lstrip("/").lower() if parts else ""
            if command == "start":
                self.bot.send_message(
                    self.chat_id,
                    "✦ <b>Хранитель Летописи приветствует вас!</b> ✦\n\n"
                    "Здесь хранятся известные героям поручения и свершённые подвиги.\n"
                    "Откройте /quests, чтобы прочесть записи, или /help для списка команд."
                )
            elif command == "help":
                self.bot.send_message(
                    self.chat_id,
                    f"{self.DIVIDER}\n📖 <b>СВИТОК ПОДСКАЗОК</b>\n\n"
                    "/quests — открыть интерактивный указатель\n"
                    "/quest 12 — прочитать запись №12\n"
                    "/search дракон — найти квест\n"
                    "/active — список активных поручений\n"
                    "/help — показать эту справку\n\n"
                    "Закреплённая летопись обновляется мастером при изменениях."
                )
            elif command == "active":
                active = [q for q in self._get_quests() if q.get("status") == "Активен"]
                lines = ["🟢 <b>АКТИВНЫЕ ПОРУЧЕНИЯ</b>", ""]
                lines.extend(f"#{q['id']} · {escape(str(q.get('title') or ''))}" for q in active)
                self.bot.send_message(self.chat_id, "\n".join(lines) if active else "Активных поручений пока нет.")
            elif command == "search":
                term = (message.text or "").split(maxsplit=1)
                query = term[1].strip() if len(term) > 1 else ""
                if not query:
                    self.bot.send_message(self.chat_id, "Укажите фразу для поиска: /search дракон")
                else:
                    matches = [q for q in self._get_quests() if query.casefold() in (str(q.get('title') or '') + ' ' + str(q.get('description') or '')).casefold()]
                    lines = ["🔎 <b>РЕЗУЛЬТАТЫ ПОИСКА</b>", ""]
                    lines.extend(f"#{q['id']} · {escape(str(q.get('title') or ''))}" for q in matches[:30])
                    self.bot.send_message(self.chat_id, "\n".join(lines) if matches else "Ничего не найдено.")
            elif command == "quest":
                if len(parts) < 2 or not parts[1].lstrip("#").isdigit():
                    self.bot.send_message(self.chat_id, "⚠️ Укажите номер записи: /quest 12")
                    return
                view = self._build_quest(int(parts[1].lstrip("#")))
                if view is None:
                    self.bot.send_message(self.chat_id, "🔒 Запись не найдена или скрыта мастером.")
                else:
                    self.bot.send_message(self.chat_id, view[0], reply_markup=view[1])
            else:
                text, markup = self._build_list()
                self.bot.send_message(self.chat_id, text, reply_markup=markup)

        @self.bot.callback_query_handler(func=lambda call: True)
        def handle_callback(call):
            try:
                if not call.message or call.message.chat.id != self.chat_id:
                    self.bot.answer_callback_query(call.id)
                    return
                data = call.data or ""
                if data.startswith("l:"):
                    _, status, page = data.split(":", 2)
                    text, markup = self._build_list(status, int(page))
                elif data.startswith("q:"):
                    view = self._build_quest(int(data.split(":", 1)[1]))
                    if view is None:
                        self.bot.answer_callback_query(call.id, "Запись скрыта или удалена.", show_alert=True)
                        return
                    text, markup = view
                else:
                    self.bot.answer_callback_query(call.id)
                    return
                self.bot.edit_message_text(
                    chat_id=call.message.chat.id, message_id=call.message.message_id,
                    text=text, reply_markup=markup, parse_mode="HTML"
                )
                self.bot.answer_callback_query(call.id)
            except Exception as error:
                try:
                    self.bot.answer_callback_query(call.id, "Не удалось обновить свиток.")
                except Exception:
                    pass
                print(f"Ошибка Telegram callback: {error}")

    def start_polling(self):
        if self._polling_started:
            return
        self._register_handlers()
        self._stop_event.clear()
        self._polling_started = True

        def poll():
            self._status("Подключаемся к Telegram…")
            while not self._stop_event.is_set():
                try:
                    self.bot.infinity_polling(timeout=20, long_polling_timeout=20, skip_pending=True)
                    if self._stop_event.is_set():
                        break
                except Exception as error:
                    if not self._stop_event.is_set():
                        self._status(f"Ошибка Telegram: {error}")
                        self._stop_event.wait(5)
            self._status("Telegram отключён.")

        self._polling_thread = threading.Thread(target=poll, name="QuestbookTelegramPolling", daemon=True)
        self._polling_thread.start()

    def stop_polling(self):
        if not self._polling_started:
            return
        self._stop_event.set()
        try:
            self.bot.stop_polling()
        except Exception:
            pass
        if self._polling_thread and self._polling_thread.is_alive():
            self._polling_thread.join(timeout=3)
        self._polling_started = False
