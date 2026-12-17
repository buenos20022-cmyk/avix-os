# AVIX Widgets

Виджеты рабочего стола для Linux: красивые, чёткие при любом размере, без лишней нагрузки.
Из проекта [AVIX OS](https://github.com/@OWNER@/avix-os), но работают в любом Linux с X11.

*English below.*

![Окно «Виджеты» / Widgets settings](screenshot.png)

## Что есть

- **Цифровые часы** с календарём месяца и часовым поясом любого города
- **Стрелочные часы**
- **Календарь**
- **Погода** (open-meteo.com, без ключей и регистрации)
- **Процессор и память**
- **Курсы валют** с флагами стран (open.er-api.com)
- **Новости** — любая лента RSS
- **Показ слайдов** из вашей папки с картинками
- **Головоломка**
- **Дней до…** — обратный отсчёт до события
- **Заметка** с напоминанием и смайликами

Виджет — прозрачное окно поверх обоев, под всеми окнами. Перетаскивается мышью, правая кнопка — меню.
В окне «Виджеты» их включают, добавляют копии со своими настройками, меняют размер, прозрачность
и стеклянную подложку. Сеть нужна только погоде, валюте и новостям, и только когда они включены.

## Установка

Нужны Python 3 и GTK 3 — в большинстве дистрибутивов они уже есть.

```sh
git clone https://github.com/@OWNER@/avix-widgets.git
cd avix-widgets
./install.sh                 # для себя, без пароля
```

Для всех пользователей: `sudo ./install.sh --system`. Удалить: `./install.sh --uninstall`.
Если чего-то не хватает, установщик подскажет команду для Ubuntu/Debian/Mint, Fedora и Arch.

Запуск: «Виджеты» в меню или `avix-widgets --settings`. При следующем входе виджеты стартуют сами.

**Где работает:** сеансы X11 — Xfce, MATE, Cinnamon, LXDE, Openbox. В Wayland (GNOME и KDE по умолчанию)
окна виджетов могут вести себя иначе. Настройки хранятся в `~/.config/avix/widgets.json`.

---

## English

Desktop widgets for Linux: good-looking, crisp at any size, light on resources.
Part of [AVIX OS](https://github.com/@OWNER@/avix-os), but they run on any Linux with X11.
The interface is in Russian for now.

**Widgets:** digital clock with month calendar and any city's time zone, analog clock, calendar,
weather (open-meteo.com, no API keys), CPU and memory, currency rates with country flags,
news from any RSS feed, picture slideshow, puzzle, countdown to a date, sticky note with reminder.

Each widget is a transparent window above the wallpaper and below all windows; drag it with the mouse,
right-click for a menu. The “Widgets” window turns them on, adds copies with their own settings,
and changes size, opacity and the glass backdrop. Network is used only by weather, currency and news.

**Install:** `./install.sh` (current user, no root) or `sudo ./install.sh --system`;
remove with `--uninstall`. Requires Python 3, GTK 3 (PyGObject) and pycairo; the installer prints the
package names for Ubuntu/Debian/Mint, Fedora and Arch if something is missing.
Works in X11 sessions (Xfce, MATE, Cinnamon, LXDE, Openbox).

## Лицензия / License

GNU GPL версии 3 или более поздней — см. [LICENSE](LICENSE).
GNU General Public License v3.0 or later — see [LICENSE](LICENSE).
