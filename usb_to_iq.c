#include <math.h>
#include <stdint.h>
#include <stdio.h>

/* Generate the positive-frequency analytic signal from 12 ksps USB audio.
 * Delay I by the same amount as the windowed Hilbert transform used for Q. */
enum { DELAY = 31, TAPS = 2 * DELAY + 1, BLOCK = 480 };

static int16_t pcm16(double sample)
{
    if (sample > INT16_MAX)
        return INT16_MAX;
    if (sample < INT16_MIN)
        return INT16_MIN;
    return (int16_t)lround(sample);
}

int main(void)
{
    const double pi = acos(-1.0);
    double filter[TAPS] = {0};
    double history[TAPS * 2] = {0};
    int16_t mono[BLOCK];
    int16_t iq[BLOCK * 2];
    unsigned newest = 0;

    for (int tap = 0; tap < TAPS; tap += 2) {
        const int n = tap - DELAY;
        const double window = 0.54 + 0.46 * cos(pi * n / DELAY);
        filter[tap] = window * 2.0 / (pi * n);
    }

    size_t count;
    while ((count = fread(mono, sizeof(*mono), BLOCK, stdin)) != 0) {
        for (size_t i = 0; i < count; ++i) {
            newest = (newest == 0) ? TAPS - 1 : newest - 1;
            history[newest] = history[newest + TAPS] = 0.5 * mono[i];
            const double *delay_line = &history[newest];
            double quadrature = 0.0;
            for (int tap = 0; tap < TAPS; tap += 2)
                quadrature += filter[tap] * delay_line[tap];
            iq[2 * i] = pcm16(delay_line[DELAY]);
            iq[2 * i + 1] = pcm16(quadrature);
        }
        if (fwrite(iq, sizeof(*iq) * 2, count, stdout) != count || fflush(stdout) != 0)
            return 1;
    }
    return ferror(stdin) ? 1 : 0;
}
