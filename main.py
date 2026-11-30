import threading
from datetime import datetime
from pathlib import Path
import customtkinter as ctk
from tkinter import messagebox, BooleanVar
from PIL import Image

from config_manager import ConfigManager, ConfigError
from database import QuestDatabase
from telegram_service import TelegramService
from services.backup_manager import BackupManager


# Палитра «ночь в трактире»: тёмный индиго, пергамент и приглушённое золото.
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("dark-blue")
BG = "#11131B"
SIDEBAR = "#191D2A"
PANEL = "#202637"
PANEL_ALT = "#252D40"
GOLD = "#C7A66A"
GOLD_HOVER = "#D9BB83"
TEXT = "#E9E1D1"
MUTED = "#A7A090"
DANGER = "#8D4148"


class QuestbookApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("D&D Questbook · Летопись кампаний")
        self.geometry("1180x780")
        self.minsize(960, 640)
        self.configure(fg_color=BG)

        # Иллюстрированный фон главного окна. Изображение масштабируется
        # под размер окна и остаётся позади всех элементов интерфейса.
        self._background_source = Image.open(
            Path(__file__).resolve().parent / "assets" / "backgrounds" / "master_study.png"
        ).convert("RGB")
        self._background_image = None
        self._background_resize_job = None
        self._background_label = ctk.CTkLabel(self, text="", fg_color="transparent")
        self._background_label.place(x=0, y=0, relwidth=1, relheight=1)
        self._background_label.lower()
        self.bind("<Configure>", self._schedule_background_resize)
        self.after(50, self._resize_background)

        self.config_manager = ConfigManager()
        self.current_profile = None
        self.database = None
        self.telegram_service = None
        self.profiles_by_name = {}
        self._closing = False
        self._filter_after_id = None

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_sidebar()
        self._build_master_panel()
        self.refresh_profiles()
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def _schedule_background_resize(self, event=None):
        """Отложенное изменение размера фоновой иллюстрации при ресайзе окна."""
        if event is not None and event.widget is not self:
            return
        if self._background_resize_job is not None:
            try:
                self.after_cancel(self._background_resize_job)
            except Exception:
                pass
        self._background_resize_job = self.after(120, self._resize_background)

    def _resize_background(self):
        self._background_resize_job = None
        width = max(1, self.winfo_width())
        height = max(1, self.winfo_height())
        resized = self._background_source.resize((width, height), Image.Resampling.LANCZOS)
        self._background_image = ctk.CTkImage(
            light_image=resized, dark_image=resized, size=(width, height)
        )
        self._background_label.configure(image=self._background_image)
        self._background_label.lower()

    def _build_sidebar(self):
        # Нарисованная боковая панель. Картинка служит декоративной основой:
        # все подписи, поля и кнопки остаются настоящими интерактивными виджетами.
        self.sidebar = ctk.CTkFrame(self, width=255, corner_radius=0, fg_color=SIDEBAR)
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)

        self._sidebar_art_source = Image.open(
            Path(__file__).resolve().parent / "assets" / "ui" / "sidebar_frame.png"
        ).convert("RGB")
        self._sidebar_art_image = ctk.CTkImage(
            light_image=self._sidebar_art_source,
            dark_image=self._sidebar_art_source,
            size=(255, 780)
        )
        self.sidebar_art = ctk.CTkLabel(self.sidebar, text="", image=self._sidebar_art_image)
        self.sidebar_art.place(x=0, y=0, relwidth=1, relheight=1)
        self.sidebar_art.lower()
        self.sidebar.bind("<Configure>", self._schedule_sidebar_art_resize)
        self._sidebar_resize_job = None

        ctk.CTkLabel(self.sidebar, text="D&D QUESTBOOK", text_color="#E9D3A5",
                     font=ctk.CTkFont(size=17, weight="bold"), fg_color="transparent").place(
                         relx=0.5, rely=0.175, anchor="center")
        ctk.CTkLabel(self.sidebar, text="ЛЕТОПИСЬ ПРИКЛЮЧЕНИЙ", text_color=GOLD,
                     font=ctk.CTkFont(size=8, weight="bold"), fg_color="transparent").place(
                         relx=0.5, rely=0.205, anchor="center")
        ctk.CTkLabel(self.sidebar, text="АКТИВНАЯ КАМПАНИЯ", text_color="#D2BD91",
                     font=ctk.CTkFont(size=9, weight="bold"), fg_color="transparent").place(
                         relx=0.5, rely=0.245, anchor="center")

        self.profile_menu = ctk.CTkOptionMenu(
            self.sidebar, values=["Нет кампаний"], command=self.on_profile_selected,
            fg_color="#211D19", button_color="#6C542F", button_hover_color="#A47B3D",
            text_color="#F0E3C8", dropdown_fg_color=PANEL, dropdown_text_color=TEXT,
            corner_radius=7, height=30, font=ctk.CTkFont(size=11)
        )
        self.profile_menu.place(relx=0.5, rely=0.295, anchor="center", relwidth=0.72)

        self._sidebar_button("✚  Новая кампания", self.add_campaign_dialog, 0.385, primary=True)
        self._sidebar_button("⟳  Обновить кампании", self.refresh_profiles, 0.495)
        self._sidebar_button("♜  Резервная копия", self.create_backup, 0.605)

        self.notify_var = BooleanVar(value=False)
        self.notify_checkbox = ctk.CTkCheckBox(
            self.sidebar, text="Уведомления Telegram", width=190, height=30,
            variable=self.notify_var, command=self._toggle_notifications,
            text_color="#D8C9AA", fg_color="#806B4B", hover_color="#A17C42",
            border_color="#A98750", checkmark_color="#17130D",
            font=ctk.CTkFont(size=10), corner_radius=4
        )
        self.notify_checkbox.place(relx=0.5, rely=0.735, anchor="center")

        self.profile_info = ctk.CTkLabel(
            self.sidebar, text="Кампания не выбрана", text_color="#C6B48F",
            justify="center", wraplength=185, anchor="center",
            font=ctk.CTkFont(size=10), fg_color="transparent"
        )
        self.profile_info.place(relx=0.5, rely=0.835, anchor="center", relwidth=0.78)
        ctk.CTkLabel(self.sidebar, text="✦  ХРАНИЛИЩЕ ЛОКАЛЬНО  ✦", text_color="#B59A69",
                     font=ctk.CTkFont(size=8, weight="bold"), fg_color="transparent").place(
                         relx=0.5, rely=0.94, anchor="center")

    def _schedule_sidebar_art_resize(self, event=None):
        if self._sidebar_resize_job:
            try:
                self.after_cancel(self._sidebar_resize_job)
            except Exception:
                pass
        self._sidebar_resize_job = self.after(90, self._resize_sidebar_art)

    def _resize_sidebar_art(self):
        self._sidebar_resize_job = None
        width = max(1, self.sidebar.winfo_width())
        height = max(1, self.sidebar.winfo_height())
        self._sidebar_art_image = ctk.CTkImage(
            light_image=self._sidebar_art_source,
            dark_image=self._sidebar_art_source,
            size=(width, height)
        )
        self.sidebar_art.configure(image=self._sidebar_art_image)
        self.sidebar_art.lower()

    def _sidebar_button(self, label, command, rel_y, primary=False):
        button = ctk.CTkButton(
            self.sidebar, text=label, command=command, anchor="center",
            fg_color="#5B4529" if primary else "#211D19",
            hover_color="#8C6938" if primary else "#3A3023",
            border_width=1, border_color="#B18A4B" if primary else "#8D7043",
            text_color="#F1E2C3", height=34, corner_radius=7,
            font=ctk.CTkFont(size=10, weight="bold")
        )
        button.place(relx=0.5, rely=rel_y, anchor="center", relwidth=0.72)

    def _build_master_panel(self):
        self.main_frame = ctk.CTkFrame(self, corner_radius=0, fg_color="transparent")
        self.main_frame.grid(row=0, column=1, sticky="nsew", padx=25, pady=22)
        self.main_frame.grid_columnconfigure(0, weight=1)
        self.main_frame.grid_rowconfigure(3, weight=1)

        header = ctk.CTkFrame(self.main_frame, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(header, text="ПАНЕЛЬ МАСТЕРА", text_color=GOLD,
                     font=ctk.CTkFont(size=11, weight="bold")).grid(row=0, column=0, sticky="w")
        self.heading = ctk.CTkLabel(header, text="Выберите кампанию", text_color=TEXT,
                                    font=ctk.CTkFont(size=27, weight="bold"))
        self.heading.grid(row=1, column=0, sticky="w", pady=(3, 0))
        self.telegram_indicator = ctk.CTkLabel(header, text="● Telegram не подключён", text_color=MUTED)
        self.telegram_indicator.grid(row=0, column=1, rowspan=2, padx=12)

        toolbar = ctk.CTkFrame(self.main_frame, fg_color=PANEL, corner_radius=12)
        toolbar.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        toolbar.grid_columnconfigure(0, weight=1)
        self.search_entry = ctk.CTkEntry(
            toolbar, placeholder_text="⌕  Поиск по названию, описанию, наградам и заметкам…",
            fg_color="#171C29", border_color="#41485A", text_color=TEXT, height=38
        )
        self.search_entry.grid(row=0, column=0, padx=(12, 8), pady=10, sticky="ew")
        self.search_entry.bind("<KeyRelease>", self._schedule_filter)
        self.status_filter = ctk.CTkOptionMenu(
            toolbar, values=["Все", "Активен", "Выполнен", "Провален", "Заброшен", "Скрыт"],
            command=lambda _value: self.refresh_quests(), width=145,
            fg_color=PANEL_ALT, button_color="#66543B", button_hover_color=GOLD_HOVER,
            text_color=TEXT
        )
        self.status_filter.grid(row=0, column=1, padx=8, pady=10)
        ctk.CTkButton(
            toolbar, text="✚ Новый квест", command=self.add_quest_dialog,
            fg_color="#806B4B", hover_color="#9B8056", text_color="#17130D", height=38
        ).grid(row=0, column=2, padx=(8, 12), pady=10)

        self.stats_frame = ctk.CTkFrame(self.main_frame, fg_color="transparent")
        self.stats_frame.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        self.stats_label = ctk.CTkLabel(self.stats_frame, text="✦ Выберите кампанию, чтобы открыть её летопись",
                                        text_color=MUTED, anchor="w")
        self.stats_label.pack(side="left")
        self.history_button = ctk.CTkButton(self.stats_frame, text="История", command=self.show_history,
            width=78, fg_color="transparent", border_width=1, border_color="#66543B", text_color=GOLD)
        self.history_button.pack(side="right", padx=(6, 0))
        self.trash_button = ctk.CTkButton(self.stats_frame, text="Корзина", command=self.show_trash,
            width=78, fg_color="transparent", border_width=1, border_color="#66543B", text_color=GOLD)
        self.trash_button.pack(side="right", padx=(6, 0))
        self.send_snapshot_button = ctk.CTkButton(
            self.stats_frame, text="📜  Создать / обновить закреплённую летопись",
            command=self.send_snapshot, state="disabled", width=290,
            fg_color="transparent", border_width=1, border_color=GOLD,
            hover_color=PANEL_ALT, text_color=GOLD
        )
        self.send_snapshot_button.pack(side="right")

        self.quest_list = ctk.CTkScrollableFrame(
            self.main_frame, fg_color=PANEL, corner_radius=12,
            scrollbar_button_color="#62543F", scrollbar_button_hover_color=GOLD
        )
        self.quest_list.grid(row=3, column=0, sticky="nsew")
        self.status_bar = ctk.CTkLabel(self.main_frame, text="Готово", anchor="w", text_color=MUTED)
        self.status_bar.grid(row=4, column=0, sticky="ew", pady=(10, 0))

    def _toggle_notifications(self):
        if self.database:
            self.database.set_setting("telegram_notify_changes", "1" if self.notify_var.get() else "0")

    def notify_telegram(self, title, detail):
        if not self.database or self.database.get_setting("telegram_notify_changes", "0") != "1":
            return
        service = self.telegram_service
        if service is None:
            return
        # Захватываем сервис текущего профиля сейчас, а не читаем self.telegram_service
        # позднее из фонового потока после возможного переключения кампании.
        threading.Thread(
            target=lambda service=service, title=str(title), detail=str(detail):
                self._send_notification(service, title, detail),
            name="QuestbookTelegramNotification", daemon=True
        ).start()

    def _send_notification(self, service, title, detail):
        try:
            service.notify_event(title, detail)
        except Exception as error:
            error_text = str(error)
            self._safe_after(lambda: self.set_status(f"Уведомление Telegram не отправлено: {error_text}"))

    def _safe_after(self, callback):
        if not self._closing:
            try:
                self.after(0, callback)
            except Exception:
                pass

    def on_close(self):
        self._closing = True
        if self.telegram_service:
            self.telegram_service.stop_polling()
        self.destroy()

    def set_status(self, text):
        if not self._closing:
            self.status_bar.configure(text=text)

    def _schedule_filter(self, _event=None):
        if self._filter_after_id:
            self.after_cancel(self._filter_after_id)
        self._filter_after_id = self.after(220, self.refresh_quests)

    def refresh_profiles(self):
        try:
            profiles = self.config_manager.list_profiles()
        except ConfigError as error:
            messagebox.showerror("Ошибка конфигурации", str(error))
            return
        self.profiles_by_name = {p.profile_name: p for p in profiles}
        names = list(self.profiles_by_name)
        if not names:
            if self.telegram_service:
                self.telegram_service.stop_polling()
            self.telegram_service = None
            self.current_profile = self.database = None
            self.profile_menu.configure(values=["Нет кампаний"])
            self.profile_menu.set("Нет кампаний")
            self.heading.configure(text="Добавьте первую кампанию")
            self.profile_info.configure(text="Кампании пока не созданы.")
            self.telegram_indicator.configure(text="● Telegram не подключён", text_color=MUTED)
            self.send_snapshot_button.configure(state="disabled")
            self.render_quests([])
            return
        self.profile_menu.configure(values=names)
        selected = self.current_profile.profile_name if self.current_profile and self.current_profile.profile_name in names else names[0]
        self.profile_menu.set(selected)
        self.load_profile(self.profiles_by_name[selected])

    def on_profile_selected(self, name):
        if name in self.profiles_by_name:
            self.load_profile(self.profiles_by_name[name])

    def _telegram_status(self, text):
        def update():
            color = "#86B88B" if "подключ" in text.lower() or "обновлена" in text.lower() else MUTED
            self.telegram_indicator.configure(text=f"● {text}", text_color=color)
        self._safe_after(update)

    def load_profile(self, profile):
        if self.telegram_service:
            self.telegram_service.stop_polling()
        self.telegram_service = None
        self.current_profile = profile
        try:
            profile_dir = self.config_manager._get_profile_dir(profile.profile_id)
            db_path = profile_dir / profile.database
            self.database = QuestDatabase(db_path)
            self.database.integrity_check()
            self.notify_var.set(self.database.get_setting("telegram_notify_changes", "0") == "1")
            self.heading.configure(text=profile.profile_name)
            self.profile_info.configure(
                text=f"Кампания: {profile.profile_name}\n\nChat ID: {profile.chat_id}\nБаза: {profile.database}\n\n"
                     "Данные хранятся на этом компьютере."
            )
            # Автоматический ежедневный бэкап перед работой с непустой базой.
            if self.database.get_all_quests():
                backup_dir = profile_dir / "backups"
                today = datetime.now().strftime("%Y%m%d")
                daily_backup_exists = backup_dir.exists() and any(
                    backup_dir.glob(f"quests_{today}_*.db")
                )
                if not daily_backup_exists:
                    BackupManager(backup_dir).create_backup(db_path, "startup")

            try:
                token = self.config_manager.get_bot_token(profile.profile_id)
                self.telegram_service = TelegramService(
                    token, profile.chat_id, self.database, on_status=self._telegram_status
                )
                self.telegram_service.start_polling()
                self.telegram_indicator.configure(text="● Подключение к Telegram…", text_color=GOLD)
                self.send_snapshot_button.configure(state="normal")
            except Exception as telegram_error:
                self.telegram_indicator.configure(text="● Telegram недоступен (локальный режим)", text_color=MUTED)
                self.send_snapshot_button.configure(state="disabled")
                self.set_status(f"Кампания открыта без Telegram: {telegram_error}")
            self.refresh_quests()
        except Exception as error:
            self.database = None
            messagebox.showerror("Не удалось открыть кампанию", str(error))

    def render_quests(self, quests):
        for widget in self.quest_list.winfo_children():
            widget.destroy()
        if not quests:
            ctk.CTkLabel(self.quest_list, text="✦  В летописи пока нет подходящих записей  ✦",
                         text_color=MUTED, font=ctk.CTkFont(size=15)).pack(pady=45)
            return
        colors = {"Активен": "#78B889", "Выполнен": GOLD, "Выполнено": GOLD,
                  "Провален": "#C77C7C", "Заброшен": "#9C9A91", "Скрыт": "#9C91B8"}
        for quest in quests:
            card = ctk.CTkFrame(self.quest_list, fg_color=PANEL_ALT, corner_radius=10,
                                border_width=1, border_color="#343D50")
            card.pack(fill="x", padx=9, pady=6)
            card.grid_columnconfigure(0, weight=1)
            status = quest.get("status", "Активен")
            ctk.CTkLabel(card, text=f"✦  #{quest['id']}  ·  {quest['title']}",
                         text_color=TEXT, anchor="w",
                         font=ctk.CTkFont(size=16, weight="bold")).grid(
                             row=0, column=0, padx=15, pady=(12, 3), sticky="ew")
            desc = (quest.get("description") or "Описание отсутствует").replace("\n", " ")
            stages = self.database.get_stages(quest['id']) if self.database else []
            progress = f"   ·   Этапы: {sum(x['is_completed'] for x in stages)}/{len(stages)}" if stages else ""
            meta = " · ".join(x for x in [quest.get('category'), quest.get('priority'), quest.get('npc'), quest.get('location'), ('Срок: ' + quest.get('due_date')) if quest.get('due_date') else None] if x)
            detail = f"{status}{progress}" + (f"   ·   {meta}" if meta else "") + f"\n{desc[:190]}"
            ctk.CTkLabel(card, text=detail, text_color=colors.get(status, MUTED),
                         anchor="w", justify="left", wraplength=690).grid(
                             row=1, column=0, padx=15, pady=(0, 12), sticky="ew")
            actions = ctk.CTkFrame(card, fg_color="transparent")
            actions.grid(row=0, column=1, rowspan=2, padx=10, pady=7)
            ctk.CTkButton(actions, text="Открыть", width=82, height=30,
                          fg_color="#66543B", hover_color="#806B4B",
                          command=lambda q=quest: self.quest_editor(q)).pack(pady=3)
            ctk.CTkButton(actions, text="В Telegram", width=82, height=30,
                          fg_color="transparent", border_width=1, border_color="#66543B",
                          hover_color=PANEL, command=lambda q=quest: self.send_single_quest(q)).pack(pady=3)

    def refresh_quests(self):
        if not self.database:
            self.render_quests([])
            return
        try:
            quests = self.database.search_quests(self.search_entry.get(), self.status_filter.get())
            self.render_quests(quests)
            all_quests = self.database.get_all_quests()
            active = sum(q.get("status") == "Активен" for q in all_quests)
            completed = sum(q.get("status") in ("Выполнен", "Выполнено") for q in all_quests)
            self.stats_label.configure(text=f"Всего записей: {len(all_quests)}   ·   Активных: {active}   ·   Завершено: {completed}")
        except Exception as error:
            messagebox.showerror("Ошибка базы данных", str(error))

    def add_quest_dialog(self):
        if not self.database:
            messagebox.showinfo("Нет кампании", "Сначала добавьте или выберите кампанию.")
            return
        self.quest_editor()


    def quest_editor(self, quest=None):
        dialog = ctk.CTkToplevel(self)
        dialog.title("Новая запись в летопись" if quest is None else f"Свиток квеста #{quest['id']}")
        dialog.geometry("650x760")
        dialog.minsize(480, 420)
        dialog.configure(fg_color=BG)
        dialog.transient(self)
        dialog.grab_set()

        # Заголовок остаётся неподвижным.
        header = ctk.CTkFrame(dialog, fg_color="transparent")
        header.pack(fill="x", padx=20, pady=(14, 8))

        ctk.CTkLabel(
            header,
            text="✦  СВИТОК ПРИКЛЮЧЕНИЯ  ✦",
            text_color=GOLD,
            font=ctk.CTkFont(size=18, weight="bold")
        ).pack()

        # Прокручиваемая область со всеми полями.
        form = ctk.CTkScrollableFrame(
            dialog,
            fg_color=BG,
            corner_radius=8,
            scrollbar_button_color="#62543F",
            scrollbar_button_hover_color=GOLD,
            label_text=None
        )
        form.pack(fill="both", expand=True, padx=12, pady=(0, 5))

        def label(text):
            ctk.CTkLabel(
                form,
                text=text,
                text_color=MUTED
            ).pack(anchor="w", padx=12, pady=(9, 4))

        label("Название")
        title_entry = ctk.CTkEntry(
            form,
            placeholder_text="Название квеста",
            fg_color=PANEL,
            border_color="#4A5263"
        )
        title_entry.pack(fill="x", padx=12)

        label("Описание и цели")
        description_box = ctk.CTkTextbox(
            form,
            height=170,
            fg_color=PANEL,
            border_color="#4A5263"
        )
        description_box.pack(fill="x", padx=12)

        label("Статус")
        status_menu = ctk.CTkOptionMenu(
            form,
            values=[
                "Активен", "Выполнен", "Выполнено",
                "Провален", "Заброшен", "Скрыт"
            ],
            fg_color="#66543B",
            button_color="#806B4B",
            button_hover_color=GOLD_HOVER
        )
        status_menu.pack(anchor="w", padx=12)
        status_menu.set((quest or {}).get("status") or "Активен")

        label("Награда")
        rewards_entry = ctk.CTkEntry(
            form,
            placeholder_text="Золото, предметы, опыт…",
            fg_color=PANEL,
            border_color="#4A5263"
        )
        rewards_entry.pack(fill="x", padx=12)

        label("Категория и приоритет")
        meta_row = ctk.CTkFrame(form, fg_color="transparent")
        meta_row.pack(fill="x", padx=12)

        category_menu = ctk.CTkOptionMenu(
            meta_row,
            values=[
                "Не указано", "Основной", "Побочный",
                "Личный", "Поручение"
            ],
            fg_color="#66543B",
            button_color="#806B4B",
            button_hover_color=GOLD_HOVER
        )
        category_menu.pack(side="left", padx=(0, 8))
        category_menu.set((quest or {}).get("category") or "Не указано")

        priority_menu = ctk.CTkOptionMenu(
            meta_row,
            values=["Обычный", "Низкий", "Высокий", "Критический"],
            fg_color="#66543B",
            button_color="#806B4B",
            button_hover_color=GOLD_HOVER
        )
        priority_menu.pack(side="left")
        priority_menu.set((quest or {}).get("priority") or "Обычный")

        label("Заказчик / NPC и место")

        npc_entry = ctk.CTkEntry(
            form,
            placeholder_text="Кто выдал поручение",
            fg_color=PANEL,
            border_color="#4A5263"
        )
        npc_entry.pack(fill="x", padx=12)

        location_entry = ctk.CTkEntry(
            form,
            placeholder_text="Место действия",
            fg_color=PANEL,
            border_color="#4A5263"
        )
        location_entry.pack(fill="x", padx=12, pady=(5, 0))

        label("Срок выполнения (необязательно)")
        due_date_entry = ctk.CTkEntry(
            form,
            placeholder_text="Например, 25.12.2026",
            fg_color=PANEL,
            border_color="#4A5263"
        )
        due_date_entry.pack(fill="x", padx=12)

        visible_var = BooleanVar(
            value=bool((quest or {}).get("visible_to_players", 1))
        )

        ctk.CTkCheckBox(
            form,
            text="Показывать игрокам в Telegram",
            variable=visible_var,
            text_color=TEXT,
            fg_color="#806B4B",
            hover_color="#9B8056"
        ).pack(anchor="w", padx=12, pady=(10, 0))

        label("Секретные заметки мастера · не отправляются игрокам")

        notes_box = ctk.CTkTextbox(
            form,
            height=95,
            fg_color=PANEL,
            border_color="#4A5263"
        )
        notes_box.pack(fill="x", padx=12, pady=(0, 12))

        # Заполняем форму при редактировании существующего квеста.
        if quest:
            title_entry.insert(0, quest.get("title") or "")
            description_box.insert("1.0", quest.get("description") or "")
            rewards_entry.insert(0, quest.get("rewards") or "")
            notes_box.insert("1.0", quest.get("dm_notes") or "")
            npc_entry.insert(0, quest.get("npc") or "")
            location_entry.insert(0, quest.get("location") or "")
            due_date_entry.insert(0, quest.get("due_date") or "")

        # Нижняя панель закреплена и не прокручивается.
        bottom = ctk.CTkFrame(
            dialog,
            fg_color=PANEL,
            corner_radius=10
        )
        bottom.pack(fill="x", padx=12, pady=(5, 12))

        def save():
            try:
                saved_title = title_entry.get().strip()
                was_new = quest is None

                self.database.save_quest(
                    saved_title,
                    description_box.get("1.0", "end").strip(),
                    status_menu.get(),
                    rewards_entry.get().strip(),
                    notes_box.get("1.0", "end").strip(),
                    quest_id=quest["id"] if quest else None,
                    category=(
                        None if category_menu.get() == "Не указано"
                        else category_menu.get()
                    ),
                    priority=(
                        None if priority_menu.get() == "Обычный"
                        else priority_menu.get()
                    ),
                    npc=npc_entry.get().strip(),
                    location=location_entry.get().strip(),
                    visible_to_players=visible_var.get(),
                    due_date=due_date_entry.get().strip() or None
                )

                dialog.destroy()
                self.refresh_quests()
                self.update_existing_snapshot()
                self.notify_telegram(
                    "Новый квест" if was_new else "Квест обновлён",
                    saved_title
                )
                self.set_status("Запись сохранена в летописи.")

            except Exception as error:
                messagebox.showerror(
                    "Не удалось сохранить запись",
                    str(error),
                    parent=dialog
                )

        ctk.CTkButton(
            bottom,
            text="Сохранить",
            command=save,
            width=105,
            fg_color="#806B4B",
            hover_color="#9B8056",
            text_color="#17130D"
        ).pack(side="left", padx=(10, 5), pady=9)

        if quest:
            ctk.CTkButton(
                bottom,
                text="Удалить",
                width=75,
                fg_color=DANGER,
                hover_color="#A6535B",
                command=lambda: self.delete_quest(quest["id"], dialog)
            ).pack(side="left", padx=4, pady=9)

            ctk.CTkButton(
                bottom,
                text="Этапы",
                width=65,
                command=lambda: self.manage_stages(quest["id"]),
                fg_color="transparent",
                border_width=1,
                border_color=GOLD
            ).pack(side="left", padx=4, pady=9)

            ctk.CTkButton(
                bottom,
                text="История",
                width=75,
                command=lambda: self.show_history(quest["id"]),
                fg_color="transparent",
                border_width=1,
                border_color=GOLD
            ).pack(side="left", padx=4, pady=9)

            ctk.CTkButton(
                bottom,
                text="Сюжет",
                width=75,
                command=lambda: self.manage_story(quest["id"]),
                fg_color="#332B27",
                hover_color="#51402F",
                border_width=1,
                border_color=GOLD
            ).pack(side="left", padx=4, pady=9)

        ctk.CTkButton(
            bottom,
            text="Отмена",
            width=75,
            fg_color="transparent",
            border_width=1,
            border_color="#66543B",
            command=dialog.destroy
        ).pack(side="right", padx=10, pady=9)

        title_entry.focus_set()


    def manage_story(self, quest_id):
        """Редактор сюжетных связей, вариантов исхода и журнала событий."""
        quest = self.database.get_quest(quest_id)
        if not quest:
            messagebox.showerror("Квест не найден", "Запись больше недоступна.", parent=self)
            return

        win = ctk.CTkToplevel(self)
        win.title(f"Сюжетная мастерская · {quest['title']}")
        win.geometry("850x760")
        win.minsize(720, 600)
        win.configure(fg_color=BG)
        win.transient(self)

        ctk.CTkLabel(
            win, text="✦  СЮЖЕТНАЯ МАСТЕРСКАЯ  ✦",
            text_color=GOLD, font=ctk.CTkFont(size=20, weight="bold")
        ).pack(pady=(16, 3))
        ctk.CTkLabel(
            win, text=quest["title"], text_color=TEXT,
            font=ctk.CTkFont(size=15, weight="bold")
        ).pack(pady=(0, 12))

        tabs = ctk.CTkTabview(
            win, fg_color=PANEL, segmented_button_fg_color="#302A28",
            segmented_button_selected_color="#806B4B",
            segmented_button_selected_hover_color="#9B8056",
            segmented_button_unselected_color="#242A38",
            text_color=TEXT
        )
        tabs.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        links_tab = tabs.add("Связи")
        outcomes_tab = tabs.add("Исходы")
        journal_tab = tabs.add("Хронология")

        def section_label(parent, text):
            ctk.CTkLabel(parent, text=text, text_color=GOLD,
                         font=ctk.CTkFont(size=14, weight="bold")).pack(anchor="w", padx=12, pady=(12, 6))

        # Сюжетные связи между отдельными квестами.
        section_label(links_tab, "Связать с другим приключением")
        available = [q for q in self.database.get_all_quests() if q["id"] != int(quest_id)]
        quest_options = {f"#{q['id']} · {q['title']}": q["id"] for q in available}
        link_form = ctk.CTkFrame(links_tab, fg_color=PANEL_ALT, corner_radius=8)
        link_form.pack(fill="x", padx=10, pady=4)
        if quest_options:
            target_menu = ctk.CTkOptionMenu(link_form, values=list(quest_options), width=250,
                                            fg_color="#66543B", button_color="#806B4B")
            target_menu.pack(side="left", padx=8, pady=10)
            relation_menu = ctk.CTkOptionMenu(
                link_form, values=["Открывает", "Требует выполнения", "Продолжение", "Ответвление", "Связанный квест"],
                width=190, fg_color="#66543B", button_color="#806B4B"
            )
            relation_menu.pack(side="left", padx=8, pady=10)
            def add_link():
                try:
                    target_id = quest_options[target_menu.get()]
                    self.database.add_quest_link(quest_id, target_id, relation_menu.get())
                    refresh_links()
                    self.set_status("Сюжетная связь добавлена.")
                except Exception as error:
                    messagebox.showerror("Не удалось создать связь", str(error), parent=win)
            ctk.CTkButton(link_form, text="Добавить связь", command=add_link,
                          fg_color="#806B4B", hover_color="#9B8056", text_color="#17130D").pack(side="left", padx=8, pady=10)
        else:
            ctk.CTkLabel(link_form, text="Создайте ещё один квест, чтобы связать приключения.", text_color=MUTED).pack(padx=12, pady=12)

        links_list = ctk.CTkScrollableFrame(links_tab, fg_color="transparent")
        links_list.pack(fill="both", expand=True, padx=8, pady=4)
        def refresh_links():
            for child in links_list.winfo_children():
                child.destroy()
            outgoing = self.database.get_quest_links(quest_id)
            incoming = self.database.get_links_to_quest(quest_id)
            if not outgoing and not incoming:
                ctk.CTkLabel(links_list, text="Пока нет сюжетных связей.", text_color=MUTED).pack(pady=18)
            for link in outgoing:
                row = ctk.CTkFrame(links_list, fg_color=PANEL_ALT)
                row.pack(fill="x", pady=3)
                ctk.CTkLabel(row, text=f"{link['relation_type']} → #{link['linked_quest_id']} {link['linked_title']}",
                             text_color=TEXT, anchor="w").pack(side="left", fill="x", expand=True, padx=10, pady=9)
                ctk.CTkButton(row, text="Удалить", width=70, fg_color=DANGER,
                              command=lambda lid=link['id']: (self.database.delete_quest_link(lid), refresh_links())).pack(side="right", padx=6, pady=5)
            for link in incoming:
                ctk.CTkLabel(links_list, text=f"← {link['source_title']} · {link['relation_type']}",
                             text_color=MUTED, anchor="w").pack(fill="x", padx=10, pady=4)
        refresh_links()

        # Альтернативные исходы с последствиями для мира.
        section_label(outcomes_tab, "Варианты развития событий")
        outcome_form = ctk.CTkFrame(outcomes_tab, fg_color=PANEL_ALT)
        outcome_form.pack(fill="x", padx=10, pady=4)
        outcome_type = ctk.CTkOptionMenu(outcome_form, values=["Успех", "Провал", "Отказ", "Альтернатива", "Скрытый исход"],
                                         fg_color="#66543B", button_color="#806B4B", width=170)
        outcome_type.pack(fill="x", padx=8, pady=(8, 4))
        outcome_title = ctk.CTkEntry(outcome_form, placeholder_text="Название исхода", fg_color=BG)
        outcome_title.pack(fill="x", padx=8, pady=4)
        outcome_description = ctk.CTkTextbox(outcome_form, height=65, fg_color=BG)
        outcome_description.pack(fill="x", padx=8, pady=4)
        outcome_consequences = ctk.CTkEntry(outcome_form, placeholder_text="Последствия для мира и NPC", fg_color=BG)
        outcome_consequences.pack(fill="x", padx=8, pady=4)
        outcomes_list = ctk.CTkScrollableFrame(outcomes_tab, fg_color="transparent")
        outcomes_list.pack(fill="both", expand=True, padx=8, pady=4)
        def refresh_outcomes():
            for child in outcomes_list.winfo_children(): child.destroy()
            outcomes = self.database.get_quest_outcomes(quest_id)
            if not outcomes:
                ctk.CTkLabel(outcomes_list, text="Исходы ещё не описаны.", text_color=MUTED).pack(pady=15)
            for item in outcomes:
                card = ctk.CTkFrame(outcomes_list, fg_color=PANEL_ALT)
                card.pack(fill="x", pady=4)
                ctk.CTkLabel(card, text=f"{item['outcome_type']} · {item['title']}", text_color=GOLD,
                             font=ctk.CTkFont(weight="bold"), anchor="w").pack(fill="x", padx=10, pady=(8, 2))
                body = item['description'] or ''
                if item['consequences']:
                    body += ("\nПоследствия: " if body else "Последствия: ") + item['consequences']
                ctk.CTkLabel(card, text=body or "Без дополнительных подробностей.", text_color=TEXT,
                             justify="left", wraplength=680, anchor="w").pack(fill="x", padx=10, pady=4)
                ctk.CTkButton(card, text="Удалить исход", width=100, fg_color=DANGER,
                              command=lambda oid=item['id']: (self.database.delete_quest_outcome(oid), refresh_outcomes())).pack(anchor="e", padx=8, pady=(2, 8))
        def add_outcome():
            try:
                self.database.add_quest_outcome(quest_id, outcome_type.get(), outcome_title.get(),
                                                outcome_description.get("1.0", "end").strip(), outcome_consequences.get().strip())
                outcome_title.delete(0, "end")
                outcome_description.delete("1.0", "end")
                outcome_consequences.delete(0, "end")
                refresh_outcomes()
            except Exception as error:
                messagebox.showerror("Не удалось сохранить исход", str(error), parent=win)
        ctk.CTkButton(outcome_form, text="Сохранить вариант исхода", command=add_outcome,
                      fg_color="#806B4B", hover_color="#9B8056", text_color="#17130D").pack(anchor="e", padx=8, pady=8)
        refresh_outcomes()

        # Хронология событий — отдельные записи, скрытые от игроков по умолчанию.
        section_label(journal_tab, "Записи по ходу приключения")
        journal_form = ctk.CTkFrame(journal_tab, fg_color=PANEL_ALT)
        journal_form.pack(fill="x", padx=10, pady=4)
        journal_type = ctk.CTkOptionMenu(journal_form, values=["Событие", "Решение игроков", "Последствие", "Подсказка", "Заметка мастера"],
                                         fg_color="#66543B", button_color="#806B4B", width=190)
        journal_type.pack(fill="x", padx=8, pady=(8, 4))
        journal_text = ctk.CTkTextbox(journal_form, height=90, fg_color=BG)
        journal_text.pack(fill="x", padx=8, pady=4)
        journal_visible = BooleanVar(value=False)
        ctk.CTkCheckBox(journal_form, text="Отметить как публичную запись (публикация в Telegram — следующий этап)", variable=journal_visible,
                        text_color=TEXT, fg_color="#806B4B").pack(anchor="w", padx=8, pady=4)
        journal_list = ctk.CTkScrollableFrame(journal_tab, fg_color="transparent")
        journal_list.pack(fill="both", expand=True, padx=8, pady=4)
        def refresh_journal():
            for child in journal_list.winfo_children(): child.destroy()
            entries = self.database.get_quest_journal(quest_id)
            if not entries:
                ctk.CTkLabel(journal_list, text="Хронология пока пуста.", text_color=MUTED).pack(pady=15)
            for item in entries:
                card = ctk.CTkFrame(journal_list, fg_color=PANEL_ALT)
                card.pack(fill="x", pady=3)
                visibility = "Публично" if item['visible_to_players'] else "Только мастер"
                ctk.CTkLabel(card, text=f"{item['event_date']} · {item['event_type']} · {visibility}",
                             text_color=GOLD, anchor="w").pack(fill="x", padx=10, pady=(7, 2))
                ctk.CTkLabel(card, text=item['description'], text_color=TEXT, justify="left",
                             wraplength=680, anchor="w").pack(fill="x", padx=10, pady=3)
                ctk.CTkButton(card, text="Удалить", width=75, fg_color=DANGER,
                              command=lambda eid=item['id']: (self.database.delete_quest_journal_entry(eid), refresh_journal())).pack(anchor="e", padx=8, pady=(2, 7))
        def add_journal_entry():
            try:
                self.database.add_quest_journal_entry(quest_id, journal_text.get("1.0", "end").strip(),
                                                      journal_type.get(), visible_to_players=journal_visible.get())
                journal_text.delete("1.0", "end")
                refresh_journal()
            except Exception as error:
                messagebox.showerror("Не удалось добавить запись", str(error), parent=win)
        ctk.CTkButton(journal_form, text="Добавить в хронологию", command=add_journal_entry,
                      fg_color="#806B4B", hover_color="#9B8056", text_color="#17130D").pack(anchor="e", padx=8, pady=8)
        refresh_journal()

    def delete_quest(self, quest_id, dialog):
        if not messagebox.askyesno("Удаление записи", "Переместить квест в корзину? Его можно будет восстановить.", parent=dialog):
            return
        self.database.delete_quest(quest_id)
        dialog.destroy()
        self.refresh_quests()
        self.update_existing_snapshot()
        self.set_status("Запись перемещена в корзину.")

    def manage_stages(self, quest_id):
        win = ctk.CTkToplevel(self); win.title(f"Этапы квеста #{quest_id}"); win.geometry("560x520")
        win.configure(fg_color=BG); win.transient(self); win.grab_set()
        ctk.CTkLabel(win, text="✦  ЭТАПЫ ПРИКЛЮЧЕНИЯ  ✦", text_color=GOLD,
                     font=ctk.CTkFont(size=18, weight="bold")).pack(pady=14)
        entry = ctk.CTkEntry(win, placeholder_text="Название нового этапа", fg_color=PANEL)
        entry.pack(fill="x", padx=18, pady=6)
        listing = ctk.CTkScrollableFrame(win, fg_color=PANEL); listing.pack(fill="both", expand=True, padx=18, pady=8)
        def refresh():
            for w in listing.winfo_children(): w.destroy()
            stages = self.database.get_stages(quest_id)
            done = sum(x['is_completed'] for x in stages)
            ctk.CTkLabel(listing, text=f"Прогресс: {done}/{len(stages)} этапов · статус квеста меняется отдельно",
                         text_color=GOLD).pack(anchor="w", padx=8, pady=6)
            for stage in stages:
                row = ctk.CTkFrame(listing, fg_color=PANEL_ALT); row.pack(fill="x", padx=5, pady=4)
                var = BooleanVar(value=bool(stage['is_completed']))
                ctk.CTkCheckBox(row, text=stage['title'], variable=var, text_color=TEXT,
                    command=lambda sid=stage['id'], v=var: (self.database.set_stage_completed(sid,v.get()), self.notify_telegram("Изменён этап квеста", self.database.get_quest(quest_id).get('title','')), refresh())).pack(side="left", padx=8, pady=7)
                ctk.CTkButton(row, text="↑", width=28, command=lambda sid=stage['id']: (self.database.move_stage(sid,-1),refresh())).pack(side="right", padx=2)
                ctk.CTkButton(row, text="↓", width=28, command=lambda sid=stage['id']: (self.database.move_stage(sid,1),refresh())).pack(side="right", padx=2)
                ctk.CTkButton(row, text="×", width=28, fg_color=DANGER, command=lambda sid=stage['id']: (self.database.delete_stage(sid), self.notify_telegram("Удалён этап квеста", self.database.get_quest(quest_id).get('title','')), refresh())).pack(side="right", padx=4)
        def add():
            try: self.database.add_stage(quest_id, entry.get()); self.notify_telegram("Добавлен этап квеста", self.database.get_quest(quest_id).get('title','')); entry.delete(0,'end'); refresh()
            except Exception as e: messagebox.showerror("Этап не добавлен",str(e),parent=win)
        ctk.CTkButton(win, text="Добавить этап", command=add, fg_color="#806B4B").pack(pady=(0,12))
        refresh()

    def show_history(self, quest_id=None):
        if not self.database: return
        win = ctk.CTkToplevel(self); win.title("История летописи"); win.geometry("760x520"); win.configure(fg_color=BG)
        ctk.CTkLabel(win, text="✦  ХРОНИКА ИЗМЕНЕНИЙ  ✦", text_color=GOLD,
                     font=ctk.CTkFont(size=18, weight="bold")).pack(pady=12)
        box = ctk.CTkTextbox(win, fg_color=PANEL, text_color=TEXT, wrap="word"); box.pack(fill="both",expand=True,padx=16,pady=12)
        for item in self.database.get_history(quest_id):
            box.insert("end", f"[{item['created_at']}] · Квест #{item['quest_id']} · {item['action']}\n")
            if item.get('field_name'):
                box.insert("end", f"  {item['field_name']}: {item.get('old_value') or '—'} → {item.get('new_value') or '—'}\n")
            box.insert("end", f"  Источник: {item.get('source') or 'не указан'}\n\n")
        box.configure(state="disabled")

    def show_trash(self):
        if not self.database: return
        win = ctk.CTkToplevel(self); win.title("Корзина кампании"); win.geometry("680x520"); win.configure(fg_color=BG)
        ctk.CTkLabel(win, text="✦  КОРЗИНА ЛЕТОПИСИ  ✦", text_color=GOLD,
                     font=ctk.CTkFont(size=18, weight="bold")).pack(pady=12)
        listing = ctk.CTkScrollableFrame(win, fg_color=PANEL); listing.pack(fill="both",expand=True,padx=16,pady=8)
        def refresh():
            for w in listing.winfo_children(): w.destroy()
            for q in self.database.get_trash():
                row=ctk.CTkFrame(listing,fg_color=PANEL_ALT); row.pack(fill="x",pady=4,padx=4)
                ctk.CTkLabel(row,text=f"#{q['id']} · {q['title']}\nУдалён: {q.get('deleted_at')}",text_color=TEXT,justify="left").pack(side="left",padx=8,pady=8)
                ctk.CTkButton(row,text="Восстановить",width=105,command=lambda i=q['id']:(self.database.restore_quest(i),refresh(),self.refresh_quests())).pack(side="right",padx=5)
                ctk.CTkButton(row,text="Удалить навсегда",width=120,fg_color=DANGER,command=lambda i=q['id']: permanent(i)).pack(side="right",padx=5)
        def permanent(i):
            if messagebox.askyesno("Окончательное удаление","Удалить запись и её этапы навсегда? История изменений останется.",parent=win):
                profile_dir = self.config_manager._get_profile_dir(self.current_profile.profile_id)
                BackupManager(profile_dir / "backups").create_backup(self.database.database_path, "before_permanent_delete")
                self.database.permanently_delete_quest(i); refresh()
        def empty():
            if messagebox.askyesno("Очистить корзину","Удалить все записи из корзины без возможности восстановления? Перед этим будет создана резервная копия.",parent=win):
                profile_dir = self.config_manager._get_profile_dir(self.current_profile.profile_id)
                BackupManager(profile_dir / "backups").create_backup(self.database.database_path, "before_empty_trash")
                self.database.empty_trash(); refresh()
        ctk.CTkButton(win,text="Очистить корзину",fg_color=DANGER,command=empty).pack(pady=10)
        refresh()

    def add_campaign_dialog(self):
        dialog = ctk.CTkToplevel(self)
        dialog.title("Новая кампания")
        dialog.geometry("540x510")
        dialog.configure(fg_color=BG)
        dialog.transient(self)
        dialog.grab_set()
        ctk.CTkLabel(dialog, text="✦  ОСНОВАНИЕ НОВОЙ ЛЕТОПИСИ  ✦", text_color=GOLD,
                     font=ctk.CTkFont(size=17, weight="bold")).pack(pady=(20, 8))
        fields = {}
        definitions = [
            ("Название кампании", "Например, Забытые королевства"),
            ("Токен Telegram-бота", "Токен от BotFather"),
            ("ID Telegram-чата", "-1001234567890"),
            ("Файл базы данных", "quests.db"),
        ]
        for index, (name, placeholder) in enumerate(definitions):
            ctk.CTkLabel(dialog, text=name, text_color=MUTED).pack(anchor="w", padx=24, pady=(12 if index == 0 else 8, 4))
            entry = ctk.CTkEntry(dialog, placeholder_text=placeholder, show="*" if index == 1 else "",
                                 fg_color=PANEL, border_color="#4A5263")
            entry.pack(fill="x", padx=24)
            fields[name] = entry
        fields["Файл базы данных"].insert(0, "quests.db")
        ctk.CTkLabel(dialog, text="Токен хранится в системном хранилище Windows, не в файле настроек.",
                     text_color=MUTED, wraplength=470, justify="left").pack(anchor="w", padx=24, pady=12)

        def failed(error_text):
            save_button.configure(state="normal", text="Проверить и создать кампанию")
            self.set_status("Не удалось создать кампанию.")
            messagebox.showerror("Ошибка подключения", error_text, parent=dialog)

        def done(profile, username, chat_title):
            dialog.destroy()
            self.refresh_profiles()
            self.profile_menu.set(profile.profile_name)
            self.load_profile(profile)
            self.set_status(f"Связь установлена: @{username} → {chat_title}")
            messagebox.showinfo("Кампания создана", f"«{profile.profile_name}» готова к приключениям.\nБот: @{username}\nЧат: {chat_title}")

        def create():
            name = fields["Название кампании"].get().strip()
            token = fields["Токен Telegram-бота"].get().strip()
            chat_text = fields["ID Telegram-чата"].get().strip()
            db_name = fields["Файл базы данных"].get().strip()
            try:
                chat_id = int(chat_text)
                if not name or not token:
                    raise ValueError("Заполните название кампании и токен.")
            except ValueError as error:
                messagebox.showerror("Проверьте данные", str(error), parent=dialog)
                return
            save_button.configure(state="disabled", text="Проверяем подключение…")
            self.set_status("Проверяем Telegram и создаём кампанию…")
            def worker():
                try:
                    me, chat = TelegramService.validate_connection(token, chat_id)
                    profile = self.config_manager.create_profile(name, token, chat_id, db_name)
                    self._safe_after(lambda: done(profile, me.username, getattr(chat, "title", "чат")))
                except Exception as error:
                    self._safe_after(lambda error_text=str(error): failed(error_text))
            threading.Thread(target=worker, daemon=True).start()

        save_button = ctk.CTkButton(dialog, text="Проверить и создать кампанию", command=create,
                                    fg_color="#806B4B", hover_color="#9B8056", text_color="#17130D")
        save_button.pack(fill="x", padx=24, pady=(4, 22))

    def telegram_for_current(self):
        if not self.current_profile or not self.telegram_service:
            raise RuntimeError("Telegram не подключён. Проверьте токен и настройки кампании.")
        return self.telegram_service

    def send_single_quest(self, quest):
        # Сервис фиксируется до запуска потока: смена кампании не перенаправит задачу.
        service = self.telegram_for_current()
        self.run_telegram_task(
            lambda service=service, quest=dict(quest): service.send_quest(quest),
            "Квест отправлен в Telegram."
        )

    def send_snapshot(self):
        if not self.database:
            return
        service = self.telegram_for_current()
        self.run_telegram_task(
            lambda service=service: service.send_snapshot(),
            "Закреплённая летопись создана или обновлена."
        )

    def update_existing_snapshot(self):
        if not self.database or not self.telegram_service or not self.database.get_setting("snapshot_msg_id"):
            return
        service = self.telegram_service
        threading.Thread(
            target=lambda service=service: self._background_snapshot_update(service),
            name="QuestbookSnapshotUpdate", daemon=True
        ).start()

    def _background_snapshot_update(self, service):
        try:
            service.send_snapshot()
            self._safe_after(lambda: self.set_status("Закреплённая летопись обновлена."))
        except Exception as error:
            self._safe_after(lambda error_text=str(error): self.set_status(f"Летопись не обновлена: {error_text}"))

    def run_telegram_task(self, task, success_text):
        self.set_status("Отправляем запрос в Telegram…")
        def worker():
            try:
                task()
                self._safe_after(lambda: self.set_status(success_text))
            except Exception as error:
                self._safe_after(lambda error_text=str(error): self.telegram_error(error_text))
        threading.Thread(target=worker, name="QuestbookTelegramTask", daemon=True).start()

    def telegram_error(self, error_text):
        self.set_status("Ошибка Telegram.")
        messagebox.showerror("Ошибка Telegram", error_text)

    def create_backup(self):
        if not self.current_profile or not self.database:
            messagebox.showinfo("Нет кампании", "Сначала выберите кампанию.")
            return
        try:
            profile_dir = self.config_manager._get_profile_dir(self.current_profile.profile_id)
            manager = BackupManager(profile_dir / "backups")
            backup = manager.create_backup(self.database.database_path, "manual")
            win = ctk.CTkToplevel(self)
            win.title("Резервные копии кампании")
            win.geometry("690x480")
            win.configure(fg_color=BG)
            ctk.CTkLabel(win, text="✦  ХРАНИЛИЩЕ РЕЗЕРВНЫХ КОПИЙ  ✦", text_color=GOLD,
                         font=ctk.CTkFont(size=18, weight="bold")).pack(pady=14)
            ctk.CTkLabel(win, text=f"Создана копия: {backup.name}", text_color=TEXT).pack(pady=4)
            listing = ctk.CTkScrollableFrame(win, fg_color=PANEL)
            listing.pack(fill="both", expand=True, padx=16, pady=12)
            for item in manager.list_backups():
                row = ctk.CTkFrame(listing, fg_color=PANEL_ALT)
                row.pack(fill="x", padx=4, pady=4)
                ctk.CTkLabel(row, text=f"{item.name} · {item.stat().st_size // 1024} КБ",
                             text_color=TEXT, anchor="w").pack(side="left", padx=10, pady=9, fill="x", expand=True)
                def restore(path=item):
                    if not messagebox.askyesno("Восстановление базы",
                        f"Заменить текущую базу копией {path.name}? Перед восстановлением будет создана отдельная страховочная копия.", parent=win):
                        return
                    try:
                        manager.restore_backup(path, self.database.database_path)
                        self.database = QuestDatabase(self.database.database_path)
                        # TelegramService использует объект БД кампании; обновляем ссылку после restore.
                        if self.telegram_service:
                            self.telegram_service.database = self.database
                        self.refresh_quests()
                        self.update_existing_snapshot()
                        messagebox.showinfo("Восстановление завершено", "База восстановлена и проверена.", parent=win)
                    except Exception as error:
                        messagebox.showerror("Ошибка восстановления", str(error), parent=win)
                ctk.CTkButton(row, text="Восстановить", width=112, command=restore,
                              fg_color="#66543B", hover_color="#806B4B").pack(side="right", padx=8)
            self.set_status(f"Резервная копия создана: {backup.name}")
        except Exception as error:
            messagebox.showerror("Ошибка резервного копирования", str(error))


if __name__ == "__main__":
    app = QuestbookApp()
    app.mainloop()
