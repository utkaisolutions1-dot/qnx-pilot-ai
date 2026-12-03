/*
 * 01_hello_qnx.c
 * QNX Neutrino 8.0 System Info & Monotonic Clock Latency Benchmark
 *
 * Demonstrates:
 *  - Querying QNX 8.0 kernel metadata via uname()
 *  - Checking CLOCK_MONOTONIC timer resolution
 *  - Measuring real-time sleep wake-up jitter across 5 iterations
 */

#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <unistd.h>
#include <time.h>
#include <sys/utsname.h>

static int64_t diff_ns(struct timespec start, struct timespec end) {
    return (int64_t)(end.tv_sec - start.tv_sec) * 1000000000LL +
           (int64_t)(end.tv_nsec - start.tv_nsec);
}

int main(void) {
    struct utsname uts;
    if (uname(&uts) != 0) {
        perror("uname");
        return EXIT_FAILURE;
    }

    printf("==================================================\n");
    printf("  QNX-Pilot AI | QNX Neutrino 8.0 System Probe\n");
    printf("==================================================\n");
    printf("OS Name      : %s\n", uts.sysname);
    printf("Release      : %s\n", uts.release);
    printf("Version      : %s\n", uts.version);
    printf("Architecture : %s\n", uts.machine);
    printf("Node Name    : %s\n", uts.nodename);
    printf("Process PID  : %d (Parent PID: %d)\n", getpid(), getppid());

    struct timespec res;
    if (clock_getres(CLOCK_MONOTONIC, &res) == 0) {
        printf("Clock Res    : %ld ns\n", (long)res.tv_nsec);
    }

    printf("\nRunning 5x 10ms CLOCK_MONOTONIC latency test...\n");
    const int iterations = 5;
    const int64_t target_ns = 10000000LL; /* 10 ms */
    struct timespec req = { .tv_sec = 0, .tv_nsec = 10000000L };

    int64_t total_jitter_ns = 0;
    int64_t max_jitter_ns = 0;

    for (int i = 1; i <= iterations; i++) {
        struct timespec t0, t1;
        clock_gettime(CLOCK_MONOTONIC, &t0);
        nanosleep(&req, NULL);
        clock_gettime(CLOCK_MONOTONIC, &t1);

        int64_t elapsed_ns = diff_ns(t0, t1);
        int64_t jitter_ns = elapsed_ns - target_ns;
        total_jitter_ns += jitter_ns;
        if (jitter_ns > max_jitter_ns) {
            max_jitter_ns = jitter_ns;
        }

        printf("  [Sample %d] Actual: %7.3f ms | Jitter: %+7.3f ms\n",
               i,
               (double)elapsed_ns / 1e6,
               (double)jitter_ns / 1e6);
    }

    printf("\nSummary: Avg Jitter = %+.3f ms | Max Jitter = %+.3f ms\n",
           ((double)total_jitter_ns / iterations) / 1e6,
           (double)max_jitter_ns / 1e6);
    printf("Done.\n");
    return EXIT_SUCCESS;
}
