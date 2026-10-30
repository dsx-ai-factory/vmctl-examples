// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: Apache-2.0

// Stock libibverbs conformance probe. TCP exchanges metadata and barriers only;
// every tested payload or failed memory access is submitted through real verbs.
#define _POSIX_C_SOURCE 200809L
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <infiniband/verbs.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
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
    return (uint8_t)((offset * 73U + (offset >> 3) + (offset >> 11) * 29U + 19U) & 0xffU);
}

static bool matches_pattern(const uint8_t *bytes, size_t length) {
    for (size_t i = 0; i < length; i++)
        if (bytes[i] != pattern(i))
            return false;
    return true;
}

// The payload checker must detect wrong placement as well as changed bytes.
// Exercise the same checker used by segmented READ with every 1/2 KiB block
// duplication and exchange. A pattern repeating every 2 KiB fails this guard.
static int check_pattern_discrimination(void) {
    uint8_t original[CAPACITY], changed[CAPACITY];
    for (size_t i = 0; i < CAPACITY; i++)
        original[i] = pattern(i);
    if (!matches_pattern(original, CAPACITY))
        return reject("Pattern checker rejected its original payload");
    for (unsigned size = 1024; size <= 2048; size *= 2) {
        for (unsigned first = 0; first < CAPACITY; first += size) {
            for (unsigned second = first + size; second < CAPACITY; second += size) {
                memcpy(changed, original, CAPACITY);
                memcpy(changed + first, original + second, size);
                if (matches_pattern(changed, CAPACITY))
                    return reject("Test pattern cannot detect duplicated payload blocks");
                memcpy(changed + second, original + first, size);
                if (matches_pattern(changed, CAPACITY))
                    return reject("Test pattern cannot detect exchanged payload blocks");
            }
        }
    }
    return 0;
}

static bool is_ud(const char *scenario) {
    return strcmp(scenario, "ud") == 0 || strcmp(scenario, "ud-wrong-qkey") == 0 ||
           strcmp(scenario, "ud-drop") == 0;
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

static int create_qp_sized(struct resources *r, bool ud, unsigned depth, unsigned sges) {
    struct ibv_qp_init_attr init = {
        .send_cq = r->cq, .recv_cq = r->cq,
        .cap = {.max_send_wr = depth, .max_recv_wr = depth,
                .max_send_sge = sges, .max_recv_sge = sges},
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

static int create_qp(struct resources *r, bool ud) {
    return create_qp_sized(r, ud, 4, 1);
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

static int connect_qp_retry(struct resources *r, const struct endpoint *peer, bool ud, uint8_t rnr_retry) {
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
        attr.rnr_retry = rnr_retry;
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

static int connect_qp(struct resources *r, const struct endpoint *peer, bool ud) {
    return connect_qp_retry(r, peer, ud, 2);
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
        bool reject_packet = strcmp(scenario, "ud-wrong-qkey") == 0 || strcmp(scenario, "ud-drop") == 0;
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

static int open_connection(bool server, unsigned port, const char *address, unsigned timeout_seconds) {
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0)
        return problem("TCP socket");
    struct timeval timeout = {.tv_sec = timeout_seconds};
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

struct measurements {
    uint64_t operations, bytes, completions;
    unsigned completion_status, allocated_qps, cq_capacity;
};

static bool extended_scenario(const char *name) {
    const char *names[] = {"rnr-exhaustion", "retry-exhaustion", "peer-qp-reset", "qp-error-flush",
                          "rc-ordered", "boundary-sge", "concurrent-qps", "cq-overrun",
                          "qp-limits", "fabric-isolation", "peer-loss", "read-segmented", "packet-loss"};
    for (size_t i = 0; i < sizeof(names) / sizeof(names[0]); i++)
        if (strcmp(name, names[i]) == 0)
            return true;
    return false;
}

static int change_state(struct resources *r, enum ibv_qp_state state) {
    struct ibv_qp_attr attr = {.qp_state = state};
    return verbs_result(ibv_modify_qp(r->qp, &attr, IBV_QP_STATE), "change QP state");
}

static int check_state(struct resources *r, enum ibv_qp_state state) {
    struct ibv_qp_attr attr = {0};
    struct ibv_qp_init_attr init = {0};
    if (verbs_result(ibv_query_qp(r->qp, &attr, IBV_QP_STATE, &init), "query QP state") != 0)
        return -1;
    return attr.qp_state == state ? 0 : reject("QP reported the wrong state");
}

static int replace_qp(struct resources *r, unsigned depth, unsigned sges) {
    if (verbs_result(ibv_destroy_qp(r->qp), "replace QP") != 0)
        return -1;
    r->qp = NULL;
    return create_qp_sized(r, false, depth, sges);
}

static int receive_at(struct resources *r, uint64_t id, unsigned offset, unsigned length) {
    struct ibv_sge sge = {.addr = (uintptr_t)(r->buffer + offset), .length = length,
                          .lkey = r->mr->lkey};
    struct ibv_recv_wr wr = {.wr_id = id, .sg_list = &sge, .num_sge = 1}, *bad = NULL;
    return verbs_result(ibv_post_recv(r->qp, &wr, &bad), "post guarded receive");
}

static int send_at(struct resources *r, const struct endpoint *peer, enum ibv_wr_opcode opcode,
                   uint64_t id, unsigned local, unsigned remote, unsigned length, bool scattered) {
    struct ibv_sge sges[3] = {0};
    unsigned count = length == 0 ? 0 : scattered && length >= 3 ? 3 : 1;
    unsigned sizes[3] = {length, 0, 0};
    if (count == 3) {
        sizes[0] = 1;
        sizes[1] = length / 2;
        sizes[2] = length - sizes[0] - sizes[1];
    }
    unsigned cursor = local;
    for (unsigned i = 0; i < count; i++) {
        sges[i] = (struct ibv_sge){.addr = (uintptr_t)(r->buffer + cursor),
                                 .length = sizes[i], .lkey = r->mr->lkey};
        cursor += sizes[i];
    }
    struct ibv_send_wr wr = {.wr_id = id, .sg_list = sges, .num_sge = (int)count,
                             .opcode = opcode, .send_flags = IBV_SEND_SIGNALED}, *bad = NULL;
    if (opcode != IBV_WR_SEND) {
        wr.wr.rdma.remote_addr = peer->address + remote;
        wr.wr.rdma.rkey = peer->rkey;
    }
    return verbs_result(ibv_post_send(r->qp, &wr, &bad), "post measured work");
}

static int expect_completion(struct resources *r, uint64_t id, enum ibv_wc_status status,
                             enum ibv_wc_opcode opcode, unsigned length, struct measurements *m) {
    struct ibv_wc wc = {0};
    if (completion(r, &wc, false) != 0)
        return -1;
    m->completions++;
    m->completion_status = wc.status;
    if (wc.wr_id != id || wc.status != status ||
        (status == IBV_WC_SUCCESS && (wc.opcode != opcode ||
         (opcode == IBV_WC_RECV && wc.byte_len != length)))) {
        fprintf(stderr, "Unexpected measured CQE id=%llu status=%u opcode=%u length=%u; "
                        "wanted id=%llu status=%u opcode=%u length=%u\n",
                (unsigned long long)wc.wr_id, wc.status, wc.opcode, wc.byte_len,
                (unsigned long long)id, status, opcode, length);
        return -1;
    }
    return 0;
}

static int unchanged(struct resources *r) {
    for (unsigned i = 0; i < CAPACITY; i++)
        if (r->buffer[i] != SENTINEL)
            return reject("A protected/sentinel buffer was modified");
    return 0;
}

static int no_completion(struct resources *r) {
    struct ibv_wc ignored = {0};
    return completion(r, &ignored, true);
}

static int exhausted(struct resources *r, const struct endpoint *peer, int fd, bool server,
                     const char *scenario, struct measurements *m) {
    bool rnr = strcmp(scenario, "rnr-exhaustion") == 0;
    bool isolation = strcmp(scenario, "fabric-isolation") == 0;
    bool retry = strcmp(scenario, "retry-exhaustion") == 0;
    bool reset = strcmp(scenario, "peer-qp-reset") == 0;
    bool loss = strcmp(scenario, "packet-loss") == 0;
    if (reset) {
        // A successful RC exchange binds both connected QPs to the current
        // peer lifetime. Retiring an unbound QP before its first request can
        // legitimately produce ACK retry exhaustion instead of a flush.
        if (server && receive_at(r, 1, 0, TRANSFER) != 0)
            return -1;
        if (barrier(fd) != 0)
            return -1;
        if (!server) {
            for (unsigned i = 0; i < TRANSFER; i++)
                r->buffer[i] = pattern(i);
            if (send_at(r, peer, IBV_WR_SEND, 1, 0, 0, TRANSFER, false) != 0)
                return -1;
        }
        if (expect_completion(r, 1, IBV_WC_SUCCESS, server ? IBV_WC_RECV : IBV_WC_SEND,
                              TRANSFER, m) != 0)
            return -1;
        for (unsigned i = 0; i < CAPACITY; i++)
            if (r->buffer[i] != (i < TRANSFER ? pattern(i) : SENTINEL))
                return reject("Peer-reset warmup payload or guard bytes differ");
        memset(r->buffer, SENTINEL, CAPACITY);
        if (barrier(fd) != 0)
            return -1;
    }
    if (server && !rnr) {
        // RESET explicitly retires the advertised peer lifetime. An INIT
        // guard instead remains allocated and silently rejects requests,
        // exercising ACK retry exhaustion rather than retirement flushing.
        if (reset && (change_state(r, IBV_QPS_RESET) != 0 || check_state(r, IBV_QPS_RESET) != 0))
            return -1;
        if ((isolation || retry) && check_state(r, IBV_QPS_INIT) != 0)
            return -1;
        if ((isolation || retry || loss) && receive_at(r, 2, 0, TRANSFER) != 0)
            return -1;
    }
    if (barrier(fd) != 0)
        return -1;
    if (!server) {
        if (reset) {
            // Observe the remote lifetime invalidation through the stock
            // driver before submitting WR2. This tests post-retirement work;
            // the separate peer-loss scenario covers accepted in-flight work.
            uint64_t started, now;
            if (monotonic_ms(&started) != 0)
                return -1;
            for (;;) {
                struct ibv_qp_attr attr = {0};
                struct ibv_qp_init_attr init = {0};
                if (verbs_result(ibv_query_qp(r->qp, &attr, IBV_QP_STATE, &init),
                                 "observe retired peer QP lifetime") != 0)
                    return -1;
                if (attr.qp_state == IBV_QPS_ERR)
                    break;
                if (attr.qp_state != IBV_QPS_RTS)
                    return reject("Peer-reset sender entered an unexpected QP state");
                if (monotonic_ms(&now) != 0)
                    return -1;
                if (now - started >= 10000)
                    return reject("Bound peer RESET did not put sender QP in ERROR within 10 seconds");
                struct timespec pause = {.tv_nsec = 1000000};
                if (nanosleep(&pause, NULL) != 0 && errno != EINTR)
                    return problem("wait for peer QP retirement");
            }
        }
        for (unsigned i = 0; i < TRANSFER; i++)
            r->buffer[i] = pattern(i);
        enum ibv_wc_status expected = rnr ? IBV_WC_RNR_RETRY_EXC_ERR :
                                      reset ? IBV_WC_WR_FLUSH_ERR : IBV_WC_RETRY_EXC_ERR;
        uint64_t id = reset ? 2 : 1;
        if (send_at(r, peer, IBV_WR_SEND, id, 0, 0, TRANSFER, false) != 0 ||
            expect_completion(r, id, expected, IBV_WC_SEND, 0, m) != 0)
            return -1;
    }
    if (barrier(fd) != 0)
        return -1;
    if (server && (unchanged(r) != 0 ||
        (reset && check_state(r, IBV_QPS_RESET) != 0) ||
        ((retry || isolation) && check_state(r, IBV_QPS_INIT) != 0)))
        return -1;
    if (no_completion(r) != 0)
        return -1;
    if (!server)
        for (unsigned i = 0; i < CAPACITY; i++)
            if (r->buffer[i] != (i < TRANSFER ? pattern(i) : SENTINEL))
                return reject("Failed SEND altered its source or sentinel bytes");
    m->operations = reset ? 2 : 1;
    m->bytes = reset ? TRANSFER : 0;
    return barrier(fd);
}

static int flush_receives(struct resources *r, int fd, struct measurements *m) {
    if (receive_at(r, 1, 0, 1024) != 0 || receive_at(r, 2, 1024, 1024) != 0 ||
        barrier(fd) != 0 || change_state(r, IBV_QPS_ERR) != 0)
        return -1;
    for (unsigned i = 1; i <= 2; i++)
        if (expect_completion(r, i, IBV_WC_WR_FLUSH_ERR, IBV_WC_RECV, 0, m) != 0)
            return -1;
    if (unchanged(r) != 0 || no_completion(r) != 0 || check_state(r, IBV_QPS_ERR) != 0 ||
        change_state(r, IBV_QPS_RESET) != 0 || check_state(r, IBV_QPS_RESET) != 0)
        return -1;
    m->operations = 2;
    return barrier(fd);
}

static int ordered_messages(struct resources *r, const struct endpoint *peer, int fd,
                            bool server, struct measurements *m) {
    for (unsigned batch = 0; batch < 8; batch++) {
        memset(r->buffer, SENTINEL, CAPACITY);
        for (unsigned slot = 0; slot < 4; slot++) {
            unsigned sequence = batch * 4 + slot;
            if (server) {
                if (receive_at(r, sequence + 1, slot * TRANSFER, TRANSFER) != 0)
                    return -1;
            } else {
                for (unsigned i = 0; i < TRANSFER; i++)
                    r->buffer[slot * TRANSFER + i] = pattern(i + sequence * 29);
            }
        }
        if (barrier(fd) != 0)
            return -1;
        if (!server)
            for (unsigned slot = 0; slot < 4; slot++)
                if (send_at(r, peer, IBV_WR_SEND, batch * 4 + slot + 1,
                            slot * TRANSFER, 0, TRANSFER, false) != 0)
                    return -1;
        for (unsigned slot = 0; slot < 4; slot++) {
            if (expect_completion(r, batch * 4 + slot + 1, IBV_WC_SUCCESS,
                                  server ? IBV_WC_RECV : IBV_WC_SEND, TRANSFER, m) != 0)
                return -1;
        }
        for (unsigned i = 0; i < CAPACITY; i++) {
            uint8_t wanted = i < 4 * TRANSFER ?
                pattern(i % TRANSFER + (batch * 4 + i / TRANSFER) * 29) : SENTINEL;
            if (r->buffer[i] != wanted)
                return reject("Ordered SEND payload or guard bytes differ");
        }
        if (barrier(fd) != 0)
            return -1;
    }
    // Leave a real receive available after all expected traffic. An extra
    // delivery must produce a CQE or modify the sentinel, rather than hiding
    // behind an empty receive queue.
    memset(r->buffer, SENTINEL, CAPACITY);
    if (server && receive_at(r, 33, 0, TRANSFER) != 0)
        return -1;
    if (barrier(fd) != 0 || no_completion(r) != 0 || unchanged(r) != 0)
        return -1;
    m->operations = 32;
    m->bytes = 32 * TRANSFER;
    return barrier(fd);
}

static int boundary_sges(struct resources *r, const struct endpoint *peer, int fd,
                         bool server, struct measurements *m) {
    const unsigned lengths[] = {0, 1, 255, 256, 1023, 1024, 1025, 4095, 4096, 4097, CAPACITY};
    for (unsigned reading = 0; reading <= 1; reading++) {
        for (unsigned item = 0; item < sizeof(lengths) / sizeof(lengths[0]); item++) {
            unsigned length = lengths[item], offset = length + 3 <= CAPACITY ? 3 : 0;
            bool source = server == (reading != 0);
            for (unsigned i = 0; i < CAPACITY; i++)
                r->buffer[i] = source ? pattern(i + item * 17) : SENTINEL;
            if (barrier(fd) != 0)
                return -1;
            if (!server &&
                (send_at(r, peer, reading ? IBV_WR_RDMA_READ : IBV_WR_RDMA_WRITE,
                         item + 1, offset, offset, length, true) != 0 ||
                 expect_completion(r, item + 1, IBV_WC_SUCCESS,
                                   reading ? IBV_WC_RDMA_READ : IBV_WC_RDMA_WRITE, 0, m) != 0))
                return -1;
            if (barrier(fd) != 0)
                return -1;
            for (unsigned i = 0; i < CAPACITY; i++) {
                uint8_t expected = source || (i >= offset && i < offset + length) ?
                                   pattern(i + item * 17) : SENTINEL;
                if (r->buffer[i] != expected)
                    return reject("Boundary/SGE transfer changed incorrect bytes");
            }
            if (barrier(fd) != 0)
                return -1;
            m->operations++;
            m->bytes += length;
        }
    }
    return no_completion(r);
}

static int segmented_read(struct resources *r, const struct endpoint *peer, int fd,
                          bool server, struct measurements *m) {
    if (check_pattern_discrimination() != 0)
        return -1;
    for (unsigned i = 0; i < CAPACITY; i++)
        r->buffer[i] = server ? pattern(i) : SENTINEL;
    if (barrier(fd) != 0)
        return -1;
    if (!server &&
        (send_at(r, peer, IBV_WR_RDMA_READ, 1, 0, 0, CAPACITY, false) != 0 ||
         expect_completion(r, 1, IBV_WC_SUCCESS, IBV_WC_RDMA_READ, 0, m) != 0))
        return -1;
    if (barrier(fd) != 0)
        return -1;
    if (!matches_pattern(r->buffer, CAPACITY))
        return reject("Segmented READ did not preserve the complete source/destination payload");
    if (no_completion(r) != 0)
        return -1;
    m->operations = 1;
    m->bytes = CAPACITY;
    return barrier(fd);
}

static int qp_limits(struct resources *r, int fd, struct measurements *m) {
    struct ibv_device_attr device = {0};
    if (verbs_result(ibv_query_device(r->context, &device), "query QP limit") != 0)
        return -1;
    if (device.max_qp < 2 || device.max_qp > 1024)
        return reject("Unexpected QP limit outside bounded test profile");
    struct ibv_qp **qps = calloc((size_t)device.max_qp + 1, sizeof(*qps));
    if (!qps)
        return problem("allocate QP test inventory");
    unsigned first_count = 0, allocated = 0;
    int result = -1;
    for (unsigned pass = 0; pass < 2; pass++) {
        for (;;) {
            struct ibv_qp_init_attr init = {.send_cq = r->cq, .recv_cq = r->cq,
                .cap = {.max_send_wr = 1, .max_recv_wr = 1, .max_send_sge = 1, .max_recv_sge = 1},
                .qp_type = IBV_QPT_RC};
            errno = 0;
            struct ibv_qp *qp = ibv_create_qp(r->pd, &init);
            if (!qp) {
                if (errno != ENOMEM && errno != ENOSPC) {
                    problem("QP exhaustion returned an unexpected error");
                    goto done;
                }
                break;
            }
            qps[allocated++] = qp;
            if (allocated > (unsigned)device.max_qp) {
                reject("QP allocation exceeded advertised maximum");
                goto done;
            }
        }
        if (allocated == 0 || (pass != 0 && allocated != first_count)) {
            reject("QP capacity was zero or failed to recover after release");
            goto done;
        }
        first_count = allocated;
        while (allocated != 0) {
            if (verbs_result(ibv_destroy_qp(qps[allocated - 1]), "release capacity-test QP") != 0)
                goto done;
            qps[--allocated] = NULL;
        }
    }
    m->allocated_qps = first_count;
    m->operations = (uint64_t)first_count * 2;
    result = barrier(fd);
done:
    while (allocated != 0)
        if (verbs_result(ibv_destroy_qp(qps[--allocated]), "cleanup capacity-test QP") != 0)
            result = -1;
    free(qps);
    return result;
}

static int concurrent_qps(const char *name, int fd, bool server, struct measurements *m) {
    struct resources all[4] = {0};
    struct endpoint peers[4] = {0};
    int result = -1;
    for (unsigned i = 0; i < 4; i++)
        if (initialize(&all[i], name, "write", server) != 0 ||
            exchange_endpoint(fd, &all[i], &peers[i]) != 0 || connect_qp(&all[i], &peers[i], false) != 0)
            goto done;
    for (unsigned round = 0; round < 8; round++) {
        for (unsigned i = 0; i < 4; i++) {
            memset(all[i].buffer, SENTINEL, CAPACITY);
            if (server) {
                if (receive_at(&all[i], round + 1, OFFSET, TRANSFER) != 0)
                    goto done;
            } else
                for (unsigned j = 0; j < TRANSFER; j++)
                    all[i].buffer[j] = pattern(j + i * 41 + round * 13);
        }
        if (barrier(fd) != 0)
            goto done;
        if (!server)
            for (unsigned i = 0; i < 4; i++)
                if (send_at(&all[i], &peers[i], IBV_WR_SEND, round + 1, 0, 0, TRANSFER, false) != 0)
                    goto done;
        for (unsigned i = 0; i < 4; i++) {
            if (expect_completion(&all[i], round + 1, IBV_WC_SUCCESS,
                                  server ? IBV_WC_RECV : IBV_WC_SEND, TRANSFER, m) != 0)
                goto done;
            for (unsigned j = 0; j < CAPACITY; j++) {
                unsigned offset = server ? OFFSET : 0;
                uint8_t expected = j >= offset && j < offset + TRANSFER ?
                    pattern(j - offset + i * 41 + round * 13) : SENTINEL;
                if (all[i].buffer[j] != expected) {
                    reject("Concurrent QPs crossed payloads or altered sentinel bytes");
                    goto done;
                }
            }
        }
        if (barrier(fd) != 0)
            goto done;
    }
    m->operations = 32;
    m->bytes = 32 * TRANSFER;
    result = 0;
done:
    for (unsigned i = 0; i < 4; i++)
        if (cleanup(&all[i]) != 0)
            result = -1;
    return result;
}

static int extended_main(int argc, char **argv);

static int cq_fault(struct resources *r, const struct endpoint *peer, int fd,
                    bool server, struct measurements *m) {
    unsigned posted = (unsigned)r->cq->cqe + 2;
    if (posted > 32)
        return reject("CQ overrun test exceeded its bounded queue profile");
    if (barrier(fd) != 0)
        return -1;
    if (!server) {
        r->buffer[0] = pattern(0);
        for (unsigned i = 0; i < posted; i++)
            if (send_at(r, peer, IBV_WR_RDMA_WRITE, i + 1, 0, 0, 1, false) != 0)
                return -1;
        uint64_t started, now;
        if (monotonic_ms(&started) != 0)
            return -1;
        bool seen = false;
        while (!seen) {
            if (monotonic_ms(&now) != 0)
                return -1;
            if (now - started >= 10000)
                return reject("CQ overrun did not produce IBV_EVENT_CQ_ERR within 10 seconds");
            struct pollfd descriptor = {.fd = r->context->async_fd, .events = POLLIN};
            int ready = poll(&descriptor, 1, (int)(10000 - (now - started)));
            if (ready < 0) {
                if (errno == EINTR)
                    continue;
                return problem("poll CQ error event");
            }
            if (ready == 0)
                continue;
            if ((descriptor.revents & POLLIN) == 0)
                return reject("Async event descriptor failed while awaiting CQ error");
            struct ibv_async_event event = {0};
            if (ibv_get_async_event(r->context, &event) != 0)
                return problem("get CQ error event");
            seen = event.event_type == IBV_EVENT_CQ_ERR && event.element.cq == r->cq;
            bool allowed = seen || event.event_type == IBV_EVENT_PORT_ACTIVE ||
                           event.event_type == IBV_EVENT_LID_CHANGE || event.event_type == IBV_EVENT_PKEY_CHANGE ||
                           event.event_type == IBV_EVENT_SM_CHANGE || event.event_type == IBV_EVENT_GID_CHANGE ||
                           event.event_type == IBV_EVENT_QP_FATAL;
            ibv_ack_async_event(&event);
            if (!allowed)
                return reject("Unexpected async event during CQ overrun");
        }
        if (check_state(r, IBV_QPS_ERR) != 0)
            return -1;
    }
    if (barrier(fd) != 0)
        return -1;
    for (unsigned i = 0; i < CAPACITY; i++)
        if (r->buffer[i] != (i == 0 ? pattern(0) : SENTINEL))
            return reject("CQ overrun altered bytes outside its one-byte target");
    m->operations = posted;
    m->bytes = 1;
    m->cq_capacity = (unsigned)r->cq->cqe;
    return barrier(fd);
}

struct peer_loss_counters {
    uint64_t rx, tx;
};

static int peer_loss_counter(struct resources *r, const char *field, uint64_t *value) {
    char path[256], data[64];
    const char *device = ibv_get_device_name(r->context->device);
    int length = snprintf(path, sizeof(path), "/sys/class/infiniband/%s/ports/1/counters/%s", device, field);
    if (length < 0 || (size_t)length >= sizeof(path))
        return reject("Peer-loss counter path exceeds its limit");
    int fd = open(path, O_RDONLY);
    if (fd < 0)
        return problem("open peer-loss port counter");
    ssize_t count;
    do {
        count = read(fd, data, sizeof(data) - 1);
    } while (count < 0 && errno == EINTR);
    int result = count < 0 ? problem("read peer-loss port counter") : 0;
    if (close(fd) != 0)
        result = problem("close peer-loss port counter");
    if (result != 0)
        return result;
    if (count == 0 || count == (ssize_t)sizeof(data) - 1 || data[0] < '0' || data[0] > '9')
        return reject("Peer-loss port counter is empty, oversized, or not unsigned decimal");
    data[count] = '\0';
    char *end = NULL;
    errno = 0;
    unsigned long long parsed = strtoull(data, &end, 10);
    if (errno != 0 || (*end != '\0' && (*end != '\n' || end[1] != '\0')))
        return reject("Peer-loss port counter has invalid numeric contents");
    *value = (uint64_t)parsed;
    return 0;
}

static int peer_loss_snapshot(struct resources *r, struct peer_loss_counters *value) {
    if (peer_loss_counter(r, "port_rcv_packets", &value->rx) != 0 ||
        peer_loss_counter(r, "port_xmit_packets", &value->tx) != 0)
        return -1;
    return 0;
}

static int peer_loss_pause(void) {
    struct timespec pause = {.tv_nsec = 10000000};
    while (nanosleep(&pause, &pause) != 0)
        if (errno != EINTR)
            return problem("wait for held peer-loss SEND");
    return 0;
}

static int peer_loss_empty_cq(struct resources *r) {
    struct ibv_wc wc = {0};
    int count = ibv_poll_cq(r->cq, 1, &wc);
    if (count < 0)
        return reject("Peer-loss CQ polling failed");
    if (count != 0) {
        fprintf(stderr, "Held peer-loss SEND has unexpected CQE id=%llu status=%u opcode=%u\n",
                (unsigned long long)wc.wr_id, wc.status, wc.opcode);
        return -1;
    }
    return 0;
}

static int peer_loss_payload(struct resources *r, unsigned sequence) {
    for (unsigned i = 0; i < CAPACITY; i++)
        if (r->buffer[i] != (i < 64 ? pattern(i + (size_t)sequence * 29) : SENTINEL))
            return reject("Peer-loss SEND altered payload or sentinel bytes");
    return 0;
}

// OpenSM is paused by the host for this dedicated cable. Counter reads use
// local firmware requests and do not add IB traffic. Require a quiet interval
// after SEND1 so its request/ACK cannot establish SEND2 readiness.
static int peer_loss_quiet(struct resources *r, struct peer_loss_counters *before) {
    uint64_t started, stable, now;
    if (monotonic_ms(&started) != 0 || peer_loss_snapshot(r, before) != 0)
        return -1;
    stable = started;
    for (;;) {
        struct peer_loss_counters current;
        if (peer_loss_empty_cq(r) != 0 || check_state(r, IBV_QPS_RTS) != 0 ||
            peer_loss_snapshot(r, &current) != 0 || monotonic_ms(&now) != 0)
            return -1;
        if (current.rx < before->rx || current.tx < before->tx)
            return reject("Peer-loss counters decreased before admission proof");
        if (current.rx != before->rx || current.tx != before->tx) {
            *before = current;
            stable = now;
        }
        if (now - stable >= 250)
            return 0;
        if (now - started >= 3000)
            return reject("Peer-loss counters did not become quiet with OpenSM paused");
        if (peer_loss_pause() != 0)
            return -1;
    }
}

static int peer_loss_roundtrip(struct resources *r, const struct peer_loss_counters *before,
                               struct peer_loss_counters *after) {
    uint64_t started, now;
    if (monotonic_ms(&started) != 0)
        return -1;
    for (;;) {
        if (peer_loss_empty_cq(r) != 0 || check_state(r, IBV_QPS_RTS) != 0 ||
            peer_loss_snapshot(r, after) != 0 || monotonic_ms(&now) != 0)
            return -1;
        if (after->rx < before->rx || after->tx < before->tx)
            return reject("Peer-loss counters decreased during admission proof");
        if (after->rx > before->rx && after->tx > before->tx)
            return 0;
        if (now - started >= 3000)
            return reject("Held peer-loss SEND did not produce a request/response roundtrip");
        if (peer_loss_pause() != 0)
            return -1;
    }
}

static int peer_loss_exchange(int fd, const struct peer_loss_counters *before,
                              const struct peer_loss_counters *after,
                              struct peer_loss_counters *peer_before, struct peer_loss_counters *peer_after) {
    uint64_t values[4] = {before->rx, before->tx, after->rx, after->tx};
    uint8_t local[32], remote[32];
    for (unsigned i = 0; i < 4; i++) {
        put32(local + i * 8, (uint32_t)(values[i] >> 32));
        put32(local + i * 8 + 4, (uint32_t)values[i]);
    }
    if (transfer_bytes(fd, local, sizeof(local), true) != 0 ||
        transfer_bytes(fd, remote, sizeof(remote), false) != 0)
        return -1;
    for (unsigned i = 0; i < 4; i++)
        values[i] = (uint64_t)get32(remote + i * 8) << 32 | get32(remote + i * 8 + 4);
    *peer_before = (struct peer_loss_counters){.rx = values[0], .tx = values[1]};
    *peer_after = (struct peer_loss_counters){.rx = values[2], .tx = values[3]};
    if (peer_after->rx <= peer_before->rx || peer_after->tx <= peer_before->tx)
        return reject("Peer did not prove the held SEND request/response roundtrip");
    return 0;
}

static int ready_file(struct resources *r, const struct endpoint *peer, bool server,
                       const struct peer_loss_counters *before, const struct peer_loss_counters *after,
                       const struct peer_loss_counters *peer_before, const struct peer_loss_counters *peer_after) {
    const char *path = getenv("IB_CONFORMANCE_READY_FILE");
    if (!path || path[0] != '/')
        return reject("peer-loss requires an absolute IB_CONFORMANCE_READY_FILE");
    int fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
    if (fd < 0)
        return problem("create peer-loss readiness file");
    char data[1536];
    int length = snprintf(data, sizeof(data),
                          "{\"readiness_version\":1,\"pid\":%ld,\"role\":\"%s\","
                          "\"completed\":1,\"completed_bytes\":64,\"pending_wr_id\":2,"
                          "\"pending_send_qpn\":%u,\"local_qpn\":%u,\"peer_qpn\":%u,"
                          "\"local_lid\":%u,\"peer_lid\":%u,\"qp_state\":\"RTS\",\"rnr_retry\":7,"
                          "\"receiver_rq_empty\":true,\"pending_evidence\":\"rnr-counter-roundtrip\","
                          "\"local_counters_before\":{\"rx_packets\":%llu,\"tx_packets\":%llu},"
                          "\"local_counters_after\":{\"rx_packets\":%llu,\"tx_packets\":%llu},"
                          "\"peer_counters_before\":{\"rx_packets\":%llu,\"tx_packets\":%llu},"
                          "\"peer_counters_after\":{\"rx_packets\":%llu,\"tx_packets\":%llu}}\n",
                          (long)getpid(), server ? "server" : "client", server ? peer->qpn : r->qp->qp_num,
                          r->qp->qp_num, peer->qpn, r->port.lid, peer->lid,
                          (unsigned long long)before->rx, (unsigned long long)before->tx,
                          (unsigned long long)after->rx, (unsigned long long)after->tx,
                          (unsigned long long)peer_before->rx, (unsigned long long)peer_before->tx,
                          (unsigned long long)peer_after->rx, (unsigned long long)peer_after->tx);
    int result = 0;
    if (length < 0 || (size_t)length >= sizeof(data))
        result = reject("peer-loss readiness record overflow");
    else if (write(fd, data, (size_t)length) != length || fsync(fd) != 0)
        result = problem("persist peer-loss readiness record");
    if (close(fd) != 0)
        result = problem("close peer-loss readiness file");
    return result;
}

static int control_absent(const char *path) {
    struct stat metadata;
    if (lstat(path, &metadata) == 0)
        return reject("Guard control path already exists; refusing stale state");
    return errno == ENOENT ? 0 : problem("inspect guard control path");
}

static int prepare_guard(struct resources *r, const char *ready, const char *release) {
    if (!ready || !*ready || !release || !*release || ready[0] != '/' || release[0] != '/' ||
        strcmp(ready, release) == 0)
        return reject("Guard control requires two distinct absolute file paths");
    if (control_absent(ready) != 0 || control_absent(release) != 0 ||
        check_state(r, IBV_QPS_INIT) != 0 || unchanged(r) != 0)
        return -1;
    int fd = open(ready, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
    if (fd < 0)
        return problem("create guard readiness file");
    char data[160];
    int length = snprintf(data, sizeof(data),
                          "{\"pid\":%ld,\"local_qpn\":%u,\"local_lid\":%u,\"guard_state\":\"INIT\"}\n",
                          (long)getpid(), r->qp->qp_num, r->port.lid);
    int result = 0;
    if (length < 0 || (size_t)length >= sizeof(data))
        result = reject("Guard readiness record overflow");
    else if (write(fd, data, (size_t)length) != length || fsync(fd) != 0)
        result = problem("persist guard readiness record");
    if (close(fd) != 0)
        result = problem("close guard readiness file");
    return result;
}

static int release_guard(struct resources *r, const char *release) {
    uint64_t started, now;
    if (monotonic_ms(&started) != 0)
        return -1;
    for (;;) {
        int fd = open(release, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
        if (fd >= 0) {
            struct stat metadata;
            int result = 0;
            if (fstat(fd, &metadata) != 0)
                result = problem("inspect guard release file");
            else if (!S_ISREG(metadata.st_mode) || metadata.st_uid != geteuid() || metadata.st_size != 0)
                result = reject("Guard release must be an owned, empty regular file");
            if (close(fd) != 0)
                result = problem("close guard release file");
            if (result != 0)
                return -1;
            if (check_state(r, IBV_QPS_INIT) != 0 || unchanged(r) != 0 || no_completion(r) != 0)
                return -1;
            return 0;
        }
        if (errno != ENOENT)
            return problem("open guard release file");
        if (monotonic_ms(&now) != 0)
            return -1;
        if (now - started >= 60000)
            return reject("Guard release was not supplied within 60 seconds");
        struct timespec pause = {.tv_nsec = 100000000};
        if (nanosleep(&pause, NULL) != 0 && errno != EINTR)
            return problem("wait for guard release");
    }
}

static int peer_loss(struct resources *r, const struct endpoint *peer, int fd,
                     bool server, struct measurements *m) {
    const unsigned length = 64;
    struct ibv_qp_attr attr = {0};
    struct ibv_qp_init_attr init = {0};
    if (verbs_result(ibv_query_qp(r->qp, &attr, IBV_QP_STATE | IBV_QP_RNR_RETRY, &init),
                     "verify held SEND QP configuration") != 0)
        return -1;
    if (attr.qp_state != IBV_QPS_RTS || attr.rnr_retry != 7)
        return reject("Held SEND requires RTS and unlimited RNR retries");
    if (server && receive_at(r, 1, 0, length) != 0)
        return -1;
    if (barrier(fd) != 0)
        return -1;
    if (!server) {
        for (unsigned i = 0; i < length; i++)
            r->buffer[i] = pattern(i + 29);
        if (send_at(r, peer, IBV_WR_SEND, 1, 0, 0, length, false) != 0)
            return -1;
    }
    if (expect_completion(r, 1, IBV_WC_SUCCESS, server ? IBV_WC_RECV : IBV_WC_SEND, length, m) != 0 ||
        peer_loss_payload(r, 1) != 0 || barrier(fd) != 0)
        return -1;
    m->operations = 1;
    m->bytes = length;

    struct peer_loss_counters before, after, peer_before, peer_after;
    if (peer_loss_quiet(r, &before) != 0 || barrier(fd) != 0)
        return -1;
    // No receive is replenished. SEND2 therefore remains accepted but pending
    // under RNR, rather than racing an idle gap in a stream of short SENDs.
    if (!server) {
        for (unsigned i = 0; i < length; i++)
            r->buffer[i] = pattern(i + 58);
        if (send_at(r, peer, IBV_WR_SEND, 2, 0, 0, length, false) != 0)
            return -1;
    }
    if (peer_loss_roundtrip(r, &before, &after) != 0 ||
        peer_loss_exchange(fd, &before, &after, &peer_before, &peer_after) != 0 ||
        peer_loss_empty_cq(r) != 0 || check_state(r, IBV_QPS_RTS) != 0 ||
        peer_loss_payload(r, server ? 1 : 2) != 0 ||
        ready_file(r, peer, server, &before, &after, &peer_before, &peer_after) != 0)
        return -1;

    uint64_t started, now;
    if (monotonic_ms(&started) != 0)
        return -1;
    for (;;) {
        struct ibv_wc wc = {0};
        int count = ibv_poll_cq(r->cq, 1, &wc);
        if (count < 0)
            return reject("Held peer-loss SEND CQ polling failed");
        if (count != 0) {
            if (server || wc.wr_id != 2 || wc.status != IBV_WC_RETRY_EXC_ERR) {
                fprintf(stderr, "Held peer-loss SEND ended with unexpected CQE id=%llu status=%u opcode=%u\n",
                        (unsigned long long)wc.wr_id, wc.status, wc.opcode);
                return -1;
            }
            if (peer_loss_payload(r, 2) != 0 || peer_loss_empty_cq(r) != 0)
                return -1;
            m->operations++;
            m->completions++;
            m->completion_status = wc.status;
            return 0;
        }
        if (monotonic_ms(&now) != 0 || peer_loss_payload(r, server ? 1 : 2) != 0)
            return -1;
        if (now - started >= 30000)
            return reject("Held peer-loss SEND was not interrupted within 30 seconds");
        // The client may observe ERROR just before its terminal CQE is visible;
        // the CQE above is the required failure evidence. The surviving server
        // must stay RTS until its VM is actually stopped.
        if (server && check_state(r, IBV_QPS_RTS) != 0)
            return -1;
        if (peer_loss_pause() != 0)
            return -1;
    }
}

static int extended_main(int argc, char **argv) {
    bool server = argc >= 2 && strcmp(argv[1], "server") == 0;
    if ((server && argc != 5) || (!server && (argc != 6 || strcmp(argv[1], "client") != 0)))
        return reject("Extended probe requires server DEVICE SCENARIO PORT or client DEVICE SCENARIO PORT IP");
    char *end = NULL;
    unsigned long port = strtoul(argv[4], &end, 10);
    if (!end || *end || port == 0 || port > 65535)
        return reject("Invalid extended probe TCP port");
    if (signal(SIGPIPE, SIG_IGN) == SIG_ERR)
        return problem("ignore SIGPIPE");
    const char *scenario = argv[3];
    bool isolation = strcmp(scenario, "fabric-isolation") == 0;
    bool retry = strcmp(scenario, "retry-exhaustion") == 0;
    bool reset = strcmp(scenario, "peer-qp-reset") == 0;
    bool cq = strcmp(scenario, "cq-overrun") == 0;
    const char *guard_ready = getenv("IB_CONFORMANCE_GUARD_READY_FILE");
    const char *guard_release = getenv("IB_CONFORMANCE_GUARD_RELEASE_FILE");
    bool controlled_guard = guard_ready || guard_release;
    if (controlled_guard && (!isolation || !server))
        return reject("Guard control files are only accepted by a fabric-isolation server");
    struct resources r = {0};
    struct endpoint peer = {0};
    struct measurements m = {0};
    int fd = -1, result = 1;
    uint32_t local_qpn = 0;
    uint16_t local_lid = 0;
    if (initialize(&r, argv[2], "write", server) != 0)
        goto done;
    if (cq) {
        if (verbs_result(ibv_destroy_qp(r.qp), "remove default CQ-test QP") != 0)
            goto done;
        r.qp = NULL;
        if (verbs_result(ibv_destroy_cq(r.cq), "remove default CQ-test CQ") != 0)
            goto done;
        r.cq = ibv_create_cq(r.context, 2, NULL, NULL, 0);
        if (!r.cq) {
            problem("create small CQ");
            goto done;
        }
        if (create_qp_sized(&r, false, 32, 1) != 0)
            goto done;
    } else if (strcmp(scenario, "boundary-sge") == 0 && replace_qp(&r, 4, 3) != 0)
        goto done;
    if (controlled_guard && prepare_guard(&r, guard_ready, guard_release) != 0)
        goto done;
    fd = open_connection(server, (unsigned)port, server ? NULL : argv[5], controlled_guard ? 60 : 15);
    if (fd < 0 || exchange_endpoint(fd, &r, &peer) != 0 ||
        (!((isolation || retry) && server) &&
         connect_qp_retry(&r, &peer, false, strcmp(scenario, "peer-loss") == 0 ? 7 : 2) != 0))
        goto done;
    local_qpn = r.qp->qp_num;
    local_lid = r.port.lid;
    int outcome;
    if (strcmp(scenario, "rnr-exhaustion") == 0 || strcmp(scenario, "retry-exhaustion") == 0 ||
        strcmp(scenario, "packet-loss") == 0 || isolation || reset)
        outcome = exhausted(&r, &peer, fd, server, scenario, &m);
    else if (strcmp(scenario, "qp-error-flush") == 0)
        outcome = flush_receives(&r, fd, &m);
    else if (strcmp(scenario, "rc-ordered") == 0)
        outcome = ordered_messages(&r, &peer, fd, server, &m);
    else if (strcmp(scenario, "boundary-sge") == 0)
        outcome = boundary_sges(&r, &peer, fd, server, &m);
    else if (strcmp(scenario, "read-segmented") == 0)
        outcome = segmented_read(&r, &peer, fd, server, &m);
    else if (strcmp(scenario, "concurrent-qps") == 0)
        outcome = concurrent_qps(argv[2], fd, server, &m);
    else if (strcmp(scenario, "qp-limits") == 0)
        outcome = qp_limits(&r, fd, &m);
    else if (cq)
        outcome = cq_fault(&r, &peer, fd, server, &m);
    else
        outcome = peer_loss(&r, &peer, fd, server, &m);
    if (outcome == 0 && (!controlled_guard || release_guard(&r, guard_release) == 0))
        result = 0;
done:
    if (fd >= 0 && close(fd) != 0) {
        problem("close extended coordination connection");
        result = 1;
    }
    if (cleanup(&r) != 0)
        result = 1;
    if (result == 0) {
        printf("{\"scenario\":\"%s\",\"role\":\"%s\",\"status\":\"passed\","
               "\"operations\":%llu,\"bytes\":%llu,\"completions\":%llu,\"completion_status\":%u",
               scenario, server ? "server" : "client", (unsigned long long)m.operations,
               (unsigned long long)m.bytes, (unsigned long long)m.completions, m.completion_status);
        if (isolation || retry || reset)
            printf(",\"guard_state\":\"%s\",\"local_qpn\":%u,\"peer_qpn\":%u,"
                   "\"local_lid\":%u,\"peer_lid\":%u,\"sentinel_unchanged\":true",
                   server ? (reset ? "RESET" : "INIT") : "not_applicable", local_qpn,
                   peer.qpn, local_lid, peer.lid);
        if (reset)
            printf(",\"warmup_completions\":1,\"post_reset_submission\":true,\"pre_send_state\":\"%s\"",
                   server ? "not_applicable" : "ERROR");
        if (cq)
            printf(",\"cq_capacity\":%u,\"async_event\":\"%s\"", m.cq_capacity,
                   server ? "not_applicable" : "CQ_ERR");
        if (strcmp(scenario, "qp-limits") == 0)
            printf(",\"allocated_qps\":%u,\"capacity_recovered\":true", m.allocated_qps);
        if (strcmp(scenario, "peer-loss") == 0)
            printf(",\"ready_after_completions\":1,\"pending_wr_id\":2,"
                   "\"pending_evidence\":\"rnr-counter-roundtrip\",\"pending_admitted\":true");
        puts("}");
    }
    return result;
}

int main(int argc, char **argv) {
    if (argc >= 4 && extended_scenario(argv[3]))
        return extended_main(argc, argv);
    const char *scenarios[] = {"write", "read", "ud", "bad-rkey", "bad-lkey",
                              "denied-write", "denied-read", "cross-pd", "bounds",
                              "stale-rkey", "ud-wrong-qkey", "ud-drop"};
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
    fd = open_connection(server, (unsigned)port, server ? NULL : argv[5], 15);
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
