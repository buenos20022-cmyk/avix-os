/* Компактное окно «Подтвердите замену файлов» в Thunar 4.18.
 *
 * Сам Thunar ставит в один ряд семь кнопок шириной с самую длинную, окно выходит шире 900 точек.
 * Этот модуль GTK (во всех программах, кроме Thunar, сразу завершается) перестраивает готовое окно до показа:
 * оба файла рядом, четыре кнопки и галочка «Применить ко всем». Галочка подставляет обычным
 * кнопкам ответы спрятанных «… все», поэтому само копирование остаётся кодом Thunar.
 * Если окно устроено не так, как ожидается (другая версия), оно не меняется.
 *
 * Заголовки GTK для сборки не нужны: нужные функции объявлены ниже и берутся из самого Thunar.
 */
#include <locale.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>

typedef void *P;
typedef unsigned long GType;
typedef struct { void *data; P next, prev; } GList;

extern GType gtk_widget_get_type(void), gtk_label_get_type(void), gtk_grid_get_type(void),
    gtk_dialog_get_type(void), gtk_button_box_get_type(void), gtk_image_get_type(void);
extern int g_type_check_instance_is_a(P, GType);
extern P g_type_class_ref(GType), g_value_get_object(P), g_object_get_data(P, const char *);
extern void g_object_set_data(P, const char *, P), g_list_free(GList *), g_free(P);
extern unsigned g_signal_lookup(const char *, GType);
extern unsigned long g_signal_add_emission_hook(unsigned, unsigned, int (*)(P, unsigned, P, P), P, P);
extern unsigned long g_signal_connect_data(P, const char *, P, P, P, int);
extern char *g_markup_printf_escaped(const char *, ...), *g_strndup(const char *, size_t);

extern P gtk_widget_get_parent(P), gtk_widget_get_toplevel(P), gtk_dialog_get_content_area(P),
    gtk_grid_get_child_at(P, int, int), gtk_check_button_new_with_mnemonic(const char *);
extern GList *gtk_container_get_children(P);
extern void gtk_container_child_set(P, P, const char *, ...), gtk_container_add(P, P),
    gtk_container_set_border_width(P, unsigned);
extern void gtk_widget_hide(P), gtk_widget_show(P), gtk_widget_set_halign(P, int), gtk_widget_set_valign(P, int),
    gtk_widget_set_vexpand(P, int), gtk_widget_set_can_focus(P, int), gtk_widget_grab_focus(P),
    gtk_widget_set_tooltip_text(P, const char *), gtk_widget_set_margin_start(P, int), gtk_widget_set_margin_end(P, int),
    gtk_widget_set_margin_bottom(P, int), gtk_widget_set_margin_top(P, int);
extern void gtk_grid_set_column_spacing(P, unsigned), gtk_grid_set_row_spacing(P, unsigned);
extern void gtk_label_set_line_wrap(P, int), gtk_label_set_line_wrap_mode(P, int), gtk_label_set_markup(P, const char *),
    gtk_label_set_max_width_chars(P, int), gtk_label_set_lines(P, int), gtk_label_set_ellipsize(P, int);
extern const char *gtk_label_get_text(P);
extern void gtk_button_box_set_layout(P, int), gtk_button_box_set_child_non_homogeneous(P, P, int),
    gtk_button_box_set_child_secondary(P, P, int), gtk_box_reorder_child(P, P, int);
extern void gtk_window_set_resizable(P, int);
extern int gtk_toggle_button_get_active(P);

enum { CANCEL, SKIP_ALL, SKIP, REPLACE_ALL, REPLACE, RENAME_ALL, RENAME, COUNT };
static const int pairs[3][2] = { { SKIP, SKIP_ALL }, { REPLACE, REPLACE_ALL }, { RENAME, RENAME_ALL } };

static int is(P o, GType t) { return o && g_type_check_instance_is_a(o, t); }

/* Галочка: обычная кнопка и её пара «… все» обмениваются ответами. */
static void on_all(P check, P box)
{
    (void) check;
    for (int i = 0; i < 3; i++) {
        char a[24], b[24];
        snprintf(a, sizeof a, "avix-one-%d", i);
        snprintf(b, sizeof b, "avix-all-%d", i);
        P one = g_object_get_data(box, a), all = g_object_get_data(box, b);
        P was = g_object_get_data(one, "response-id");
        g_object_set_data(one, "response-id", g_object_get_data(all, "response-id"));
        g_object_set_data(all, "response-id", was);
    }
}

/* «Размер: 300 МБ (314572800 байт)\nИзменён: …» → заголовок и то же без скобок; полностью — в подсказке. */
static void info(P label, const char *title)
{
    const char *t = gtk_label_get_text(label), *end = strchr(t, '\n'), *cut = strstr(t, " (");
    char *m;
    if (end && cut && cut < end) {
        gtk_widget_set_tooltip_text(label, t);
        char *size = g_strndup(t, cut - t);
        m = g_markup_printf_escaped("<b>%s</b>\n%s%s", title, size, end);
        g_free(size);
    } else
        m = g_markup_printf_escaped("<b>%s</b>\n%s", title, t);
    gtk_label_set_markup(label, m);
    g_free(m);
}

static void at(P grid, P child, int left, int top, int width)
{
    gtk_container_child_set(grid, child, "left-attach", left, "top-attach", top, "width", width, (char *) NULL);
}

static void rebuild(P dialog, P grid)
{
    P title = gtk_grid_get_child_at(grid, 1, 0), logo = gtk_grid_get_child_at(grid, 0, 0),
      ask1 = gtk_grid_get_child_at(grid, 1, 1), pic1 = gtk_grid_get_child_at(grid, 1, 2),
      old = gtk_grid_get_child_at(grid, 2, 2), ask2 = gtk_grid_get_child_at(grid, 1, 3),
      pic2 = gtk_grid_get_child_at(grid, 1, 4), new = gtk_grid_get_child_at(grid, 2, 4);
    GType label = gtk_label_get_type(), image = gtk_image_get_type();
    if (!is(title, label) || !is(logo, image) || !is(ask1, label) || !is(pic1, image) || !is(old, label) ||
        !is(ask2, label) || !is(pic2, image) || !is(new, label))
        return;

    P content = gtk_dialog_get_content_area(dialog), box = NULL, b[COUNT];
    GList *kids = gtk_container_get_children(content);
    for (GList *k = kids; k; k = k->next)
        if (k->data != grid && is(k->data, gtk_button_box_get_type()) && gtk_widget_get_parent(k->data) == content) {
            GList *buttons = gtk_container_get_children(k->data);
            int n = 0;
            for (GList *x = buttons; x; x = x->next, n++)
                if (n < COUNT)
                    b[n] = g_object_get_data(x->data, "response-id") ? x->data : NULL;
            g_list_free(buttons);
            if (n == COUNT)
                box = k->data;
        }
    g_list_free(kids);
    if (!box)
        return;
    for (int i = 0; i < COUNT; i++)
        if (!b[i])
            return;

    const char *lang = setlocale(LC_MESSAGES, NULL);
    int ru = lang && !strncmp(lang, "ru", 2);

    gtk_widget_hide(logo);
    gtk_widget_hide(ask1);
    gtk_widget_hide(ask2);
    at(grid, title, 0, 0, 4);
    at(grid, pic1, 0, 1, 1);
    at(grid, old, 1, 1, 1);
    at(grid, pic2, 2, 1, 1);
    at(grid, new, 3, 1, 1);
    gtk_label_set_line_wrap(title, 1);
    gtk_label_set_line_wrap_mode(title, 2);     /* длинное имя без пробелов тоже переносится */
    gtk_label_set_max_width_chars(title, 40);
    gtk_label_set_lines(title, 3);
    gtk_label_set_ellipsize(title, 3);
    gtk_widget_set_tooltip_text(title, gtk_label_get_text(title));
    gtk_widget_set_can_focus(title, 0);
    info(old, ru ? "Уже есть" : "Existing");
    info(new, ru ? "Новый" : "New");
    gtk_grid_set_column_spacing(grid, 4);
    gtk_grid_set_row_spacing(grid, 4);
    gtk_container_set_border_width(grid, 12);

    P check = gtk_check_button_new_with_mnemonic(ru ? "Применить ко _всем" : "_Apply to all");
    gtk_widget_set_margin_start(check, 12);
    gtk_widget_set_halign(check, 1);
    gtk_container_add(content, check);
    gtk_box_reorder_child(content, check, -1);
    gtk_box_reorder_child(content, box, -1);
    gtk_widget_show(check);
    for (int i = 0; i < 3; i++) {
        char a[24], c[24];
        snprintf(a, sizeof a, "avix-one-%d", i);
        snprintf(c, sizeof c, "avix-all-%d", i);
        g_object_set_data(box, a, b[pairs[i][0]]);
        g_object_set_data(box, c, b[pairs[i][1]]);
        gtk_widget_hide(b[pairs[i][1]]);
    }
    g_signal_connect_data(check, "toggled", (P) on_all, box, NULL, 0);

    gtk_button_box_set_layout(box, 4);          /* GTK_BUTTONBOX_END: «Отменить» слева, остальные справа */
    gtk_button_box_set_child_secondary(box, b[CANCEL], 1);
    for (int i = 0; i < COUNT; i++)
        gtk_button_box_set_child_non_homogeneous(box, b[i], 1);
    gtk_box_reorder_child(box, b[REPLACE], -1);
    gtk_widget_set_halign(box, 0);
    gtk_widget_set_margin_start(box, 12);
    gtk_widget_set_margin_end(box, 12);
    gtk_widget_set_margin_top(box, 8);
    gtk_widget_set_margin_bottom(box, 10);
    gtk_window_set_resizable(dialog, 0);
    gtk_widget_grab_focus(b[RENAME]);           /* случайный Enter ничего не затрёт */
}

/* Последняя надпись окна (столбец 2, строка 4) показывается перед самым запуском окна. */
static int on_show(P hint, unsigned n, P values, P data)
{
    (void) hint; (void) data;
    P label = n ? g_value_get_object(values) : NULL;
    if (is(label, gtk_label_get_type())) {
        P grid = gtk_widget_get_parent(label);
        if (is(grid, gtk_grid_get_type()) && gtk_grid_get_child_at(grid, 2, 4) == label) {
            P dialog = gtk_widget_get_toplevel(grid);
            if (is(dialog, gtk_dialog_get_type()) && gtk_widget_get_parent(grid) == gtk_dialog_get_content_area(dialog))
                rebuild(dialog, grid);
        }
    }
    return 1;
}

/* GTK вызывает это при запуске каждой программы GTK 3 (gtk-modules в /etc/gtk-3.0/settings.ini).
   Расширением Thunar это сделать нельзя: служба Thunar загружает их только вместе с первым окном,
   а при вставке на рабочий стол окна ещё нет. */
void gtk_module_init(int *argc, char ***argv)
{
    (void) argc; (void) argv;
    char name[32] = "";
    FILE *f = fopen("/proc/self/comm", "r");
    if (f) {
        if (!fgets(name, sizeof name, f))
            name[0] = 0;
        fclose(f);
    }
    if (strcmp(name, "Thunar\n") && strcmp(name, "thunar\n"))
        return;
    g_type_class_ref(gtk_widget_get_type());
    unsigned show = g_signal_lookup("show", gtk_widget_get_type());
    if (show)
        g_signal_add_emission_hook(show, 0, on_show, NULL, NULL);
}
