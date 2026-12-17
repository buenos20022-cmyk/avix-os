# AVIX App Manager

Простой Менеджер приложений для Linux с помощником — роботом **Виксом**.
Найти, установить, удалить и обновить программы — без пароля администратора.
Из проекта [AVIX OS](https://github.com/@OWNER@/avix-os), но работает в любом Linux.

*English below.*

![Менеджер приложений и Викс / App Manager with Vix](screenshot.png)

## Что умеет

**Без пароля, в папке пользователя:**
- **Flathub** — поиск, установка, удаление, обновление (`flatpak --user`). Поиск мгновенный:
  каталог разбирается раз в сутки и хранится в `~/.cache/avix-manager`.
- **AppImage** — «Добавить AppImage…»: файл кладётся в `~/Applications`, ярлык появляется в меню.

**Системное (нужен пароль):** Менеджер не просит пароль сам, а показывает готовую команду
с кнопкой «Скопировать» — вы всегда видите, что будет сделано.
- программы Ubuntu/Debian (apt) — поиск, установка, удаление, обновление;
- Flatpak, поставленные для всех пользователей.

Викс двигается, только когда занят делом, а в покое картинка стоит —
окно не тратит процессор и подходит для удалённого рабочего стола.

## Установка

```sh
git clone https://github.com/@OWNER@/avix-manager.git
cd avix-manager
./install.sh                 # для себя, без пароля
```

Для всех пользователей: `sudo ./install.sh --system`. Удалить: `./install.sh --uninstall`.
Нужны Python 3, GTK 3 и, для Flathub, `flatpak`. Раздел apt работает в Ubuntu и Debian,
Flathub и AppImage — в любом дистрибутиве.

Запуск: «Менеджер приложений» в меню или `avix-manager`.

---

## English

A simple App Manager for Linux with a helper — **Vix** the robot. Find, install, remove and update
applications without the administrator password. Part of [AVIX OS](https://github.com/@OWNER@/avix-os),
but it runs on any Linux. The interface is in Russian for now.

- **Flathub** (no root, `flatpak --user`): search, install, remove, update; instant search from a daily cache.
- **AppImage**: “Add AppImage…” puts the file into `~/Applications` and adds a menu entry.
- **System packages** (apt on Ubuntu/Debian, system-wide Flatpak): the manager never asks for your password —
  it shows the exact command with a Copy button, so you always see what will run.

Vix animates only while working; when idle the window is static, so it is light on CPU and remote desktops.

**Install:** `./install.sh` (current user) or `sudo ./install.sh --system`; remove with `--uninstall`.
Requires Python 3, GTK 3 (PyGObject), pycairo, and `flatpak` for Flathub.

## Лицензия / License

GNU GPL версии 3 или более поздней — см. [LICENSE](LICENSE).
GNU General Public License v3.0 or later — see [LICENSE](LICENSE).
