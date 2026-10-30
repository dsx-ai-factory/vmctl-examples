// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: Apache-2.0

// Stock libibverbs conformance probe. TCP exchanges metadata and barriers only;
// every tested payload or failed memory access is submitted through real verbs.
#define _POSIX_C_SOURCE 200809L
#include <arpa/inet.h>
#include <errno.h>
#include <infiniband/verbs.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

#define CAPACITY 8192U
#define TRANSFER 1024U
#define OFFSET 4093U
#define QKEY 0x11111111U
#define PSN 0x102030U
#define SENTINEL 0xa5U

struct resources {
    struct ibv_context *context;
    struct ibv_pd *pd;
    struct ibv_pd *other_pd;
    struct ibv_mr *mr;
    struct ibv_cq *cq;
    struct ibv_qp *qp;
    struct ibv_ah *ah;
    uint8_t *buffer;
    struct ibv_port_attr port;
};

struct endpoint {
    uint32_t qpn;
    uint32_t psn;
    uint16_t lid;
    uint64_t address;
    uint32_t rkey;
};

static int problem(const char *operation) {
    fprintf(stderr, "%s: %s\n", operation, strerror(errno));
    return -1;
}

static int reject(const char *message) {
    fprintf(stderr, "%s\n", message);
    return -1;
}

static int verbs_result(int result, const char *operation) {
    if (result == 0)
        return 0;
    errno = result > 0 ? result : EIO;
    return problem(operation);
}

static int monotonic_ms(uint64_t *value) {
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0)
        return problem("clock_gettime");
    *value = (uint64_t)now.tv_sec * 1000U + (uint64_t)now.tv_nsec / 1000000U;
    return 0;
}

static uint8_t pattern(size_t offset) {
    return (uint8_t)((offset * 73U + (offset >> 3) + 19U) & 0xffU);
}

static bool is_ud(const char *scenario) {
    return strcmp(scenario, "ud") == 0 || strcmp(scenario, "ud-wrong-qkey") == 0;
}

static bool is_read(const char *scenario) {
    return strcmp(scenario, "read") == 0 || strcmp(scenario, "denied-read") == 0;
}

static int transfer_bytes(int fd, void *buffer, size_t size, bool sending) {
    uint8_t *bytes = buffer;
    while (size != 0) {
        ssize_t count = sending ? send(fd, bytes, size, 0) : recv(fd, bytes, size, 0);
        if (count < 0 && errno == EINTR)
            continue;
        if (count < 0)
            return problem(sending ? "TCP send" : "TCP receive");
        if (count == 0)
            return reject("Peer closed the TCP coordination connection");
        bytes += (size_t)count;
        size -= (size_t)count;
    }
    return 0;
}

static int barrier(int fd) {
    uint8_t sent = 0x5a, received = 0;
    if (transfer_bytes(fd, &sent, 1, true) != 0 ||
        transfer_bytes(fd, &received, 1, false) != 0)
        return -1;
    return received == sent ? 0 : reject("Peer failed the coordination barrier");
}

static void put32(uint8_t *p, uint32_t value) {
    value = htonl(value);
    memcpy(p, &value, sizeof(value));
}

static uint32_t get32(const uint8_t *p) {
    uint32_t value;
    memcpy(&value, p, sizeof(value));
    return ntohl(value);
}

static int exchange_endpoint(int fd, const struct resources *r, struct endpoint *peer) {
    uint8_t local[32] = {0}, remote[32];
    uint64_t address = (uintptr_t)r->buffer;
    put32(local, r->qp->qp_num);
    put32(local + 4, PSN);
    put32(local + 8, r->port.lid);
    put32(local + 12, (uint32_t)(address >> 32));
    put32(local + 16, (uint32_t)address);
    put32(local + 20, r->mr->rkey);
    put32(local + 24, CAPACITY);
    if (transfer_bytes(fd, local, sizeof(local), true) != 0 ||
        transfer_bytes(fd, remote, sizeof(remote), false) != 0)
        return -1;
    peer->qpn = get32(remote);
    peer->psn = get32(remote + 4);
    peer->lid = (uint16_t)get32(remote + 8);
    peer->address = ((uint64_t)get32(remote + 12) << 32) | get32(remote + 16);
    peer->rkey = get32(remote + 20);
    if (get32(remote + 24) != CAPACITY || peer->qpn == 0 || peer->lid == 0)
        return reject("Peer returned invalid QP, LID, or memory metadata");
    return 0;
}

static int cleanup(struct resources *r) {
    int result = 0;
    if (r->ah && verbs_result(ibv_destroy_ah(r->ah), "destroy AH") != 0)
        result = -1;
    if (r->qp && verbs_result(ibv_destroy_qp(r->qp), "destroy QP") != 0)
        result = -1;
    if (r->cq && verbs_result(ibv_destroy_cq(r->cq), "destroy CQ") != 0)
        result = -1;
    if (r->mr && verbs_result(ibv_dereg_mr(r->mr), "deregister MR") != 0)
        result = -1;
    if (r->other_pd && verbs_result(ibv_dealloc_pd(r->other_pd), "deallocate other PD") != 0)
        result = -1;
    if (r->pd && verbs_result(ibv_dealloc_pd(r->pd), "deallocate PD") != 0)
        result = -1;
    if (r->context && verbs_result(ibv_close_device(r->context), "close device") != 0)
        result = -1;
    free(r->buffer);
    return result;
}

static int create_qp(struct resources *r, bool ud) {
    struct ibv_qp_init_attr init = {
        .send_cq = r->cq, .recv_cq = r->cq,
        .cap = {.max_send_wr = 4, .max_recv_wr = 4, .max_send_sge = 1, .max_recv_sge = 1},
        .qp_type = ud ? IBV_QPT_UD : IBV_QPT_RC,
    };
    r->qp = ibv_create_qp(r->pd, &init);
    if (!r->qp)
        return problem("create QP");
    struct ibv_qp_attr attr = {
        .qp_state = IBV_QPS_INIT, .port_num = 1, .pkey_index = 0,
        .qkey = QKEY,
        .qp_access_flags = IBV_ACCESS_REMOTE_READ | IBV_ACCESS_REMOTE_WRITE,
    };
    int mask = IBV_QP_STATE | IBV_QP_PKEY_INDEX | IBV_QP_PORT |
               (ud ? IBV_QP_QKEY : IBV_QP_ACCESS_FLAGS);
    return verbs_result(ibv_modify_qp(r->qp, &attr, mask), "QP RESET to INIT");
}

static int initialize(struct resources *r, const char *name, const char *scenario, bool server) {
    struct ibv_device **devices = ibv_get_device_list(NULL);
    if (!devices)
        return problem("list verbs devices");
    for (size_t i = 0; devices[i]; i++) {
        if (strcmp(ibv_get_device_name(devices[i]), name) == 0) {
            r->context = ibv_open_device(devices[i]);
            break;
        }
    }
    ibv_free_device_list(devices);
    if (!r->context)
        return reject("Cannot open the explicitly selected verbs device");
    if (verbs_result(ibv_query_port(r->context, 1, &r->port), "query port") != 0)
        return -1;
    if (r->port.link_layer != IBV_LINK_LAYER_INFINIBAND || r->port.state != IBV_PORT_ACTIVE)
        return reject("Selected device must have an ACTIVE InfiniBand port");
    r->pd = ibv_alloc_pd(r->context);
    if (!r->pd)
        return problem("allocate PD");
    struct ibv_pd *memory_pd = r->pd;
    if (server && strcmp(scenario, "cross-pd") == 0) {
        r->other_pd = ibv_alloc_pd(r->context);
        if (!r->other_pd)
            return problem("allocate second PD");
        memory_pd = r->other_pd;
    }
    int error = posix_memalign((void **)&r->buffer, 4096, CAPACITY);
    if (error != 0) {
        errno = error;
        return problem("allocate aligned buffer");
    }
    memset(r->buffer, SENTINEL, CAPACITY);
    if (server && is_read(scenario)) {
        for (size_t i = 0; i < CAPACITY; i++)
            r->buffer[i] = pattern(i);
    }
    int access = IBV_ACCESS_LOCAL_WRITE | IBV_ACCESS_REMOTE_READ | IBV_ACCESS_REMOTE_WRITE;
    if (server && strcmp(scenario, "denied-write") == 0)
        access &= ~IBV_ACCESS_REMOTE_WRITE;
    if (server && strcmp(scenario, "denied-read") == 0)
        access &= ~IBV_ACCESS_REMOTE_READ;
    r->mr = ibv_reg_mr(memory_pd, r->buffer, CAPACITY, access);
    if (!r->mr)
        return problem("register MR");
    r->cq = ibv_create_cq(r->context, 16, NULL, NULL, 0);
    if (!r->cq)
        return problem("create CQ");
    return create_qp(r, is_ud(scenario));
}

static int connect_qp(struct resources *r, const struct endpoint *peer, bool ud) {
    struct ibv_qp_attr attr = {.qp_state = IBV_QPS_RTR};
    int mask = IBV_QP_STATE;
    if (!ud) {
        attr.path_mtu = IBV_MTU_1024;
        attr.dest_qp_num = peer->qpn;
        attr.rq_psn = peer->psn;
        attr.max_dest_rd_atomic = 1;
        attr.min_rnr_timer = 12;
        attr.ah_attr.dlid = peer->lid;
        attr.ah_attr.port_num = 1;
        mask |= IBV_QP_AV | IBV_QP_PATH_MTU | IBV_QP_DEST_QPN | IBV_QP_RQ_PSN |
                IBV_QP_MAX_DEST_RD_ATOMIC | IBV_QP_MIN_RNR_TIMER;
    }
    if (verbs_result(ibv_modify_qp(r->qp, &attr, mask), "QP INIT to RTR") != 0)
        return -1;
    memset(&attr, 0, sizeof(attr));
    attr.qp_state = IBV_QPS_RTS;
    attr.sq_psn = PSN;
    mask = IBV_QP_STATE | IBV_QP_SQ_PSN;
    if (!ud) {
        attr.timeout = 14;
        attr.retry_cnt = 2;
        attr.rnr_retry = 2;
        attr.max_rd_atomic = 1;
        mask |= IBV_QP_TIMEOUT | IBV_QP_RETRY_CNT | IBV_QP_RNR_RETRY | IBV_QP_MAX_QP_RD_ATOMIC;
    }
    if (verbs_result(ibv_modify_qp(r->qp, &attr, mask), "QP RTR to RTS") != 0)
        return -1;
    if (ud) {
        struct ibv_ah_attr address = {.dlid = peer->lid, .port_num = 1};
        r->ah = ibv_create_ah(r->pd, &address);
        if (!r->ah)
            return problem("create UD address handle");
    }
    return 0;
}

// Return 0 only for an observed CQE; timeout is explicit and never success.
static int completion(struct resources *r, struct ibv_wc *wc, bool expect_none) {
    uint64_t start, now;
    if (monotonic_ms(&start) != 0)
        return -1;
    for (;;) {
        int count = ibv_poll_cq(r->cq, 1, wc);
        if (count < 0)
            return reject("CQ polling failed");
        if (count == 1)
            return expect_none ? reject("Unexpected receive completion for rejected UD packet") : 0;
        if (monotonic_ms(&now) != 0)
            return -1;
        if (now - start > (expect_none ? 500U : 10000U))
            return expect_none ? 0 : reject("No work completion within 10 seconds");
        struct timespec pause = {.tv_nsec = 1000000};
        if (nanosleep(&pause, NULL) != 0 && errno != EINTR)
            return problem("completion wait");
    }
}

static int receive_ud(struct resources *r) {
    struct ibv_sge sge = {.addr = (uintptr_t)r->buffer, .length = TRANSFER + 40U,
                          .lkey = r->mr->lkey};
    struct ibv_recv_wr wr = {.wr_id = 2, .sg_list = &sge, .num_sge = 1}, *bad = NULL;
    return verbs_result(ibv_post_recv(r->qp, &wr, &bad), "post UD receive");
}

static int post(struct resources *r, const struct endpoint *peer, const char *scenario,
                enum ibv_wc_status *observed) {
    bool ud = is_ud(scenario), reading = is_read(scenario);
    unsigned length = strcmp(scenario, "bounds") == 0 ? 32U : TRANSFER;
    unsigned local_offset = reading ? OFFSET : 0;
    if (!reading) {
        for (size_t i = 0; i < length; i++)
            r->buffer[i] = pattern(i);
    }
    struct ibv_sge sge = {.addr = (uintptr_t)(r->buffer + local_offset), .length = length,
                          .lkey = r->mr->lkey};
    if (strcmp(scenario, "bad-lkey") == 0)
        sge.lkey ^= 0x01000000U;
    struct ibv_send_wr wr = {
        .wr_id = 1, .sg_list = &sge, .num_sge = 1, .send_flags = IBV_SEND_SIGNALED,
        .opcode = ud ? IBV_WR_SEND : (reading ? IBV_WR_RDMA_READ : IBV_WR_RDMA_WRITE),
    }, *bad = NULL;
    if (ud) {
        wr.wr.ud.ah = r->ah;
        wr.wr.ud.remote_qpn = peer->qpn;
        wr.wr.ud.remote_qkey = strcmp(scenario, "ud-wrong-qkey") == 0 ? QKEY + 1 : QKEY;
    } else {
        wr.wr.rdma.remote_addr = peer->address + (strcmp(scenario, "bounds") == 0
                                                ? CAPACITY - 8U : OFFSET);
        wr.wr.rdma.rkey = peer->rkey;
        if (strcmp(scenario, "bad-rkey") == 0)
            wr.wr.rdma.rkey ^= 0x01000000U;
    }
    if (verbs_result(ibv_post_send(r->qp, &wr, &bad), "post send") != 0)
        return -1;
    struct ibv_wc wc = {0};
    if (completion(r, &wc, false) != 0)
        return -1;
    enum ibv_wc_status expected = IBV_WC_SUCCESS;
    if (strcmp(scenario, "bad-lkey") == 0)
        expected = IBV_WC_LOC_PROT_ERR;
    else if (!ud && strcmp(scenario, "read") != 0 && strcmp(scenario, "write") != 0)
        expected = IBV_WC_REM_ACCESS_ERR;
    *observed = wc.status;
    if (wc.wr_id != 1 || wc.status != expected) {
        fprintf(stderr, "Unexpected completion: wr_id=%llu status=%s expected=%s\n",
                (unsigned long long)wc.wr_id, ibv_wc_status_str(wc.status),
                ibv_wc_status_str(expected));
        return -1;
    }
    if (expected == IBV_WC_SUCCESS && wc.opcode != (ud ? IBV_WC_SEND :
                                                  (reading ? IBV_WC_RDMA_READ : IBV_WC_RDMA_WRITE)))
        return reject("Unexpected completion opcode");
    if (reading) {
        for (size_t i = 0; i < CAPACITY; i++) {
            uint8_t wanted = strcmp(scenario, "read") == 0 && i >= OFFSET && i < OFFSET + length
                             ? pattern(i) : SENTINEL;
            if (r->buffer[i] != wanted) {
                fprintf(stderr, "Client READ buffer mismatch at offset %zu\n", i);
                return -1;
            }
        }
    }
    return 0;
}

static int verify_server(struct resources *r, const char *scenario) {
    bool ud = is_ud(scenario);
    if (ud) {
        struct ibv_wc wc = {0};
        bool reject_packet = strcmp(scenario, "ud-wrong-qkey") == 0;
        if (completion(r, &wc, reject_packet) != 0)
            return -1;
        if (!reject_packet && (wc.wr_id != 2 || wc.status != IBV_WC_SUCCESS ||
                               wc.opcode != IBV_WC_RECV || wc.byte_len != TRANSFER + 40U ||
                               (wc.wc_flags & IBV_WC_GRH) != 0))
            return reject("UD completion has incorrect length, opcode, status, or GRH flag");
    }
    for (size_t i = 0; i < CAPACITY; i++) {
        uint8_t expected = SENTINEL;
        if (is_read(scenario))
            expected = pattern(i);
        else if (strcmp(scenario, "write") == 0 && i >= OFFSET && i < OFFSET + TRANSFER)
            expected = pattern(i - OFFSET);
        else if (strcmp(scenario, "ud") == 0) {
            // Without IBV_WC_GRH the reserved 40 bytes have unspecified contents.
            if (i < 40U)
                continue;
            if (i < TRANSFER + 40U)
                expected = pattern(i - 40U);
        }
        if (r->buffer[i] != expected) {
            fprintf(stderr, "Server buffer mismatch at offset %zu (got=%u expected=%u)\n",
                    i, r->buffer[i], expected);
            return -1;
        }
    }
    return 0;
}

static int open_connection(bool server, unsigned port, const char *address) {
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0)
        return problem("TCP socket");
    struct timeval timeout = {.tv_sec = 15};
    int one = 1;
    if (setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one)) != 0 ||
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) != 0 ||
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout)) != 0) {
        problem("TCP socket options");
        if (close(fd) != 0)
            problem("close failed socket");
        return -1;
    }
    struct sockaddr_in socket_address = {.sin_family = AF_INET, .sin_port = htons((uint16_t)port)};
    if (server) {
        socket_address.sin_addr.s_addr = htonl(INADDR_ANY);
        if (bind(fd, (struct sockaddr *)&socket_address, sizeof(socket_address)) != 0 ||
            listen(fd, 1) != 0) {
            problem("TCP bind/listen");
            if (close(fd) != 0)
                problem("close failed listener");
            return -1;
        }
        int connection = accept(fd, NULL, NULL);
        if (connection < 0)
            problem("TCP accept");
        if (close(fd) != 0) {
            problem("close listener");
            if (connection >= 0 && close(connection) != 0)
                problem("close accepted connection");
            return -1;
        }
        return connection;
    }
    if (inet_pton(AF_INET, address, &socket_address.sin_addr) != 1 ||
        connect(fd, (struct sockaddr *)&socket_address, sizeof(socket_address)) != 0) {
        problem("TCP connect");
        if (close(fd) != 0)
            problem("close failed connection");
        return -1;
    }
    return fd;
}

int main(int argc, char **argv) {
    const char *scenarios[] = {"write", "read", "ud", "bad-rkey", "bad-lkey",
                              "denied-write", "denied-read", "cross-pd", "bounds",
                              "stale-rkey", "ud-wrong-qkey"};
    bool server = argc >= 2 && strcmp(argv[1], "server") == 0;
    if ((server && argc != 5) || (!server && (argc != 6 || strcmp(argv[1], "client") != 0))) {
        fprintf(stderr, "Usage: %s server DEVICE SCENARIO PORT\n"
                        "       %s client DEVICE SCENARIO PORT SERVER_IP\n", argv[0], argv[0]);
        return 2;
    }
    const char *scenario = argv[3];
    bool known = false;
    for (size_t i = 0; i < sizeof(scenarios) / sizeof(scenarios[0]); i++)
        known |= strcmp(scenario, scenarios[i]) == 0;
    char *end = NULL;
    unsigned long port = strtoul(argv[4], &end, 10);
    if (!known || !end || *end || port == 0 || port > 65535) {
        reject("Unknown scenario or invalid TCP port");
        return 2;
    }
    if (signal(SIGPIPE, SIG_IGN) == SIG_ERR) {
        problem("ignore SIGPIPE");
        return 1;
    }
    struct resources resources = {0};
    struct endpoint peer = {0};
    enum ibv_wc_status observed = IBV_WC_SUCCESS;
    enum ibv_wc_status replacement_observed = IBV_WC_SUCCESS;
    uint32_t revoked_rkey = 0, replacement_rkey = 0;
    bool stale = strcmp(scenario, "stale-rkey") == 0;
    int fd = -1, result = 1;
    if (initialize(&resources, argv[2], scenario, server) != 0)
        goto done;
    fd = open_connection(server, (unsigned)port, server ? NULL : argv[5]);
    if (fd < 0 || exchange_endpoint(fd, &resources, &peer) != 0 ||
        connect_qp(&resources, &peer, is_ud(scenario)) != 0)
        goto done;
    if (stale)
        revoked_rkey = server ? resources.mr->rkey : peer.rkey;
    if (server && stale) {
        if (verbs_result(ibv_dereg_mr(resources.mr), "invalidate original MR") != 0)
            goto done;
        // Keep the key revoked until the failed access and unchanged-memory
        // checks finish. Linux's MR cache may reuse the exact full key later.
        resources.mr = NULL;
    }
    if (server && is_ud(scenario) && receive_ud(&resources) != 0)
        goto done;
    if (barrier(fd) != 0)
        goto done;
    if (!server && post(&resources, &peer, scenario, &observed) != 0)
        goto done;
    if (barrier(fd) != 0)
        goto done;
    if (server && verify_server(&resources, scenario) != 0)
        goto done;
    if (barrier(fd) != 0)
        goto done;
    if (stale) {
        // The remote-access error faults the first RC connection. Prove a new
        // registration works through fresh QPs and its actually returned key.
        if (verbs_result(ibv_destroy_qp(resources.qp), "destroy revoked-key QP") != 0)
            goto done;
        resources.qp = NULL;
        if (server) {
            resources.mr = ibv_reg_mr(resources.pd, resources.buffer, CAPACITY,
                                     IBV_ACCESS_LOCAL_WRITE | IBV_ACCESS_REMOTE_READ | IBV_ACCESS_REMOTE_WRITE);
            if (!resources.mr) {
                problem("register replacement MR");
                goto done;
            }
        }
        if (create_qp(&resources, false) != 0 || exchange_endpoint(fd, &resources, &peer) != 0 ||
            connect_qp(&resources, &peer, false) != 0)
            goto done;
        replacement_rkey = server ? resources.mr->rkey : peer.rkey;
        if (barrier(fd) != 0)
            goto done;
        if (!server && post(&resources, &peer, "write", &replacement_observed) != 0)
            goto done;
        if (barrier(fd) != 0)
            goto done;
        if (server && verify_server(&resources, "write") != 0)
            goto done;
        if (barrier(fd) != 0)
            goto done;
    }
    result = 0;
done:
    if (fd >= 0 && close(fd) != 0) {
        problem("close coordination connection");
        result = 1;
    }
    if (cleanup(&resources) != 0)
        result = 1;
    if (result == 0) {
        printf("{\"scenario\":\"%s\",\"role\":\"%s\",\"status\":\"passed\","
               "\"bytes\":%u,\"completion_status\":%u", scenario, server ? "server" : "client",
               strcmp(scenario, "bounds") == 0 ? 32U : TRANSFER, (unsigned)observed);
        if (stale)
            printf(",\"revoked_rkey\":%u,\"replacement_rkey\":%u,\"replacement_bytes\":%u,"
                   "\"replacement_completion_status\":%u", revoked_rkey, replacement_rkey,
                   TRANSFER, (unsigned)replacement_observed);
        puts("}");
    }
    return result;
}
