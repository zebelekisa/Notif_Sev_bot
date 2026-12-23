"""Команды группы доступны только в личном диалоге."""
import config
from storage.groups import Groups

GROUP_MENU = "👥 Моя группа"
SAFE = "✅ Я в безопасности"
NEED_HELP = "🆘 Мне нужна помощь"
SUMMARY = "📊 Сводка группы"


class GroupCommands:
    def __init__(self, storage, send):
        self.groups = Groups(storage)
        self.send = send

    def send_codes(self, peer, group, codes):
        if not codes:
            self.send(peer, "Нет неиспользованных приглашений.")
            return
        self.send(peer, f"Группа {group}: приглашений — {len(codes)}. "
                        "Разошлите каждому его код лично. Не публикуйте список. Коды действуют 7 дней.")
        for start in range(0, len(codes), 12):
            self.send(peer, "\n".join(f"{name}: /join {code}" for name, code in codes[start:start+12]))

    def handle(self, peer, text, menu_keyboard=None):
        admin = config.ADMIN_VK_ID > 0 and peer == config.ADMIN_VK_ID
        parts = text.split(maxsplit=1)
        if not parts:
            return False
        command, arg = parts[0].lower(), parts[1] if len(parts) == 2 else ""
        if text == GROUP_MENU or command == "/group":
            member = self.groups.membership(peer)
            if member:
                group, _, is_starosta = member
                message = f"Группа: {group}\nРоль: {'староста' if is_starosta else 'студент'}."
                message += "\nДобровольные отметки видны координатору до 2 часов. /leave_group — выйти и удалить данные группы."
            else:
                message = ("Для регистрации получите личный код у администратора. "
                           "После /join КОД бот попросит подтвердить добровольное согласие на связь ФИО и VK ID "
                           "для учёта группы и передачу временной отметки старосте/администратору. "
                           "Новости доступны без регистрации. /leave_group — удалить данные группы.")
            if admin:
                message += ("\n\nАдминистрирование:\n/group_create ГРУППА + список с новой строки"
                            "\n/group_add ГРУППА + список с новой строки\n/group_codes ГРУППА"
                            "\n/starosta ГРУППА VK_ID\n/summary ГРУППА\n/group_delete ГРУППА CONFIRM")
            self.send(peer, message, menu_keyboard)
            return True
        if command in ("/group_create", "/group_add", "/group_codes", "/starosta", "/group_delete") and not admin:
            self.send(peer, "Команда доступна только администратору.")
            return True
        try:
            if command in ("/group_create", "/group_add"):
                lines = arg.splitlines()
                if not lines:
                    raise ValueError("Первая строка: команда и название группы. Далее по одному имени на строку.")
                group = lines[0].strip()
                codes = self.groups.add_roster(group, lines[1:], create=command == "/group_create")
                self.send_codes(peer, group, codes)
            elif command == "/group_codes":
                self.send_codes(peer, arg, self.groups.renew_codes(arg))
            elif command == "/group_delete":
                fields = arg.split()
                if len(fields) != 2 or fields[1] != "CONFIRM":
                    raise ValueError("Для удаления всей группы и её данных: /group_delete ГРУППА CONFIRM")
                removed = self.groups.delete_group(fields[0])
                self.send(peer, "Группа и данные удалены." if removed else "Группа не найдена.")
            elif command == "/starosta":
                fields = arg.split()
                if len(fields) != 2 or not fields[1].isdigit() or int(fields[1]) <= 0:
                    raise ValueError("Формат: /starosta НАЗВАНИЕ VK_ID")
                self.groups.assign_starosta(fields[0], int(fields[1]))
                self.send(peer, "Староста назначен.")
            elif command == "/join":
                if not arg or len(arg) != 16 or not all(c.isascii() and (c.isalnum() or c in "_-") for c in arg):
                    raise ValueError("Получите личный код у администратора: /join КОД.")
                self.send(peer, "Регистрация добровольна. При подтверждении бот связывает ФИО (или условный "
                                "идентификатор) с VK ID и группой. Свежие отметки доступны администратору и старосте "
                                "группы; запрос помощи отправляется старосте. Выход и удаление данных: /leave_group. "
                                "Новости доступны без регистрации.\nЕсли согласны, отправьте:\n/confirm_join " + arg)
            elif command == "/confirm_join":
                group, _ = self.groups.join(peer, arg.strip())
                self.send(peer, f"Регистрация завершена: {group}. Отметки добровольны. "
                                "Для удаления данных группы: /leave_group.", menu_keyboard)
            elif command == "/leave_group":
                removed = self.groups.leave(peer)
                self.send(peer, "Данные группы удалены." if removed else "Вы не зарегистрированы в группе.")
            elif command == "/safe" or text == SAFE:
                self.groups.set_status(peer, "safe")
                self.send(peer, "Отметка «Я в безопасности» сохранена на 2 часа. "
                                "Она означает только ваше сообщение, а не проверку обстановки.")
            elif command == "/need_help" or text == NEED_HELP:
                group, name, recipient, already_sent = self.groups.set_status(peer, "need_help")
                # Не сообщаем адреса и не обещаем реагирования экстренных служб.
                delivered = already_sent
                if recipient and not already_sent:
                    delivered = self.send(recipient, f"Студент группы {group}: {name} сообщил, "
                                                   "что нуждается в помощи. Свяжитесь с ним лично. "
                                                   "Это добровольная отметка, не вызов экстренных служб.")
                    if delivered:
                        self.groups.mark_help_sent(peer)
                self.send(peer, ("Отметка сохранена. Сообщение передано старосте; его прочтение не подтверждено."
                                if delivered else "Отметка сохранена, но доставка старосте не подтверждена.")
                                + " При непосредственной угрозе обращайтесь в официальные экстренные службы; не ждите ответа бота.")
            elif command == "/summary" or text == SUMMARY:
                group, total, registered, safe, help_names = self.groups.summary(peer, arg.strip() or None, admin)
                self.send(peer, f"Группа {group}\nПо списку: {total}\nЗарегистрированы: {registered}\n"
                                f"Сообщили, что в безопасности: {safe}\nЗапросили помощь: {len(help_names)}\n"
                                f"Нет свежей отметки: {total-safe-len(help_names)}\n"
                                "Учитываются добровольные отметки за последние 2 часа."
                                + ("\n\nЗапросили помощь:\n" + "\n".join(help_names) if help_names else ""))
            else:
                return False
        except ValueError as exc:
            self.send(peer, str(exc))
        return True
