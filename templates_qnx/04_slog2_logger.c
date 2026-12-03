/*
 * 04_slog2_logger.c
 * Native QNX Neutrino 8.0 Structured System Logging (slog2)
 *
 * Demonstrates:
 *  - Registering a slog2 buffer set with slog2_register()
 *  - Emitting structured INFO, NOTICE, and WARNING logs with slog2f()
 *  - Auto-linked with -lslog2 by QNX-Pilot AI when <sys/slog2.h> is included
 */

#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <sys/slog2.h>

int main(void) {
    printf("==========================================================\n");
    printf("  QNX-Pilot AI | Native QNX slog2 Structured Logger\n");
    printf("==========================================================\n");

    slog2_buffer_set_config_t config;
    slog2_buffer_t buffer_handles[2];

    config.num_buffers = 2;
    config.verbosity_level = SLOG2_INFO;
    config.buffer_set_name = "qnx_pilot_demo";

    /* Buffer 0: General application telemetry */
    config.buffer_config[0].buffer_name = "telemetry";
    config.buffer_config[0].num_pages = 4;

    /* Buffer 1: Diagnostic alerts */
    config.buffer_config[1].buffer_name = "alerts";
    config.buffer_config[1].num_pages = 2;

    if (slog2_register(&config, buffer_handles, 0) == -1) {
        fprintf(stderr, "slog2_register() failed. Is slogger2 running on QNX?\n");
        return EXIT_FAILURE;
    }

    pid_t pid = getpid();
    printf("Registered slog2 buffer set 'qnx_pilot_demo' (PID=%d)\n", pid);

    slog2f(buffer_handles[0], 1001, SLOG2_INFO,
           "QNX-Pilot AI initialized telemetry stream (pid=%d)", pid);
    printf("  -> Sent SLOG2_INFO   (code 1001) to 'telemetry' buffer\n");

    slog2f(buffer_handles[0], 1002, SLOG2_NOTICE,
           "Control loop cycle completed within 1.2ms budget (pid=%d)", pid);
    printf("  -> Sent SLOG2_NOTICE (code 1002) to 'telemetry' buffer\n");

    slog2f(buffer_handles[1], 2001, SLOG2_WARNING,
           "Simulated thermal threshold reached: 78.4 C (pid=%d)", pid);
    printf("  -> Sent SLOG2_WARNING (code 2001) to 'alerts' buffer\n");

    printf("\nOpen the 'Microkernel Telemetry' tab and click 'Refresh' to view these entries in slog2info.\n");
    return EXIT_SUCCESS;
}
