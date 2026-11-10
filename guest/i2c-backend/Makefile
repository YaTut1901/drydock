CC := /usr/bin/gcc
CFLAGS := -std=gnu11 -D_GNU_SOURCE -Wall -Wextra -O2 -Ithird_party $(shell pkg-config --cflags glib-2.0)
LDFLAGS := -B/usr/bin
LDLIBS := $(shell pkg-config --libs glib-2.0)

i2c-backend: i2c-backend.c third_party/libvhost-user.c third_party/libvhost-user-glib.c
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ $^ $(LDLIBS) -pthread

.PHONY: clean
clean:
	rm -f i2c-backend
