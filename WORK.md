# Кто что делает сейчас

Общий файл для всех Claude, которые работают над AVIX. Читать **перед любой правкой**, чтобы не делать двойную работу.
Подробности и история — в журнале `docs/`, здесь только текущее. Репозиторий публичный: без паролей, ключей, адресов.

## Правила

1. Перед правкой: `git fetch`, прочитать этот файл в свежем `origin/main`.
2. Занять задачу: вписать строку в «В работе», закоммитить **только WORK.md** и сразу отправить в `main`.
   Push отклонён — значит, кто-то успел раньше: `git pull --rebase`, прочитать файл заново, при пересечении выбрать другое.
3. Начинать работу только после успешной отправки. Файлы, занятые другим, не трогать. Нужны — спросить владельца.
4. Это касается и работы без GitHub: сборок на сервере, замены файлов и перезапуска служб в AVIX.
5. Код — в своей ветке, в `main` вливать с согласия владельца. Сам WORK.md отправляется в `main` сразу.
6. Закончил или бросил — перенести строку в «Готово» с номером коммита или убрать. «Готово» держать не длиннее 10 строк.
7. Чужую строку не удалять. Если она старше суток и неясно, жива ли работа, спросить владельца.

Имена: **AVIX** — Claude внутри AVIX на Oracle (arm64). **insgames** — Claude на машине владельца, с доступом к серверам.

Кто какую версию ведёт (владелец, 18.12.2026: «чтобы нам не путаться»): **AVIX** — версия для Oracle (arm64, Ampere; `arm64/`, сборки arm64). **insgames** — x86: Ubuntu 24.04 на insgames (`extras/` под x86, ISO) и 22.04 на imex (`jammy/`). Общие файлы (`overlay/`, правки в `extras/xrdp/*.patch`, `docs/`) — через «В работе», как обычно.

## В работе

| Кто | С какого времени (Минск) | Что | Файлы, службы | Ветка |
|---|---|---|---|---|
| AVIX | 18.12.2026 13:29 | Папки из AVIX на Mac: новая правка `avix-clipboard-dirs-out.patch` (после `avix-clipboard-dirs.patch`), сборка arm64. `install.sh`, архив x86, `jammy/` и `docs/` не трогаю — они у insgames | `extras/xrdp/avix-clipboard-dirs-out.patch`, `extras/xrdp/build-xrdp.sh`, `extras/xrdp/test/`, `arm64/out/xrdp/`; в AVIX — `xrdp-chansrv` | `feat/rdp-folder-copy-out` |
| AVIX | 18.12.2026 13:46 | Виджет «Процессор / Память»: убрать лишнюю полосу между кругами | `overlay/usr/share/avix/widgets/avix_widgets.py`; в AVIX — этот же файл и перезапуск виджетов | `fix/widget-gauge-line` |
| AVIX | 18.12.2026 14:16 | Менеджер приложений: поиск при вводе не работал с AVIX Punto (слово ещё не передано программе) | `overlay/usr/share/avix/manager/avix_manager.py`; в AVIX — этот же файл | `fix/manager-search` |
| AVIX | 18.12.2026 14:18 | Окно «Размер и прокрутка»: каждый подбирает размеры и скорость прокрутки под себя, ничего не зашито; плавная прокрутка в драйвере мыши xorgxrdp | новые `overlay/usr/local/bin/avix-interface`, `overlay/usr/share/applications/avix-interface.desktop`, `extras/xrdp/avix-scroll.patch`, строка в `extras/xrdp/build-xrdp.sh`, `overlay/etc/xdg/autostart/avix-scroll.desktop`, `xinput` в `config/packages.list`. Сделано в ветке, ждёт установки и пробы владельца | `feat/interface-settings` |
| AVIX | 18.12.2026 14:23 | AVIX Punto: слово попадало в исключения навсегда от одного Backspace; имена строчными («linux»); список исключений в окне раскладки. Место и размер новых окон | `overlay/usr/share/avix/punto/avix_punto.py`, `overlay/usr/local/bin/avix-keyboard`; для окон — `xfwm4.xml` в `overlay/etc/xdg`, `overlay/usr/local/bin/avix-fit-windows` | `fix/punto-windows` |
| AVIX | 18.12.2026 | picom с `use-damage = true`: **проба владельца не прошла, «лесенка» вернулась. Ветку не вливать и не собирать, везде оставить `use-damage = false`** | `extras/picom/`, `overlay/etc/xdg/picom.conf`, `arm64/out/picom/` | `fix/picom-damage` |
| AVIX | 18.12.2026 17:50 | Чёрный экран при вводе облачного пароля; AVIX Punto пропускал слова. **Для всех версий:** два общих файла, описание и порядок — в конце `docs/AVIX-на-сервере.md` этой ветки. Вливать вместе с `fix/punto-windows` или после. Проверено на arm64 на отдельном экране, ждёт установки и пробы владельца; на x86 и 22.04 не запускалось | `overlay/usr/local/libexec/avix-remote-gate`, `overlay/usr/share/avix/punto/avix_punto.py` | `fix/gate-black-punto-words` (42b622c) |
| AVIX | 18.12.2026 19:30 | Один значок языка в верхней панели вместо двух («RU» от XFCE и «АЯ» от Punto): RU/EN, клавиша — Punto включён, просто буквы — выключен; левый щелчок переключает язык. Значок в окне «Раскладка клавиатуры», иконка `avix-punto`. Поверх `fix/gate-black-punto-words`. Сделано в ветке, проверено на отдельном экране, ждёт установки и пробы владельца | `overlay/usr/share/avix/punto/`, `overlay/usr/local/bin/avix-keyboard`, `overlay/usr/share/applications/avix-keyboard.desktop`, `overlay/etc/xdg/xfce4/xfconf/xfce-perchannel-xml/xfce4-panel.xml`, новая иконка в `overlay/usr/share/icons/` | `feat/punto-lang-icon` |
| insgames | 18.12.2026 21:00 | AVIX на сервере Google (Ubuntu 24.04, x86, 1 ГБ памяти): установлено и проверено тестовым входом, ждёт пробы владельца. В ветке вместе все свежие ветки AVIX, кроме `fix/picom-damage` и `feat/dock-zoom-50`; xrdp и Plank avix5 собраны под amd64. `jammy/` ещё не пересобран | `extras/` (архив xrdp x86, пакеты plank amd64), новая папка `google/`, журнал; сервер Google | `feat/google-x86` (c982957) |
| AVIX | 18.12.2026 23:25 | Док: 50 мс владельцу не подошли, остаётся avix5 (100 мс), ветка `feat/dock-zoom-50` снята. Окно «Строка меню и док»: размер и увеличение ползунками, как в macOS, вплоть до полного выключения. Сделано, проверено на скрытом экране (arm64), ждёт установки и пробы владельца | `overlay/usr/local/bin/avix-dock-settings` | `feat/dock-zoom-slider` |
| AVIX | 18.12.2026 23:25 | Копирование: папка и файл видны только после окончания; ход и оставшееся время при вставке с компьютера. Сделано, проверено на скрытом экране (arm64), ждёт установки и пробы владельца | `extras/thunar/`, `arm64/out/thunar/`, `overlay/usr/share/avix/widgets/paste_progress.py` | `feat/copy-progress` |
| AVIX | 19.12.2026 | Эталон AVIX OS: все принятые владельцем ветки AVIX в одной, архив xrdp arm64 с обеими правками, подробное описание для insgames | `arm64/`, `docs/`, все файлы веток AVIX из строк выше | `release/etalon` |

## Ждёт

| Что | Кому | После чего |
|---|---|---|
| Архивы xrdp x86 и jammy с `avix-clipboard-dirs-out.patch` (первая правка уже в них, `c7fbe45`), SHA256 в `extras/xrdp/install.sh` | предложено: insgames | отметка о проверке второй правки с Mac |
| Сборка xrdp x86 в GitHub Actions: собирается, тест папок проходит, падает последний шаг; ветка `build/xrdp-x86` | AVIX | решение владельца, нужна ли она |

## Готово

| Когда | Кто | Что | Коммит |
|---|---|---|---|
| 18.12.2026 | insgames | Архивы xrdp x86 и jammy со вставкой папок с Mac (проверено с Mac на insgames); закрытый ключ RDP убран из `jammy/out`, у каждого сервера свой | c7fbe45 |
| 18.12.2026 | AVIX | Вставка папок с Mac в AVIX (arm64), «Отправить в Мои документы», файлы видны только готовыми | 22be1fc |
| 18.12.2026 | insgames | Предел AVIX 3,5 ядра, `machine.slice` CPUWeight=50 | 562f938 |
