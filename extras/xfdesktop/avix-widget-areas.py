# Новые значки на рабочем столе не встают под виджеты AVIX: первая свободная клетка слева сверху, которую не закрывает виджет.
# Где стоят виджеты, сообщает avix_widgets.py (desktop_place.py) свойством корневого окна _AVIX_WIDGET_AREAS:
# CARDINAL[4*n], точки экрана: x, y, ширина, высота. Свойства нет — всё как в обычном xfdesktop.
# Значок, который пользователь сам поставил на своё место, не трогается. Если под виджетами весь стол — клетка любая.
# Запускается в папке исходников xfdesktop-4.18.1.
p = "src/xfdesktop-icon-view.c"
s = open(p, encoding="utf-8").read()


def sub(old, new, n=1):
    global s
    assert s.count(old) == n, (s.count(old), old)
    s = s.replace(old, new)


head = """static gboolean
xfdesktop_grid_get_next_free_position(XfdesktopIconView *icon_view,
                                      gint16 *row,
                                      gint16 *col)
{
    gint16 i, j, c, r, idx;

    g_return_val_if_fail(row && col, FALSE);
"""
sub(head, """/* AVIX: which grid cells are covered by the desktop widgets; NULL if none */
static gboolean *
xfdesktop_grid_get_widget_cells(XfdesktopIconView *icon_view)
{
    GdkWindow *root = gdk_screen_get_root_window(gtk_widget_get_screen(GTK_WIDGET(icon_view)));
    GdkAtom type = GDK_NONE;
    gint format = 0, length = 0;
    guchar *data = NULL;
    gboolean *cells = NULL;

    gdk_x11_display_error_trap_push(gdk_window_get_display(root));
    if(gdk_property_get(root, gdk_atom_intern_static_string("_AVIX_WIDGET_AREAS"),
                        gdk_atom_intern_static_string("CARDINAL"), 0, 4096, FALSE,
                        &type, &format, &length, &data)
       && data != NULL && format == 32)
    {
        const gulong *area = (const gulong *)(gpointer)data;
        gint n = length / (gint)sizeof(gulong) / 4, k;
        gdouble scale = MAX(icon_view->priv->scale_factor, 1);
        gint16 r, c;

        cells = g_new0(gboolean, (gsize)icon_view->priv->nrows * icon_view->priv->ncols + 1);
        for(c = 0; c < icon_view->priv->ncols; ++c) {
            for(r = 0; r < icon_view->priv->nrows; ++r) {
                gdouble x = icon_view->priv->xorigin + icon_view->priv->xmargin
                            + c * (CELL_SIZE + icon_view->priv->xspacing);
                gdouble y = icon_view->priv->yorigin + icon_view->priv->ymargin
                            + r * (CELL_SIZE + icon_view->priv->yspacing);

                for(k = 0; k < n; ++k) {
                    gdouble ax = area[k * 4] / scale, ay = area[k * 4 + 1] / scale;
                    gdouble aw = area[k * 4 + 2] / scale, ah = area[k * 4 + 3] / scale;

                    if(x < ax + aw && ax < x + CELL_SIZE && y < ay + ah && ay < y + CELL_SIZE)
                        cells[c * icon_view->priv->nrows + r] = TRUE;
                }
            }
        }
    }
    gdk_x11_display_error_trap_pop_ignored(gdk_window_get_display(root));
    g_free(data);

    return cells;
}

static gboolean
xfdesktop_grid_find_free_position(XfdesktopIconView *icon_view,
                                  const gboolean *covered,
                                  gint16 *row,
                                  gint16 *col)
{
    gint16 i, j, c, r, idx;
""")
a = s.index("xfdesktop_grid_find_free_position(XfdesktopIconView")
b = s.index("static inline void\nxfdesktop_grid_set_position_free(", a)
body = s[a:b]
assert body.count("if(!icon_view->priv->grid_layout[idx]) {") == 2
body = body.replace("if(!icon_view->priv->grid_layout[idx]) {",
                    "if(!icon_view->priv->grid_layout[idx] && !(covered && covered[idx])) {")
s = s[:a] + body.rstrip("\n") + """

static gboolean
xfdesktop_grid_get_next_free_position(XfdesktopIconView *icon_view,
                                      gint16 *row,
                                      gint16 *col)
{
    gboolean *covered, found;

    g_return_val_if_fail(row && col, FALSE);

    covered = xfdesktop_grid_get_widget_cells(icon_view);
    found = xfdesktop_grid_find_free_position(icon_view, covered, row, col);
    if(!found && covered != NULL)
        found = xfdesktop_grid_find_free_position(icon_view, NULL, row, col);
    g_free(covered);

    return found;
}


""" + s[b:]
# «Упорядочить значки» — тем же порядком и тоже мимо виджетов
sub("""        /* Find the next available slot for an icon */
        do {
            xfdesktop_next_slot(icon_view, col, row, icon_view->priv->ncols, icon_view->priv->nrows);
        } while(!xfdesktop_grid_is_free_position(icon_view, *row, *col));
""", """        /* Find the next available slot for an icon */
        if(!xfdesktop_grid_get_next_free_position(icon_view, row, col)) do {
            xfdesktop_next_slot(icon_view, col, row, icon_view->priv->ncols, icon_view->priv->nrows);
        } while(!xfdesktop_grid_is_free_position(icon_view, *row, *col));
""")
open(p, "w", encoding="utf-8").write(s)

# У нового значка место не «строка 0, столбец 0», а неизвестно: иначе первый файл на пустом столе всегда вставал в самый угол
p = "src/xfdesktop-icon.c"
s = open(p, encoding="utf-8").read()
sub("""    icon->priv = xfdesktop_icon_get_instance_private(icon);
}
""", """    icon->priv = xfdesktop_icon_get_instance_private(icon);
    icon->priv->row = -1;
    icon->priv->col = -1;
}
""")
open(p, "w", encoding="utf-8").write(s)

# Вставленный файл (владелец, 21.12.2026: «при вставке файлы залазят под виджеты»). Копирование пишет скрытый временный
# файл и переименовывает его в готовый. Значка у временного нет, и xfdesktop ставил готовый в строку 0, столбец 0 — в угол,
# мимо поиска свободной клетки. Теперь место такого файла неизвестно, и его ищут как для ярлыка.
# То же с местом, запомненным по имени файла: если его уже закрывает виджет, новому файлу ищется другое.
# Только для файлов, появившихся сейчас: при входе и обновлении стола значки встают туда, где их оставил пользователь.
p = "src/xfdesktop-icon-view.c"
s = open(p, encoding="utf-8").read()
sub("""static gboolean
xfdesktop_grid_find_free_position(XfdesktopIconView *icon_view,
""", """gboolean
xfdesktop_icon_view_cell_under_widget(XfdesktopIconView *icon_view,
                                      gint16 row,
                                      gint16 col)
{
    gboolean *cells, covered;

    g_return_val_if_fail(XFDESKTOP_IS_ICON_VIEW(icon_view), FALSE);

    if(icon_view->priv->grid_layout == NULL || row < 0 || col < 0
       || row >= icon_view->priv->nrows || col >= icon_view->priv->ncols)
        return FALSE;

    cells = xfdesktop_grid_get_widget_cells(icon_view);
    covered = cells != NULL && cells[col * icon_view->priv->nrows + row];
    g_free(cells);

    return covered;
}

static gboolean
xfdesktop_grid_find_free_position(XfdesktopIconView *icon_view,
""")
open(p, "w", encoding="utf-8").write(s)

p = "src/xfdesktop-icon-view.h"
s = open(p, encoding="utf-8").read()
sub("""G_END_DECLS
""", """gboolean xfdesktop_icon_view_cell_under_widget(XfdesktopIconView *icon_view,
                                               gint16 row,
                                               gint16 col);

G_END_DECLS
""")
open(p, "w", encoding="utf-8").write(s)

p = "src/xfdesktop-file-icon-manager.c"
s = open(p, encoding="utf-8").read()
sub("    gint16 row = 0, col = 0;\n    gchar *filename;\n", "    gint16 row = -1, col = -1;\n    gchar *filename;\n")
sub("                    row = col = 0;\n", "                    row = col = -1;\n", 2)
sub("""    } else if(xfdesktop_file_icon_manager_get_cached_icon_position(fmanager,
                                                                   name, identifier,
                                                                   &row, &col))
    {
""", """    } else if(xfdesktop_file_icon_manager_get_cached_icon_position(fmanager,
                                                                   name, identifier,
                                                                   &row, &col)
              && !(avix_new_file
                   && xfdesktop_icon_view_cell_under_widget(fmanager->priv->icon_view, row, col)))
    {
""")
sub("""static void
xfdesktop_file_icon_manager_add_icon(XfdesktopFileIconManager *fmanager,
                                     XfdesktopFileIcon *icon,
                                     gint16 row, gint16 col)
{
""", """/* AVIX: TRUE while an icon is added for a file that has just appeared */
static gboolean avix_new_file = FALSE;

static void
xfdesktop_file_icon_manager_add_icon(XfdesktopFileIconManager *fmanager,
                                     XfdesktopFileIcon *icon,
                                     gint16 row, gint16 col)
{
""")
sub("""                /* Add the icon adding the row/col info */
                icon = xfdesktop_file_icon_manager_add_regular_icon(fmanager,
                                                                    other_file,
                                                                    file_info,
                                                                    row,
                                                                    col,
                                                                    FALSE);
""", """                /* Add the icon adding the row/col info */
                avix_new_file = TRUE;
                icon = xfdesktop_file_icon_manager_add_regular_icon(fmanager,
                                                                    other_file,
                                                                    file_info,
                                                                    row,
                                                                    col,
                                                                    FALSE);
                avix_new_file = FALSE;
""")
sub("""                xfdesktop_file_icon_manager_add_regular_icon(fmanager,
                                                             file, file_info,
                                                             -1, -1,
                                                             TRUE);

                g_object_unref(file_info);
""", """                avix_new_file = TRUE;
                xfdesktop_file_icon_manager_add_regular_icon(fmanager,
                                                             file, file_info,
                                                             -1, -1,
                                                             TRUE);
                avix_new_file = FALSE;

                g_object_unref(file_info);
""")
open(p, "w", encoding="utf-8").write(s)
print("widget areas patched")
