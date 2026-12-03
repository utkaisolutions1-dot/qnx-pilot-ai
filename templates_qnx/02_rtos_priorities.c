/*
 * 02_rtos_priorities.c
 * Deterministic QNX 8.0 Thread Priorities (SCHED_FIFO)
 *
 * Demonstrates:
 *  - Creating POSIX/QNX real-time threads with PTHREAD_EXPLICIT_SCHED
 *  - Priority-driven preemptive execution (Low=12, Medium=16, High=22)
 *  - Note: On QNX 8.0, pthread APIs are built into libc (no -lpthread needed)
 */

#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <time.h>

typedef struct {
    const char *label;
    int target_priority;
    int work_units;
} worker_cfg_t;

static pthread_mutex_t g_gate_mtx = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t  g_gate_cv  = PTHREAD_COND_INITIALIZER;
static int g_ready_count = 0;
static int g_go = 0;

static void busy_work(int units) {
    volatile uint64_t acc = 0;
    for (int u = 0; u < units; u++) {
        for (int i = 0; i < 400000; i++) {
            acc += (uint64_t)(i ^ u);
        }
    }
    (void)acc;
}

static void *rtos_worker(void *arg) {
    worker_cfg_t *cfg = (worker_cfg_t *)arg;

    struct sched_param sp;
    int policy = 0;
    pthread_getschedparam(pthread_self(), &policy, &sp);

    /* Wait until all threads are spawned so they compete simultaneously */
    pthread_mutex_lock(&g_gate_mtx);
    g_ready_count++;
    if (g_ready_count == 3) {
        pthread_cond_broadcast(&g_gate_cv);
    }
    while (!g_go) {
        pthread_cond_wait(&g_gate_cv, &g_gate_mtx);
    }
    pthread_mutex_unlock(&g_gate_mtx);

    struct timespec t0, t1;
    clock_gettime(CLOCK_MONOTONIC, &t0);
    printf("[START]  %-6s thread | active priority=%d | policy=%s\n",
           cfg->label,
           sp.sched_priority,
           policy == SCHED_FIFO ? "SCHED_FIFO" : "OTHER");
    fflush(stdout);

    busy_work(cfg->work_units);

    clock_gettime(CLOCK_MONOTONIC, &t1);
    double ms = (double)(t1.tv_sec - t0.tv_sec) * 1e3 +
                (double)(t1.tv_nsec - t0.tv_nsec) / 1e6;

    printf("[FINISH] %-6s thread | active priority=%d | elapsed=%.2f ms\n",
           cfg->label, sp.sched_priority, ms);
    fflush(stdout);
    return NULL;
}

int main(void) {
    printf("==========================================================\n");
    printf("  QNX-Pilot AI | SCHED_FIFO Preemptive Priority Demo\n");
    printf("==========================================================\n");

    /* Spawn Low first, then Medium, then High to prove priority wins over spawn order */
    worker_cfg_t configs[3] = {
        { "LOW",    12, 25 },
        { "MEDIUM", 16, 25 },
        { "HIGH",   22, 25 }
    };

    pthread_t threads[3];

    for (int i = 0; i < 3; i++) {
        pthread_attr_t attr;
        struct sched_param param;
        memset(&param, 0, sizeof(param));
        param.sched_priority = configs[i].target_priority;

        pthread_attr_init(&attr);
        pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
        pthread_attr_setschedpolicy(&attr, SCHED_FIFO);
        pthread_attr_setschedparam(&attr, &param);

        int rc = pthread_create(&threads[i], &attr, rtos_worker, &configs[i]);
        pthread_attr_destroy(&attr);
        if (rc != 0) {
            fprintf(stderr, "pthread_create(%s) failed: %s\n",
                    configs[i].label, strerror(rc));
            return EXIT_FAILURE;
        }
    }

    /* Wait until all 3 workers are parked at the start gate, then release */
    pthread_mutex_lock(&g_gate_mtx);
    while (g_ready_count < 3) {
        pthread_cond_wait(&g_gate_cv, &g_gate_mtx);
    }
    printf("All 3 threads ready. Releasing start gate simultaneously...\n\n");
    fflush(stdout);
    g_go = 1;
    pthread_cond_broadcast(&g_gate_cv);
    pthread_mutex_unlock(&g_gate_mtx);

    for (int i = 0; i < 3; i++) {
        pthread_join(threads[i], NULL);
    }

    printf("\nNotice how HIGH (22) finishes ahead of MEDIUM (16) and LOW (12).\n");
    return EXIT_SUCCESS;
}
