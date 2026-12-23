# Ход операции на значке (просьба владельца, 24.12.2026): полоска зелёная и толстая вместо серой в 3 точки,
# а нажатие на такой значок показывает окно самой операции. Какое окно показать, решает служба org.avix.DockProgress
# (виджеты, dock_progress.py); если её нет или это не её значок, нажатие работает как обычно.
# Запускается в папке исходников plank-0.11.89.
p = "lib/Drawing/DockTheme.vala"
s = open(p, encoding="utf-8").read()
start = s.index("\t\t\t// FIXME enhance scalability and adjustments depending on icon-size\n", s.index("public void draw_item_progress"))
end = s.index("\t\t/**\n", start)
s = s[:start] + '''\t\t\t// AVIX: видно и на значке в 36 точек
			var height = Math.round (double.max (7.0, double.min (20.0, 0.21 * icon_size)));
			var line = height - 3.0;
			var left = x + height / 2.0 + 0.5;
			var right = x + icon_size - height / 2.0 - 0.5;
			y += icon_size - height / 2.0;
			
			cr.save ();
			cr.set_line_cap (Cairo.LineCap.ROUND);
			cr.set_line_width (height);
			cr.set_source_rgba (0.05, 0.07, 0.10, 0.92);
			cr.move_to (left, y);
			cr.line_to (right, y);
			cr.stroke ();
			cr.set_line_width (line);
			cr.set_source_rgb (0.30, 0.33, 0.38);
			cr.move_to (left, y);
			cr.line_to (right, y);
			cr.stroke ();
			if (progress > 0.0) {
				var done = (right - left) * progress;
				cr.set_source_rgb (0.18, 0.80, 0.36);
				// Mirror progress-bar for RTL environments
				if (Gtk.Widget.get_default_direction () == Gtk.TextDirection.RTL) {
					cr.move_to (right, y);
					cr.line_to (right - done, y);
				} else {
					cr.move_to (left, y);
					cr.line_to (left + done, y);
				}
				cr.stroke ();
			}
			cr.restore ();
		}
		
''' + s[end:]
open(p, "w", encoding="utf-8").write(s)

p = "lib/Items/ApplicationDockItem.vala"
s = open(p, encoding="utf-8").read()
old = '''		protected override AnimationType on_clicked (PopupButton button, Gdk.ModifierType mod, uint32 event_time)
		{
'''
assert s.count(old) == 1
s = s.replace(old, old + '''			// AVIX: идёт операция — показать её окно
			if (button == PopupButton.LEFT && ProgressVisible && (mod & Gdk.ModifierType.CONTROL_MASK) == 0) {
				show_operation.begin (mod, event_time);
				return AnimationType.DARKEN;
			}
			
			return clicked_as_usual (button, mod, event_time);
		}
		
		async void show_operation (Gdk.ModifierType mod, uint32 event_time)
		{
			var shown = false;
			try {
				var bus = yield Bus.get (BusType.SESSION);
				var answer = yield bus.call ("org.avix.DockProgress", "/org/avix/DockProgress", "org.avix.DockProgress", "Show",
					new Variant ("(su)", Prefs.Launcher, event_time), new VariantType ("(b)"), DBusCallFlags.NO_AUTO_START, 1500);
				answer.get ("(b)", out shown);
			} catch (Error e) {
				debug ("Operation window: %s", e.message);
			}
			if (!shown)
				clicked_as_usual (PopupButton.LEFT, mod, event_time);
		}
		
		AnimationType clicked_as_usual (PopupButton button, Gdk.ModifierType mod, uint32 event_time)
		{
''')
open(p, "w", encoding="utf-8").write(s)
print("progress bar and click patched")
