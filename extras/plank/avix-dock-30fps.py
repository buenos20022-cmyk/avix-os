# Док не чаще 30 кадров в секунду. Запускается в папке исходников plank-0.11.89.
#
# Plank перерисовывает себя на каждом такте часов GTK (60 Гц) и ещё на каждое движение мыши. Через RDP каждая
# перерисовка — кадр H.264 по сети: при движении мыши по доку выходило около 54 кадров/с полосы 1366x135,
# вдвое чаще видео, и слабый канал не успевал. Анимации идут по времени, поэтому при 30 кадрах их скорость
# та же, только кадров меньше. Последний кадр анимации рисуется всегда.


def edit(path, *pairs):
    text = open(path, encoding="utf-8").read()
    for old, new in pairs:
        assert text.count(old) == 1, (path, text.count(old), old[:80])
        text = text.replace(old, new)
    open(path, "w", encoding="utf-8").write(text)


edit("lib/Drawing/Renderer.vala", (
    """		bool is_updating = false;
""", """		bool is_updating = false;

		// AVIX: не чаще 30 перерисовок в секунду (через RDP каждая — кадр видео по сети)
		const int64 MIN_FRAME_INTERVAL = 30000;
		int64 last_draw_time = 0;
		bool draw_pending = false;

		void queue_draw_limited (int64 time)
		{
			if (time - last_draw_time >= MIN_FRAME_INTERVAL) {
				last_draw_time = time;
				draw_pending = false;
				widget.queue_draw ();
			} else {
				draw_pending = true;
			}
		}
"""), (
    """			force_frame_time_update ();
			initialize_frame (frame_time);
			
			widget.queue_draw ();
			
			if (animation_needed (frame_time)) {
				unowned Gdk.FrameClock? frame_clock = widget.get_frame_clock ();
				frame_clock.begin_updating ();
				is_updating = true;
			}
""", """			force_frame_time_update ();
			initialize_frame (frame_time);
			
			queue_draw_limited (frame_time);
			
			// отложенную перерисовку нарисует следующий такт часов
			if (animation_needed (frame_time) || draw_pending) {
				unowned Gdk.FrameClock? frame_clock = widget.get_frame_clock ();
				frame_clock.begin_updating ();
				is_updating = true;
			}
"""), (
    """			frame_time = GLib.get_monotonic_time ();
			initialize_frame (frame_time);
			widget.queue_draw ();
			
			if (animation_needed (frame_time))
				return true;
""", """			var time = GLib.get_monotonic_time ();
			var needed = animation_needed (time);
			// ждать до 30 мс от прошлого кадра; конец анимации и отложенный кадр рисуются следующим тактом
			if ((needed || draw_pending) && time - last_draw_time < MIN_FRAME_INTERVAL)
				return true;
			
			frame_time = time;
			initialize_frame (frame_time);
			last_draw_time = frame_time;
			draw_pending = false;
			widget.queue_draw ();
			
			if (needed)
				return true;
"""))
print("dock 30 fps patched")
