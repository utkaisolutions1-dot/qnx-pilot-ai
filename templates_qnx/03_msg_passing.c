/*
 * 03_msg_passing.c
 * Native QNX Neutrino 8.0 Microkernel Message Passing (IPC)
 *
 * Demonstrates:
 *  - ChannelCreate()  : Server creates a kernel message channel
 *  - ConnectAttach()  : Client attaches a connection to the channel
 *  - MsgSend()        : Client performs synchronous Send-Block-Reply
 *  - MsgReceive()     : Server receives the client message
 *  - MsgReply()       : Server unblocks client with a structured response
 */

#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <errno.h>
#include <pthread.h>
#include <time.h>
#include <sys/neutrino.h>
#include <sys/netmgr.h>

#define MSG_COUNT 5

typedef struct {
    int32_t seq;
    double  sensor_temp_c;
    char    tag[32];
} sensor_req_t;

typedef struct {
    int32_t seq;
    int32_t status_code;
    char    ack_text[48];
} sensor_reply_t;

static int g_chid = -1;

static void *ipc_server_thread(void *arg) {
    (void)arg;
    for (int i = 0; i < MSG_COUNT; i++) {
        sensor_req_t req;
        int rcvid = MsgReceive(g_chid, &req, sizeof(req), NULL);
        if (rcvid == -1) {
            fprintf(stderr, "[Server] MsgReceive failed: %s\n", strerror(errno));
            break;
        }

        printf("[Server] MsgReceive(rcvid=%d) <- seq=%d tag=%s temp=%.2f C\n",
               rcvid, req.seq, req.tag, req.sensor_temp_c);
        fflush(stdout);

        sensor_reply_t rep;
        rep.seq = req.seq;
        rep.status_code = 200;
        snprintf(rep.ack_text, sizeof(rep.ack_text),
                 "OK: %.2f C logged by QNX server", req.sensor_temp_c);

        if (MsgReply(rcvid, EOK, &rep, sizeof(rep)) == -1) {
            fprintf(stderr, "[Server] MsgReply failed: %s\n", strerror(errno));
        }
    }
    return NULL;
}

int main(void) {
    printf("==========================================================\n");
    printf("  QNX-Pilot AI | Native Microkernel IPC (Send/Recv/Reply)\n");
    printf("==========================================================\n");

    g_chid = ChannelCreate(0);
    if (g_chid == -1) {
        fprintf(stderr, "ChannelCreate failed: %s\n", strerror(errno));
        return EXIT_FAILURE;
    }
    printf("Created QNX channel chid=%d\n", g_chid);

    pthread_t srv_tid;
    if (pthread_create(&srv_tid, NULL, ipc_server_thread, NULL) != 0) {
        fprintf(stderr, "Failed to start server thread\n");
        ChannelDestroy(g_chid);
        return EXIT_FAILURE;
    }

    int coid = ConnectAttach(ND_LOCAL_NODE, 0, g_chid, _NTO_SIDE_CHANNEL, 0);
    if (coid == -1) {
        fprintf(stderr, "ConnectAttach failed: %s\n", strerror(errno));
        ChannelDestroy(g_chid);
        return EXIT_FAILURE;
    }
    printf("Client attached to chid=%d via coid=%d\n\n", g_chid, coid);

    double total_rtt_us = 0.0;
    for (int i = 1; i <= MSG_COUNT; i++) {
        sensor_req_t req;
        req.seq = i;
        req.sensor_temp_c = 24.5 + (double)i * 0.75;
        snprintf(req.tag, sizeof(req.tag), "IMU_NODE_%02d", i);

        sensor_reply_t rep;
        struct timespec t0, t1;
        clock_gettime(CLOCK_MONOTONIC, &t0);

        int status = MsgSend(coid, &req, sizeof(req), &rep, sizeof(rep));

        clock_gettime(CLOCK_MONOTONIC, &t1);
        double rtt_us = (double)(t1.tv_sec - t0.tv_sec) * 1e6 +
                        (double)(t1.tv_nsec - t0.tv_nsec) / 1e3;

        if (status == -1) {
            fprintf(stderr, "[Client] MsgSend failed: %s\n", strerror(errno));
            break;
        }
        total_rtt_us += rtt_us;

        printf("[Client] Reply #%d (code=%d, RTT=%.1f us): %s\n\n",
               rep.seq, rep.status_code, rtt_us, rep.ack_text);
        fflush(stdout);
    }

    pthread_join(srv_tid, NULL);
    ConnectDetach(coid);
    ChannelDestroy(g_chid);

    printf("Average synchronous QNX IPC Round-Trip Time: %.1f us\n",
           total_rtt_us / MSG_COUNT);
    return EXIT_SUCCESS;
}
