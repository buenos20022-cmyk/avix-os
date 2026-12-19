# Меню значка в доке: «Добавить ярлык на рабочий стол» (владелец 19.12.2026: привычно тем, кто пришёл с Windows).
# Ярлык создаёт /usr/local/bin/avix-desktop-shortcut. Запускается в папке исходников plank-0.11.89.
p = "lib/Items/ApplicationDockItem.vala"
s = open(p, encoding="utf-8").read()
old = "\t\t\t\titem.activate.connect (() => pin_launcher ());\n\t\t\t\titems.add (item);\n\t\t\t}\n"
assert s.count(old) == 1
new = old + '''\t\t\t
\t\t\tvar avix_launcher = Launcher;
\t\t\tif (!is_window () && avix_launcher != null && avix_launcher.has_suffix (".desktop")
\t\t\t\t&& FileUtils.test ("/usr/local/bin/avix-desktop-shortcut", FileTest.IS_EXECUTABLE)) {
\t\t\t\tvar avix_ru = Intl.get_language_names ()[0].has_prefix ("ru");
\t\t\t\tvar item = create_menu_item (avix_ru ? "Добавить ярлык на рабочий стол" : "Add shortcut to desktop", "user-desktop");
\t\t\t\titem.activate.connect (() => {
\t\t\t\t\ttry {
\t\t\t\t\t\tProcess.spawn_async (null, { "/usr/local/bin/avix-desktop-shortcut", avix_launcher }, null, 0, null, null);
\t\t\t\t\t} catch (SpawnError e) {
\t\t\t\t\t\twarning (e.message);
\t\t\t\t\t}
\t\t\t\t});
\t\t\t\titems.add (item);
\t\t\t}
'''
open(p, "w", encoding="utf-8").write(s.replace(old, new))
print("desktop shortcut patched")
