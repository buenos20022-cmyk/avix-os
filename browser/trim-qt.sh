#!/bin/bash
# Убирает из PyQt6 всё, что не нужно AVIX Браузеру (Qt Quick 3D, Designer, Bluetooth и т.д.).
# Использование: trim-qt.sh <каталог site-packages/PyQt6>
set -e
P="$1"; [ -d "$P/Qt6/lib" ] || { echo "нет $P/Qt6/lib" >&2; exit 1; }
KEEP_MODS="QtCore QtGui QtWidgets QtNetwork QtWebChannel QtWebEngineCore QtWebEngineWidgets QtPrintSupport QtDBus"
cd "$P"
for f in Qt*.abi3.so; do
  m="${f%%.abi3.so}"
  echo " $KEEP_MODS " | grep -q " $m " || rm -f "$f" "$m.pyi"
done
rm -rf uic lupdate bindings Qt6/qml Qt6/qsci __pycache__
rm -f ./*.pyi
# библиотеки: оставляем только то, что реально подгружают оставшиеся модули, плагины и QtWebEngineProcess
cd Qt6
for d in plugins/*; do
  case "${d#plugins/}" in
    platforms|platformthemes|platforminputcontexts|imageformats|iconengines|xcbglintegrations|tls|printsupport|egldeviceintegrations|generic|networkinformation) ;;
    *) rm -rf "$d" ;;
  esac
done
rm -f plugins/platforms/*wayland* plugins/platforms/libqvnc* plugins/platforms/libqvkkhrdisplay* plugins/platforms/libqlinuxfb* \
      plugins/platforms/libqeglfs* plugins/platforms/libqminimalegl* plugins/platforms/libqoffscreen* 2>/dev/null || true
roots=$(ls ../*.abi3.so libexec/QtWebEngineProcess; find plugins -name '*.so')
need=$(mktemp)
for r in $roots; do
  LD_LIBRARY_PATH="$PWD/lib" ldd "$r" 2>/dev/null | awk '{print $1}' | grep '^libQt6' || true
done | sort -u > "$need"
# замыкание зависимостей
while :; do
  before=$(wc -l < "$need")
  for l in $(cat "$need"); do
    [ -e "lib/$l" ] && LD_LIBRARY_PATH="$PWD/lib" ldd "lib/$l" 2>/dev/null | awk '{print $1}' | grep '^libQt6' || true
  done | cat - "$need" | sort -u > "$need.2"; mv "$need.2" "$need"
  [ "$(wc -l < "$need")" = "$before" ] && break
done
for f in lib/libQt6*.so*; do
  base=$(basename "$f"); soname="${base%%.so*}.so.6"
  grep -qx "$soname" "$need" || rm -f "$f"
done
# ffmpeg из комплекта нужен только QtMultimedia (у движка Chromium свой)
rm -f lib/libavcodec.so* lib/libavformat.so* lib/libavutil.so* lib/libswresample.so* lib/libswscale.so*
rm -rf plugins/egldeviceintegrations; rm -f lib/libQt6EglFSDeviceIntegration.so*
# плагины, которым теперь не хватает библиотек, тоже убираем
for p in $(find plugins -name '*.so'); do
  LD_LIBRARY_PATH="$PWD/lib" ldd "$p" 2>/dev/null | grep -q 'libQt6.*not found' && rm -f "$p"
done
# переводы: только русский и английский
find translations -maxdepth 1 -name '*.qm' ! -name '*_ru.qm' ! -name '*_en.qm' -delete
find translations/qtwebengine_locales -name '*.pak' ! -name 'ru.pak' ! -name 'en-US.pak' -delete
rm -f resources/qtwebengine_devtools_resources.pak
rm -f "$need"
echo "PyQt6 после очистки: $(du -sh "$P" | cut -f1)"
