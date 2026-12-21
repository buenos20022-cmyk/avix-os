"""«Отправить на диск» в проводнике Thunar: копирует выбранное в папку AVIX на диске.

Запуск: multidisk-send КЛЮЧ_ДИСКА ФАЙЛ… Файлы на компьютере остаются, на диске ничего не затирается:
повтор того же файла пропускается, другой файл с тем же именем получает номер.
Пункты меню — по одному на каждый диск, в который выполнен вход; их ставит update_menu().
"""
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import core

UCA = Path.home() / ".config" / "Thunar" / "uca.xml"
ID_PREFIX = "multidisk-send-"
SUBMENU = "Отправить на диск"
COMMAND = "/usr/bin/multidisk-send"
KINDS = ("directories", "audio-files", "image-files", "other-files", "text-files", "video-files")


def notify(title, text, icon="folder-remote"):
    q = lambda s: "'" + s.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n") + "'"
    body = text.replace("&", "&amp;").replace("<", "&lt;")
    try:
        subprocess.run(["gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications",
                        "--object-path", "/org/freedesktop/Notifications",
                        "--method", "org.freedesktop.Notifications.Notify",
                        q(core.APP_NAME), "0", q(icon), q(title), q(body), "[]", "{}", "8000"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass


def send(key, paths) -> int:
    account = core.account_by_id(key)  # «google» или «google:1»
    if not account:
        notify("Не отправлено", f"Неизвестный диск: {key}", "dialog-error")
        return 2
    provider = account.provider
    many = len(core.accounts(provider.key)) > 1
    disk = _title(account, many)
    if not account.signed_in():
        notify("Не отправлено", f"Сначала войдите в {provider.name} в программе {core.APP_NAME}", "dialog-error")
        return 1
    paths = [p for p in paths if p]
    if not paths:
        return 0
    client = core.make_client(account)
    what = f"«{Path(paths[0]).name}»" if len(paths) == 1 else f"объектов: {len(paths)}"
    notify(f"Копирую {provider.where.split(' ', 1)[0]} {disk}", f"{what} → папка AVIX")
    try:
        if not any(i["name"] == core.SEND_FOLDER.strip("/") and i["type"] == "dir"
                   for i in client.list_remote("/")):
            client.make_folder(core.SEND_FOLDER)
        result = core.Uploader(client, paths, core.SEND_FOLDER, lambda *a: None).run()
    except Exception as e:  # noqa: BLE001 — человек увидит причину в уведомлении
        notify("Не отправлено", str(e), "dialog-error")
        return 1
    parts = []
    if result["done"]:
        parts.append(f"Скопировано файлов: {result['done']}")
    if result["skipped"]:
        parts.append(f"уже были: {result['skipped']}")
    if result["errors"]:
        parts.append(f"не вышло: {len(result['errors'])}")
        notify(f"{disk}: получилось не всё", "\n".join(result["errors"][:5]), "dialog-warning")
    notify(f"Готово: {disk}, папка AVIX", ", ".join(parts) or "Нечего копировать")
    return 1 if result["errors"] else 0


def _title(account, many):
    """Подпись пункта: просто «Google Диск», а если аккаунтов несколько — «Google Диск — Имя»."""
    label = account.label
    return f"{account.provider.name} — {label}" if many and label != account.provider.name else account.provider.name


def _action(account, title):
    ident = account.provider.key if account.slot == 0 else account.id
    a = ET.Element("action")
    for tag, text in (("icon", "folder-remote"), ("name", title), ("submenu", SUBMENU),
                      ("unique-id", ID_PREFIX + ident.replace(":", "-")), ("command", f"{COMMAND} {ident} %F"),
                      ("description", f"Скопировать выбранное {account.provider.where} в папку AVIX"),
                      ("range", ""), ("patterns", "*")):
        ET.SubElement(a, tag).text = text
    for tag in KINDS:
        ET.SubElement(a, tag)
    return a


def update_menu(accounts, path=UCA):
    """Пункты «Отправить на диск» — ровно для этих аккаунтов. Чужие пункты меню не трогает."""
    try:
        tree = ET.parse(path)
        root = tree.getroot()
    except FileNotFoundError:
        root = ET.Element("actions")
        tree = ET.ElementTree(root)
    except ET.ParseError:
        return False  # файл испорчен не нами: лучше без пунктов, чем затереть чужие
    order = list(core.PROVIDERS)
    accounts = sorted(accounts, key=lambda a: (order.index(a.provider.key), a.slot))
    count = {k: sum(a.provider.key == k for a in accounts) for k in order}
    want = [_action(a, _title(a, count[a.provider.key] > 1)) for a in accounts]
    ours = [a for a in root.findall("action") if (a.findtext("unique-id") or "").startswith(ID_PREFIX)]
    sig = lambda acts: [(x.findtext("unique-id"), x.findtext("name"), x.findtext("command")) for x in acts]
    if sig(ours) == sig(want):
        return True
    for a in ours:
        root.remove(a)
    for a in want:
        root.append(a)
    ET.indent(tree, "\t")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".multidisk-tmp")
    tree.write(tmp, encoding="UTF-8", xml_declaration=True)
    os.replace(tmp, path)  # Thunar следит за файлом и перечитает меню сам
    return True


def signed_accounts():
    return [a for key in core.PROVIDERS for a in core.accounts(key)]


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--menu":
        update_menu(signed_accounts())
        sys.exit(0)
    if len(sys.argv) < 3:
        print("multidisk-send ДИСК ФАЙЛ…  (диски: " + ", ".join(core.PROVIDERS) + ")", file=sys.stderr)
        sys.exit(2)
    sys.exit(send(sys.argv[1], sys.argv[2:]))
