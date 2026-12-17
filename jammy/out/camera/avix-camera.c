/* avix-camera: камера компьютера, с которого подключились по RDP, как обычная веб-камера AVIX OS.
 *
 * Компьютер отдаёт камеру по [MS-RDPECAM]. xrdp-chansrv только передаёт сообщения (правка AVIX в xrdpapi),
 * а разбор и распаковка видео здесь: сбой этой программы не задевает буфер обмена и звук.
 * Кадры пишутся в /dev/video10 (модуль v4l2loopback), его видят Chrome и другие программы.
 * Камера компьютера включается, только когда /dev/video10 открыла какая-нибудь программа.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>
#include <linux/videodev2.h>
#include <libavcodec/avcodec.h>
#include <libavutil/imgutils.h>
#include <libavutil/log.h>
#include <libswscale/swscale.h>

#define DEVICE "/dev/video10"
#define USERS "/sys/module/v4l2loopback/refcnt"
#define CREDITS 4                   /* больше кадров вперёд не просим: ответ идёт через полмира */
#define FRAMED 0x100
#define SESSION_INFO (('x' << 24) | ('r' << 16) | ('d' << 8) | 'p')
#define MAX_MSG (8 << 20)

enum { OK = 1, FAIL, VERSION_ASK, VERSION, ADDED, REMOVED, ACTIVATE, DEACTIVATE, STREAMS_ASK, STREAMS,
       TYPES_ASK, TYPES, TYPE_ASK, TYPE, START, STOP, SAMPLE_ASK, SAMPLE, SAMPLE_FAIL };

static int W = 640, H = 480;
static int video = -1, display_num;
static uint8_t *frame, *black;      /* I420 */
static size_t frame_size;
static double last_write, last_users, last_free;
static uint8_t version = 2;
static char device[300];            /* канал камеры, пусто — камеры нет */
static uint8_t *msg;                /* последнее сообщение */
static int showing;                 /* с Mac уже пришёл кадр: между кадрами держать его, а не чёрный */

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec / 1e9; }

static void say(const char *f, ...)
{
    char t[32]; time_t s = time(NULL); va_list a;
    strftime(t, sizeof t, "%d.%m %H:%M:%S", localtime(&s));
    printf("%s ", t); va_start(a, f); vprintf(f, a); va_end(a); putchar('\n'); fflush(stdout);
}

static uint32_t u32(const uint8_t *p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }

/* ---------------------------------------------------------------- виртуальная камера */
static void put(const uint8_t *f)
{
    if (write(video, f, frame_size) < 0 && errno != EAGAIN) say("запись в " DEVICE ": %s", strerror(errno));
    last_write = now();
}

static int open_video(void)
{
    struct v4l2_format f = { .type = V4L2_BUF_TYPE_VIDEO_OUTPUT };
    if ((video = open(DEVICE, O_RDWR | O_NONBLOCK | O_CLOEXEC)) < 0) { say(DEVICE ": %s", strerror(errno)); return -1; }
    f.fmt.pix.width = W; f.fmt.pix.height = H; f.fmt.pix.pixelformat = V4L2_PIX_FMT_YUV420;
    f.fmt.pix.field = V4L2_FIELD_NONE; f.fmt.pix.bytesperline = W; f.fmt.pix.sizeimage = W * H * 3 / 2;
    f.fmt.pix.colorspace = V4L2_COLORSPACE_SMPTE170M;
    if (ioctl(video, VIDIOC_S_FMT, &f) < 0) { say("формат камеры: %s", strerror(errno)); return -1; }
    /* Без STREAMON модуль 0.12.7 не замечает, что писавшая программа закрылась, и следующий запуск получает EINVAL */
    int type = V4L2_BUF_TYPE_VIDEO_OUTPUT;
    if (ioctl(video, VIDIOC_STREAMON, &type) < 0) { say("включение камеры: %s", strerror(errno)); return -1; }
    frame_size = W * H * 3 / 2;
    frame = malloc(frame_size); black = malloc(frame_size);
    if (!frame || !black) return -1;
    memset(black, 16, W * H); memset(black + W * H, 128, W * H / 2);
    put(black);
    return 0;
}

/* Открыл ли камеру кто-нибудь кроме нас. Короткие проверки (Chrome составляет список камер) не считаем. */
static int wanted(void)
{
    static int on; char b[16] = ""; int fd = open(USERS, O_RDONLY | O_CLOEXEC); double t = now();
    if (fd >= 0) { if (read(fd, b, sizeof b - 1) < 0) b[0] = 0; close(fd); }
    if (atoi(b) > 1) last_users = t; else last_free = t;
    if (!on && t - last_free > 0.7) { on = 1; say("камеру открыла программа"); }
    if (on && t - last_users > 2) { on = 0; showing = 0; say("камера больше не нужна"); }
    /* программа не должна ждать впустую: пока видео нет, чёрный, а когда кадры редкие, последний кадр ещё раз */
    if (atoi(b) > 1 && t - last_write > 0.2) put(showing ? frame : black);
    return on;
}

/* ---------------------------------------------------------------- связь с xrdp-chansrv */
static int wait_in(int fd, double sec)
{
    struct pollfd p = { .fd = fd, .events = POLLIN }; double end = now() + sec;
    do {
        double left = end - now();
        int r = poll(&p, 1, left > 0.1 ? 100 : left > 0 ? (int)(left * 1000) : 0);
        if (r > 0) return 1;
        wanted();
    } while (now() < end);
    return 0;
}

static int rd(int fd, void *to, size_t n, double sec)
{
    uint8_t *p = to;
    while (n) {
        ssize_t r;
        if (!wait_in(fd, sec)) return -1;
        r = read(fd, p, n);
        if (r == 0 || (r < 0 && errno != EINTR)) return -1;
        if (r > 0) { p += r; n -= r; }
    }
    return 0;
}

static int channel(const char *name, uint32_t private_chan, uint32_t flags)
{
    struct sockaddr_un a = { .sun_family = AF_UNIX }; uint8_t c[384] = { 0 }; uint32_t v = 1, status = 1;
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) return -1;
    snprintf(a.sun_path, sizeof a.sun_path, "/run/xrdp/%d/xrdpapi_%d", getuid(), display_num);
    memcpy(c, &v, 4); memcpy(c + 4, &private_chan, 4); memcpy(c + 8, &flags, 4); snprintf((char *)c + 12, 261, "%s", name);
    if (connect(fd, (struct sockaddr *)&a, sizeof a) < 0 || send(fd, c, sizeof c, MSG_NOSIGNAL) != sizeof c ||
        rd(fd, &status, 4, 6) < 0 || status != 0) { close(fd); return -1; }
    return fd;
}

static int tell(int fd, uint8_t id, const void *body, uint32_t n)
{
    uint8_t b[256]; uint32_t l = n + 2;
    memcpy(b, &l, 4); b[4] = version; b[5] = id; if (n) memcpy(b + 6, body, n);
    return send(fd, b, n + 6, MSG_NOSIGNAL) == (ssize_t)(n + 6) ? 0 : -1;
}

/* Сообщение в msg, длина или -1 */
static int hear(int fd, double sec)
{
    uint32_t n;
    if (rd(fd, &n, 4, sec) < 0 || n < 2 || n > MAX_MSG) return -1;
    if (rd(fd, msg, n, 5) < 0) return -1;
    memset(msg + n, 0, AV_INPUT_BUFFER_PADDING_SIZE);
    return (int)n;
}

static int ask(int fd, uint8_t id, const void *body, uint32_t n, uint8_t answer)
{
    if (tell(fd, id, body, n) < 0) return -1;
    for (;;) {
        int l = hear(fd, 8);
        if (l < 0) { say("камера: нет ответа на запрос %d", id); return -1; }
        if (msg[1] == answer) return l;
        if (msg[1] == FAIL) { say("камера: отказ на запрос %d, код %u", id, l >= 6 ? u32(msg + 2) : 0); return -1; }
    }
}

/* ---------------------------------------------------------------- видео */
static AVCodecContext *dec; static AVFrame *pic; static AVPacket *pkt; static struct SwsContext *sws;
static int stream = -1, stream_index, errors, frames, fw, fh;
static double last_sample, started;

/* Видео идёт тем же соединением, что мышь и клавиатура. Если канал от компьютера забит, кадры копятся в очереди
 * и задерживают ввод. Поэтому следим, за сколько приходит кадр: стало дольше обычного, просим реже. */
static double asked[CREDITS], period, next_ask, base, slow_since, stat_time; static int flying, got; static size_t got_bytes;
static int small;                   /* канал не тянет 640x480, берём меньше */

static int ask_frame(void)
{
    uint8_t i = stream_index; double t = now();
    if (flying >= (frames < 3 ? 1 : CREDITS) || t < next_ask || (flying && t - asked[0] > base + 0.35)) return 0;
    asked[flying++] = t; next_ask = t + period;
    return tell(stream, SAMPLE_ASK, &i, 1);
}

static void pace(size_t bytes)
{
    double t = now(), d;
    if (!flying) return;
    d = t - asked[0]; memmove(asked, asked + 1, --flying * sizeof *asked);
    base = d < base ? d : base + (d - base) * 0.002;
    if (d > base + 0.2) period = period * 1.3 > 1 ? 1 : period * 1.3;
    else period = period * 0.96 < 1 / 30. ? 1 / 30. : period * 0.96;
    got++; got_bytes += bytes;
    if (period < 0.15) slow_since = t;
    if (t - stat_time > 10) {
        say("  %.0f к/с, %.0f КБ/с, кадр идёт %.2f с (лучшее %.2f)", got / (t - stat_time), got_bytes / 1024. / (t - stat_time), d, base);
        stat_time = t; got = 0; got_bytes = 0;
    }
}

/* keep: камеру Mac перезапускаем (картинка меньше, сбой), программе показывать последний кадр, а не чёрный */
static void stop_stream_keep(int keep)
{
    if (stream >= 0) {
        tell(stream, STOP, NULL, 0); tell(stream, DEACTIVATE, NULL, 0);
        while (hear(stream, 1) > 0 && msg[1] != FAIL) if (msg[1] == OK) break;
        close(stream); stream = -1;
        if (!keep) { showing = 0; for (int i = 0; i < 3; i++) put(black); }    /* не оставлять последний кадр следующей программе */
        say("камера компьютера выключена, кадров %d за %.0f с", frames, now() - started);
    }
    avcodec_free_context(&dec); sws_freeContext(sws); sws = NULL; fw = fh = 0;
}
static void stop_stream(void) { stop_stream_keep(0); }
static void restart_stream(void) { stop_stream_keep(1); }

static int start_stream(void)
{
    static const char *names[] = { "?", "H264", "MJPG", "YUY2", "NV12", "I420", "RGB24", "RGB32" };
    uint8_t idx = 0, info[27]; const uint8_t *best = NULL; double best_score = 0; int n;
    double aim = small ? 320 * 240 : W * H;
    if ((stream = channel(device, 0, FRAMED | 1)) < 0) { say("канал камеры не открылся"); return -1; }
    frames = errors = 0; started = last_sample = now();
    if (ask(stream, ACTIVATE, NULL, 0, OK) < 0) goto bad;
    if ((n = ask(stream, STREAMS_ASK, NULL, 0, STREAMS)) < 7) goto bad;
    for (int i = 0; 2 + (i + 1) * 5 <= n; i++) if (msg[2 + i * 5] & 1) { idx = i; break; }    /* обычное цветное видео */
    if ((n = ask(stream, TYPES_ASK, &idx, 1, TYPES)) < 28) goto bad;
    for (const uint8_t *t = msg + 2; t + 26 <= msg + n; t += 26) {
        double w = u32(t + 1), h = u32(t + 5), fps = u32(t + 13) ? (double)u32(t + 9) / u32(t + 13) : 0, score;
        say("  предлагает %s %.0fx%.0f %.1f к/с", names[t[0] < 8 ? t[0] : 0], w, h, fps);
        if ((t[0] != 1 && t[0] != 2) || w < 1 || h < 1 || w > 4096 || h > 4096) continue;
        score = (t[0] == 1 ? 1e9 : 0) - (w * h > aim ? w * h - aim : 2 * (aim - w * h)) - (fps > 31 ? 1e5 : 0) + fps;
        if (!best || score > best_score) { best = t; best_score = score; }
    }
    if (!best) { say("нет ни H264, ни MJPG"); goto bad; }
    info[0] = stream_index = idx; memcpy(info + 1, best, 26);
    if (!(dec = avcodec_alloc_context3(avcodec_find_decoder(best[0] == 1 ? AV_CODEC_ID_H264 : AV_CODEC_ID_MJPEG)))) goto bad;
    dec->flags |= AV_CODEC_FLAG_LOW_DELAY; dec->thread_count = 1;
    if (avcodec_open2(dec, NULL, NULL) < 0) goto bad;
    say("беру %s %ux%u", names[best[0]], u32(best + 1), u32(best + 5));
    if (ask(stream, START, info, 27, OK) < 0) goto bad;
    flying = got = 0; got_bytes = 0; period = 0.1; next_ask = 0; base = 1; last_sample = slow_since = stat_time = now();
    if (ask_frame() < 0) goto bad;
    return 0;
bad:
    restart_stream();
    return -1;
}

static void show(void)
{
    /* вписать с полями, не искажая */
    int w = W, h = (int)((int64_t)W * pic->height / pic->width) & ~1, x, y;
    if (h > H) { h = H; w = (int)((int64_t)H * pic->width / pic->height) & ~1; }
    x = ((W - w) / 2) & ~1; y = ((H - h) / 2) & ~1;
    if (fw != pic->width || fh != pic->height) {
        memcpy(frame, black, frame_size); fw = pic->width; fh = pic->height; say("кадр %dx%d -> %dx%d", fw, fh, w, h);
    }
    sws = sws_getCachedContext(sws, pic->width, pic->height, pic->format, w, h, AV_PIX_FMT_YUV420P, SWS_FAST_BILINEAR, NULL, NULL, NULL);
    if (!sws) return;
    uint8_t *to[3] = { frame + y * W + x, frame + W * H + y / 2 * (W / 2) + x / 2, frame + W * H * 5 / 4 + y / 2 * (W / 2) + x / 2 };
    int step[3] = { W, W / 2, W / 2 };
    sws_scale(sws, (const uint8_t *const *)pic->data, pic->linesize, 0, pic->height, to, step);
    put(frame); showing = 1;
    if (!frames++) say("первый кадр через %.1f с", now() - started);
}

static int on_stream(void)
{
    int n = hear(stream, 5);
    if (n < 0) { say("канал камеры закрылся"); return -1; }
    if (msg[1] == SAMPLE && n > 3) {
        last_sample = now(); errors = 0;
        pace(n);
        pkt->data = msg + 3; pkt->size = n - 3;
        if (avcodec_send_packet(dec, pkt) >= 0) while (avcodec_receive_frame(dec, pic) >= 0) show();
    } else if (msg[1] == SAMPLE_FAIL || msg[1] == FAIL) {
        if (++errors > 10) { say("камера отказывает"); return -1; }
        if (flying) memmove(asked, asked + 1, --flying * sizeof *asked);
        next_ask = now() + 0.1;
    }
    return 0;
}

/* ---------------------------------------------------------------- список камер */
static int on_list(int fd)
{
    int n = hear(fd, 5);
    if (n < 0) return -1;
    if (msg[1] == VERSION_ASK) { version = msg[0] < 2 ? msg[0] : 2; return tell(fd, VERSION, NULL, 0); }
    if (msg[1] == ADDED) {
        int i = 2; char name[200]; size_t k = 0;
        for (; i + 1 < n && (msg[i] || msg[i + 1]); i += 2) if (k < sizeof name - 1) name[k++] = msg[i + 1] || msg[i] > 126 || msg[i] < 32 ? '?' : msg[i];
        name[k] = 0; i += 2;
        if (!device[0] && i < n) { snprintf(device, sizeof device, "%s", (char *)msg + i); say("камера компьютера: %s", name); }
    }
    if (msg[1] == REMOVED && n > 2 && !strcmp(device, (char *)msg + 2)) { device[0] = 0; say("камеру отключили"); return 1; }
    return 0;
}

/* Одно подключение по RDP, пока оно не закончится */
static void serve(int session)
{
    double retry = 0, ask_list = 0; int list = -1, tries = 0; uint32_t state;
    device[0] = 0; small = 0;
    for (;;) {
        struct pollfd p[3] = { { session, POLLIN, 0 }, { list, POLLIN, 0 }, { stream, POLLIN, 0 } };
        if (list < 0 && tries < 4 && now() > ask_list) {
            list = channel("RDCamera_Device_Enumerator", 0, FRAMED | 1); ask_list = now() + 10;
            if (list < 0 && ++tries == 4) say("компьютер не отдаёт камеру (выключена в настройках подключения?)");
            continue;
        }
        if (poll(p, 3, stream >= 0 ? 15 : 200) < 0 && errno != EINTR) break;
        if (p[0].revents) { if (rd(session, &state, 4, 1) < 0 || !state) break; }
        if (p[1].revents) {
            int r = on_list(list);
            if (r < 0) { close(list); list = -1; device[0] = 0; tries++; ask_list = now() + 5; }
            if (r) stop_stream();
        } else if (p[2].revents && on_stream() < 0) { restart_stream(); retry = now() + 3; }
        if (stream >= 0 && ask_frame() < 0) { restart_stream(); retry = now() + 3; }
        if (stream >= 0 && !small && now() - slow_since > 5) { say("канал слабый, беру картинку меньше"); small = 1; restart_stream(); }
        int on = wanted();
        if (stream >= 0 && now() - last_sample > 6) { say("кадров нет 6 с"); restart_stream(); retry = now() + 3; }
        if (stream >= 0 && !on) stop_stream();
        if (stream < 0 && on && device[0] && now() > retry && start_stream() < 0) retry = now() + 5;
    }
    say("отключение");
    stop_stream();
    if (list >= 0) close(list);
}

int main(void)
{
    const char *d = getenv("DISPLAY"), *run = getenv("XDG_RUNTIME_DIR"); char path[300]; int lock, session, missing = 0;
    if (!d || !(d = strchr(d, ':'))) { say("нет DISPLAY"); return 1; }
    display_num = atoi(d + 1);
    if (getenv("AVIX_CAMERA_SIZE")) sscanf(getenv("AVIX_CAMERA_SIZE"), "%dx%d", &W, &H);
    snprintf(path, sizeof path, "%s/avix-camera.lock", run ? run : "/tmp");
    if ((lock = open(path, O_RDWR | O_CREAT | O_CLOEXEC, 0600)) < 0 || flock(lock, LOCK_EX | LOCK_NB) < 0) { say("уже работает"); return 0; }
    av_log_set_level(AV_LOG_FATAL);
    msg = malloc(MAX_MSG + AV_INPUT_BUFFER_PADDING_SIZE); pic = av_frame_alloc(); pkt = av_packet_alloc();
    if (!msg || !pic || !pkt || open_video() < 0) return 1;
    last_free = last_users = now(); say("готова, %dx%d", W, H);
    snprintf(path, sizeof path, "/tmp/.X11-unix/X%d", display_num);
    for (;;) {
        uint32_t state = 0;
        if ((session = channel("", SESSION_INFO, 0)) >= 0) {
            missing = 0;
            if (rd(session, &state, 4, 2) == 0)
                for (;;) {
                    if (state) { wait_in(session, 3); serve(session); break; }
                    if (!wait_in(session, 1)) continue;
                    if (rd(session, &state, 4, 1) < 0) break;
                }
            close(session);
        } else if (access(path, F_OK) < 0 && ++missing > 3) { say("сеанс закончился"); return 0; }
        for (double t = now() + 2; now() < t; usleep(100000)) wanted();
    }
}