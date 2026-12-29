/* Samples of the dongle (cu8, standard input) for the receiver of weather balloons, tools/sonde.py.
   sonde_rx -s -r RATE               looks at all of it, then says which signals are there: "peak HZ DB" each, HZ beside the middle, the strongest first
   sonde_rx -r RATE -f HZ -d N       that frequency to the middle, 1/N of the rate, as pairs of int16 on standard output; every second "level DB" (of full scale) on standard error
   C99. Copyright (C) 2026 the authors of this repository, GPL v3 or later. */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif
#define PI 3.14159265358979323846
#define SIZE 4096
#define MOST 16                 /* signals that are told */

static void fft(float *re, float *im, int n)
{
    static float c[SIZE / 2], s[SIZE / 2];
    int i, j, k, m;
    if (c[0] == 0)
        for (i = 0; i < n / 2; i++) { c[i] = (float)cos(2 * PI * i / n); s[i] = (float)-sin(2 * PI * i / n); }
    for (i = 1, j = 0; i < n; i++) {
        for (k = n >> 1; j & k; k >>= 1) j ^= k;
        j ^= k;
        if (i < j) { float t = re[i]; re[i] = re[j]; re[j] = t; t = im[i]; im[i] = im[j]; im[j] = t; }
    }
    for (m = 1; m < n; m *= 2)
        for (k = 0; k < m; k++) {
            float wr = c[k * (n / 2 / m)], wi = s[k * (n / 2 / m)];
            for (i = k; i < n; i += 2 * m) {
                float a = re[i + m] * wr - im[i + m] * wi, b = re[i + m] * wi + im[i + m] * wr;
                re[i + m] = re[i] - a; im[i + m] = im[i] - b; re[i] += a; im[i] += b;
            }
        }
}

static int rising(const void *a, const void *b)
{
    float x = *(const float *)a, y = *(const float *)b;
    return (x > y) - (x < y);
}

/* The power in 6 kHz around each step, against the median within 150 kHz: the tuner's response is not flat. */
static int scan(double rate)
{
    static uint8_t x[2 * SIZE];
    static float re[SIZE], im[SIZE], w[SIZE], near[SIZE], db[SIZE];
    static double p[SIZE], q[SIZE];
    int i, j, k, n = 0, half = (int)(3000 / (rate / SIZE) + 0.5), wide = (int)(150000 / (rate / SIZE)), edge = SIZE / 20, told = 0;
    for (i = 0; i < SIZE; i++) w[i] = (float)(0.5 - 0.5 * cos(2 * PI * i / SIZE));
    while (fread(x, 1, sizeof x, stdin) == sizeof x) {
        for (i = 0; i < SIZE; i++) { re[i] = (x[2 * i] - 127.4f) * w[i]; im[i] = (x[2 * i + 1] - 127.4f) * w[i]; }
        fft(re, im, SIZE);
        for (i = 0; i < SIZE; i++) { j = (i + SIZE / 2) % SIZE; p[j] += (double)re[i] * re[i] + (double)im[i] * im[i]; }
        n++;
    }
    if (n < 100) { fprintf(stderr, "too few samples\n"); return 1; }
    for (i = -2; i <= 2; i++) p[SIZE / 2 + i] = (p[SIZE / 2 - 4] + p[SIZE / 2 + 4]) / 2;       /* the dongle's own direct current */
    for (i = half; i < SIZE - half; i++) { q[i] = 0; for (k = -half; k <= half; k++) q[i] += p[i + k]; }
    for (i = edge; i < SIZE - edge; i += 8) {
        int from = i - wide < half ? half : i - wide, to = i + wide > SIZE - half ? SIZE - half : i + wide, m = 0;
        for (k = from; k < to; k += 3) near[m++] = (float)q[k];
        qsort(near, m, sizeof *near, rising);
        for (k = i; k < i + 8 && k < SIZE - edge; k++) db[k] = (float)(10 * log10(q[k] / (near[m * 2 / 5] + 1e-9)));
    }
    while (told < MOST) {
        double sum = 0, at = 0;
        for (i = edge, j = -1; i < SIZE - edge; i++) if (j < 0 || db[i] > db[j]) j = i;
        if (db[j] < 1.2f) break;
        for (k = -2 * half; k <= 2 * half; k++)                      /* its middle, not its strongest line */
            if (j + k >= 0 && j + k < SIZE) { double v = p[j + k]; sum += v; at += v * k; }
        printf("peak %.0f %.1f\n", (j + (db[j] > 6 ? at / sum : 0) - SIZE / 2) * rate / SIZE, db[j]);
        told++;
        for (k = -4 * half; k <= 4 * half; k++) if (j + k >= 0 && j + k < SIZE) db[j + k] = -99;
    }
    return 0;
}

static int take(double rate, double hz, int d)
{
    enum { TAPS = 24 };                                 /* for each step of the decimation */
    static float hr[4096 * 2], hi[4096 * 2];
    int n = TAPS * d + 1, i, at = 0, left = d;
    float *h = malloc(n * sizeof *h);
    double sum = 0, c = 1, s = 0, dc = cos(-2 * PI * hz / rate), ds = sin(-2 * PI * hz / rate), power = 0;
    long count = 0;
    uint8_t x[4096];
    size_t got;
    if (!h || n > 4096) return 2;
    for (i = 0; i < n; i++) {                           /* Blackman, to 0.42 of the new rate */
        double t = i - (n - 1) / 2.0, f = 0.42 / d;
        h[i] = (float)((t == 0 ? 2 * f : sin(2 * PI * f * t) / (PI * t)) * (0.42 - 0.5 * cos(2 * PI * i / (n - 1)) + 0.08 * cos(4 * PI * i / (n - 1))));
        sum += h[i];
    }
    for (i = 0; i < n; i++) h[i] = (float)(h[i] / sum);
    while ((got = fread(x, 1, sizeof x, stdin)) > 1) {
        int16_t out[4096];
        int m = 0;
        size_t j;
        for (j = 0; j + 1 < got; j += 2) {
            double a = x[j] - 127.4, b = x[j + 1] - 127.4, t = c * dc - s * ds;
            hr[at] = hr[at + n] = (float)(a * c - b * s);
            hi[at] = hi[at + n] = (float)(a * s + b * c);
            s = c * ds + s * dc; c = t;
            at = (at + 1) % n;
            if (--left == 0) {
                float re = 0, im = 0;
                left = d;
                for (i = 0; i < n; i++) { re += h[i] * hr[at + i]; im += h[i] * hi[at + i]; }
                power += (double)re * re + (double)im * im;
                re *= 240; im *= 240;
                out[m++] = (int16_t)(re > 32767 ? 32767 : re < -32768 ? -32768 : re);
                out[m++] = (int16_t)(im > 32767 ? 32767 : im < -32768 ? -32768 : im);
                if (++count >= (long)(rate / d)) { fprintf(stderr, "level %.1f\n", 10 * log10(power / count / 16384 + 1e-12)); fflush(stderr); power = 0; count = 0; }
            }
        }
        { double r = sqrt(c * c + s * s); c /= r; s /= r; }
        if (fwrite(out, 2, m, stdout) != (size_t)m) return 0;
        fflush(stdout);
    }
    return 0;
}

int main(int argc, char **argv)
{
    double rate = 240000, hz = 0;
    int i, d = 5, all = 0;
    for (i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "-s")) all = 1;
        else if (!strcmp(argv[i], "-r") && i + 1 < argc) rate = atof(argv[++i]);
        else if (!strcmp(argv[i], "-f") && i + 1 < argc) hz = atof(argv[++i]);
        else if (!strcmp(argv[i], "-d") && i + 1 < argc) d = atoi(argv[++i]);
        else { fprintf(stderr, "sonde_rx [-s] [-r rate] [-f Hz] [-d n]\n"); return 2; }
    }
    if (rate < 10000 || d < 1 || d > 100) return 2;
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    return all ? scan(rate) : take(rate, hz, d);
}
