/*
 * Constant vhost-user I2C backend for the drydock image.
 *
 * Serves an MPU-6050 at 7-bit address 0x68 (WHO_AM_I is 0x68) and an
 * airframe device at 0x69. A datagram socket receives register updates
 * from the host bridge. QEMU's vhost-user-i2c-pci is the master.
 */

#include <endian.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include <glib.h>

#include "libvhost-user-glib.h"

#define VIRTIO_I2C_F_ZERO_LENGTH_REQUEST 0
#define VIRTIO_I2C_FLAGS_M_RD (1u << 1)
#define VIRTIO_I2C_MSG_OK 0
#define VIRTIO_I2C_MSG_ERR 1

#define MPU_ADDR 0x68
#define AIRFRAME_ADDR 0x69
#define MPU_WHO_AM_I 0x75
#define MPU_WHO_AM_I_VALUE 0x68

struct slave {
	uint8_t regs[256];
	uint8_t ptr;
};

static struct slave mpu_slave;
static struct slave airframe_slave;

static void panic_cb(VuDev *dev, const char *msg)
{
	(void)dev;
	fprintf(stderr, "i2c-backend: %s\n", msg);
	exit(1);
}

static uint64_t get_features(VuDev *dev)
{
	(void)dev;
	return 1ULL << VIRTIO_I2C_F_ZERO_LENGTH_REQUEST;
}

static size_t iov_size(const struct iovec *iov, unsigned int n)
{
	size_t total = 0;
	unsigned int i;

	for (i = 0; i < n; i++)
		total += iov[i].iov_len;
	return total;
}

static size_t iov_read(const struct iovec *iov, unsigned int n, void *dst, size_t len)
{
	uint8_t *out = dst;
	size_t done = 0;
	unsigned int i;

	for (i = 0; i < n && done < len; i++) {
		size_t chunk = iov[i].iov_len;

		if (chunk > len - done)
			chunk = len - done;
		memcpy(out + done, iov[i].iov_base, chunk);
		done += chunk;
	}
	return done;
}

static void write_status(const struct iovec *iov, unsigned int n, uint8_t status)
{
	int i;

	for (i = (int)n - 1; i >= 0; i--) {
		if (iov[i].iov_len == 0)
			continue;
		((uint8_t *)iov[i].iov_base)[iov[i].iov_len - 1] = status;
		return;
	}
}

static size_t write_read_data(const struct iovec *iov, unsigned int n,
			      const uint8_t *src, size_t len)
{
	size_t total = iov_size(iov, n);
	size_t payload;
	size_t done = 0;
	size_t seen = 0;
	unsigned int i;

	if (total == 0)
		return 0;
	payload = total - 1;
	if (len > payload)
		len = payload;
	for (i = 0; i < n && done < len; i++) {
		size_t usable = iov[i].iov_len;

		if (seen + iov[i].iov_len == total) {
			if (usable == 0)
				break;
			usable--;
		}
		if (usable > len - done)
			usable = len - done;
		memcpy(iov[i].iov_base, src + done, usable);
		done += usable;
		seen += iov[i].iov_len;
	}
	return done;
}

static struct slave *slave_for(uint8_t addr)
{
	if (addr == MPU_ADDR)
		return &mpu_slave;
	if (addr == AIRFRAME_ADDR)
		return &airframe_slave;
	return NULL;
}

static uint8_t transfer(uint8_t addr, int is_read, const uint8_t *out, size_t out_len,
			uint8_t *in, size_t in_len)
{
	struct slave *slave = slave_for(addr);
	size_t i;

	if (!slave)
		return VIRTIO_I2C_MSG_ERR;
	if (is_read) {
		for (i = 0; i < in_len; i++) {
			in[i] = slave->regs[slave->ptr];
			slave->ptr++;
		}
		return VIRTIO_I2C_MSG_OK;
	}
	if (out_len == 0)
		return VIRTIO_I2C_MSG_OK;
	slave->ptr = out[0];
	for (i = 1; i < out_len; i++) {
		slave->regs[slave->ptr] = out[i];
		slave->ptr++;
	}
	return VIRTIO_I2C_MSG_OK;
}

static void handle_queue(VuDev *dev, int qidx)
{
	VuVirtq *vq = vu_get_queue(dev, qidx);
	VuVirtqElement *elem;

	while ((elem = vu_queue_pop(dev, vq, sizeof(*elem))) != NULL) {
		uint8_t header[8];
		uint8_t out_buf[256];
		uint8_t in_buf[256];
		size_t out_total;
		size_t in_total;
		size_t out_len = 0;
		size_t in_len;
		uint16_t addr;
		uint32_t flags;
		int is_read;
		uint8_t status;

		if (iov_read(elem->out_sg, elem->out_num, header, sizeof(header)) < sizeof(header)) {
			write_status(elem->in_sg, elem->in_num, VIRTIO_I2C_MSG_ERR);
			vu_queue_push(dev, vq, elem, 1);
			free(elem);
			continue;
		}
		addr = le16toh(*(uint16_t *)header) >> 1;
		flags = le32toh(*(uint32_t *)(header + 4));
		is_read = (flags & VIRTIO_I2C_FLAGS_M_RD) != 0;
		out_total = iov_size(elem->out_sg, elem->out_num);
		if (out_total > sizeof(header)) {
			out_len = iov_read(elem->out_sg, elem->out_num, out_buf, sizeof(out_buf));
			if (out_len >= sizeof(header)) {
				memmove(out_buf, out_buf + sizeof(header), out_len - sizeof(header));
				out_len -= sizeof(header);
			} else {
				out_len = 0;
			}
		}
		in_total = iov_size(elem->in_sg, elem->in_num);
		in_len = in_total == 0 ? 0 : in_total - 1;
		if (in_len > sizeof(in_buf))
			in_len = sizeof(in_buf);
		status = transfer((uint8_t)addr, is_read, out_buf, out_len, in_buf, in_len);
		if (is_read && status == VIRTIO_I2C_MSG_OK)
			write_read_data(elem->in_sg, elem->in_num, in_buf, in_len);
		write_status(elem->in_sg, elem->in_num, status);
		vu_queue_push(dev, vq, elem, (unsigned int)(in_total == 0 ? 1 : in_total));
		free(elem);
	}
	vu_queue_notify(dev, vq);
}

static void queue_set_started(VuDev *dev, int qidx, bool started)
{
	VuVirtq *vq = vu_get_queue(dev, qidx);

	vu_set_queue_handler(dev, vq, started ? handle_queue : NULL);
}

static const VuDevIface iface = {
	.get_features = get_features,
	.queue_set_started = queue_set_started,
};

#define CTRL_MAX 16

static gboolean on_control(GIOChannel *source, GIOCondition condition, gpointer data)
{
	uint8_t buf[3 + CTRL_MAX];
	ssize_t got;
	struct slave *slave;
	uint8_t addr;
	uint8_t reg;
	uint8_t len;
	uint8_t i;

	(void)condition;
	(void)data;
	got = recv(g_io_channel_unix_get_fd(source), buf, sizeof(buf), 0);
	if (got < 3)
		return TRUE;
	addr = buf[0];
	reg = buf[1];
	len = buf[2];
	if (len == 0 || len > CTRL_MAX || got < (ssize_t)(3 + len))
		return TRUE;
	slave = slave_for(addr);
	if (!slave)
		return TRUE;
	for (i = 0; i < len; i++) {
		uint8_t at = (uint8_t)(reg + i);

		if (addr == MPU_ADDR && at == MPU_WHO_AM_I)
			continue;
		slave->regs[at] = buf[3 + i];
	}
	return TRUE;
}

static int control_socket(const char *path)
{
	struct sockaddr_un addr;
	int fd;

	fd = socket(AF_UNIX, SOCK_DGRAM, 0);
	if (fd < 0)
		return -1;
	memset(&addr, 0, sizeof(addr));
	addr.sun_family = AF_UNIX;
	if (strlen(path) >= sizeof(addr.sun_path)) {
		errno = ENAMETOOLONG;
		close(fd);
		return -1;
	}
	memcpy(addr.sun_path, path, strlen(path) + 1);
	unlink(path);
	if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
		close(fd);
		return -1;
	}
	return fd;
}

static int listen_on(const char *path)
{
	struct sockaddr_un addr;
	int fd;

	fd = socket(AF_UNIX, SOCK_STREAM, 0);
	if (fd < 0)
		return -1;
	memset(&addr, 0, sizeof(addr));
	addr.sun_family = AF_UNIX;
	if (strlen(path) >= sizeof(addr.sun_path)) {
		errno = ENAMETOOLONG;
		close(fd);
		return -1;
	}
	memcpy(addr.sun_path, path, strlen(path) + 1);
	unlink(path);
	if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0 || listen(fd, 1) < 0) {
		close(fd);
		return -1;
	}
	return fd;
}

int main(int argc, char **argv)
{
	VugDev dev;
	GMainLoop *loop;
	GIOChannel *ctrl_channel = NULL;
	int listen_fd;
	int ctrl_fd = -1;
	int conn;

	if (argc != 2 && argc != 3) {
		fprintf(stderr, "usage: i2c-backend I2C_SOCKET [CONTROL_SOCKET]\n");
		return 2;
	}
	mpu_slave.regs[MPU_WHO_AM_I] = MPU_WHO_AM_I_VALUE;
	listen_fd = listen_on(argv[1]);
	if (listen_fd < 0) {
		perror(argv[1]);
		return 1;
	}
	if (argc == 3) {
		ctrl_fd = control_socket(argv[2]);
		if (ctrl_fd < 0) {
			perror(argv[2]);
			return 1;
		}
	}
	fprintf(stderr, "i2c-backend: listening on %s\n", argv[1]);
	fflush(stderr);
	conn = accept(listen_fd, NULL, NULL);
	if (conn < 0) {
		perror("accept");
		return 1;
	}
	close(listen_fd);
	loop = g_main_loop_new(NULL, FALSE);
	if (!vug_init(&dev, 1, conn, panic_cb, &iface)) {
		fprintf(stderr, "i2c-backend: vhost-user init failed\n");
		return 1;
	}
	if (ctrl_fd >= 0) {
		ctrl_channel = g_io_channel_unix_new(ctrl_fd);
		g_io_channel_set_encoding(ctrl_channel, NULL, NULL);
		g_io_channel_set_buffered(ctrl_channel, FALSE);
		g_io_add_watch(ctrl_channel, G_IO_IN, on_control, NULL);
	}
	g_main_loop_run(loop);
	return 0;
}
