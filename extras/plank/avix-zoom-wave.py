# Увеличение значков волной, как в macOS. Запускается в папке исходников plank-0.11.89.
#
# У Plank увеличение действует на ширину одного увеличенного значка: растёт один значок, соседи почти
# не меняются, и увеличение перескакивает с одного на другой. Здесь волна доходит до трёх значков
# в каждую сторону, а сдвиг соседей — точный интеграл той же кривой, поэтому промежутки ровные,
# а точка дока под курсором не уезжает. Значки рисуются по долям пикселя, а не по целым.


def edit(path, *pairs):
    text = open(path, encoding="utf-8").read()
    for old, new in pairs:
        assert text.count(old) == 1, (path, text.count(old), old[:80])
        text = text.replace(old, new)
    open(path, "w", encoding="utf-8").write(text)


edit("lib/PositionManager.vala", (
    """				if (zoom == 1.0)
					center_position = Math.round (center_position);
""", """				if (!expand_for_drop && zoom_enabled) {
					// AVIX: волна на три значка в каждую сторону
					double reach = 3.0 * (icon_size + ItemPadding);
					double side = (center.x < cursor_position ? -1.0 : 1.0);
					double far = Math.fabs (cursor_position - center.x) / reach;
					double near = double.min (1.0, far);
					zoom = 1.0 + (far < 1.0 ? Math.cos (Math.PI_2 * near) : 0.0) * (zoom_in_percent - 1.0);
					center_position = center.x + side * (zoom_in_percent - 1.0) * reach * Math.sin (Math.PI_2 * near) / Math.PI_2;
					zoomed_center_height = icon_size * zoom / 2.0;
				}

				// на целый пиксель — только когда док не движется, иначе крайние значки дрожат
				if (zoom == 1.0 && (zoom_in_progress <= 0.0 || zoom_in_progress >= 1.0))
					center_position = Math.round (center_position);
"""), (
    """			var item_padding = ItemPadding;
			var top_padding = (top_offset < 0 ? 0 : top_offset);
			var bottom_padding = bottom_offset;
			var width = val.icon_size, height = val.icon_size;
""", """			// AVIX: промежуток растёт вместе со значком, щелчок между значками не теряется
			var item_padding = Math.ceil (ItemPadding * val.zoom);
			var top_padding = (top_offset < 0 ? 0 : top_offset);
			var bottom_padding = bottom_offset;
			var width = val.icon_size, height = val.icon_size;
"""))

edit("lib/DockRenderer.vala", (
    """			var draw_region = draw_value.draw_region;
			cr.set_source_surface (icon_surface.Internal, draw_region.x * window_scale_factor, draw_region.y * window_scale_factor);
			if (draw_value.opacity < 1.0)
				cr.paint_with_alpha (draw_value.opacity);
			else
				cr.paint ();
""", """			cr.save ();
			place_icon (cr, draw_value, 0);
			cr.set_source_surface (icon_surface.Internal, 0, 0);
			if (draw_value.opacity < 1.0)
				cr.paint_with_alpha (draw_value.opacity);
			else
				cr.paint ();
			cr.restore ();
"""), (
    """				var draw_region = draw_value.draw_region;
				cr.set_operator (Cairo.Operator.OVER);
				cr.set_source_surface (icon_shadow_surface.Internal, (draw_region.x - shadow_size) * window_scale_factor, (draw_region.y - shadow_size) * window_scale_factor);
				if (draw_value.opacity < 1.0)
					cr.paint_with_alpha (draw_value.opacity);
				else
					cr.paint ();
""", """				cr.save ();
				place_icon (cr, draw_value, shadow_size);
				cr.set_operator (Cairo.Operator.OVER);
				cr.set_source_surface (icon_shadow_surface.Internal, 0, 0);
				if (draw_value.opacity < 1.0)
					cr.paint_with_alpha (draw_value.opacity);
				else
					cr.paint ();
				cr.restore ();
"""), (
    """		void draw_item (Cairo.Context cr, DockItem item, DockItemDrawValue draw_value, int64 frame_time)
""", """		// AVIX: место и размер значка по долям пикселя. Картинка готовится целого размера, остаток — масштабом.
		// Неувеличенный значок стоит на целом пикселе и остаётся чётким.
		void place_icon (Cairo.Context cr, DockItemDrawValue draw_value, int margin)
		{
			if (draw_value.zoom == 1.0) {
				var region = draw_value.draw_region;
				cr.translate ((region.x - margin) * window_scale_factor, (region.y - margin) * window_scale_factor);
				return;
			}

			var exact = controller.position_manager.IconSize * draw_value.zoom;
			var scale = exact / draw_value.icon_size;
			cr.translate ((draw_value.center.x - exact / 2.0 - margin * scale) * window_scale_factor,
				(draw_value.center.y - exact / 2.0 - margin * scale) * window_scale_factor);
			cr.scale (scale, scale);
		}

		void draw_item (Cairo.Context cr, DockItem item, DockItemDrawValue draw_value, int64 frame_time)
"""))
print("zoom wave patched")
