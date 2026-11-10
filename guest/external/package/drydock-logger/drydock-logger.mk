DRYDOCK_LOGGER_VERSION = 1.0
DRYDOCK_LOGGER_SITE = $(BR2_EXTERNAL_DRYDOCK_PATH)/package/drydock-logger/src
DRYDOCK_LOGGER_SITE_METHOD = local
DRYDOCK_LOGGER_LICENSE = MIT

define DRYDOCK_LOGGER_BUILD_CMDS
	$(TARGET_CC) $(TARGET_CFLAGS) -o $(@D)/drydock-logger $(@D)/logger.c
endef

define DRYDOCK_LOGGER_INSTALL_TARGET_CMDS
	$(INSTALL) -D -m 0755 $(@D)/drydock-logger \
		$(TARGET_DIR)/usr/bin/drydock-logger
	$(INSTALL) -D -m 0755 $(@D)/bind-i2c \
		$(TARGET_DIR)/usr/lib/drydock/bind-i2c
	$(INSTALL) -D -m 0644 $(@D)/drydock-bind.service \
		$(TARGET_DIR)/usr/lib/systemd/system/drydock-bind.service
	$(INSTALL) -D -m 0644 $(@D)/drydock-log-mount.service \
		$(TARGET_DIR)/usr/lib/systemd/system/drydock-log-mount.service
	$(INSTALL) -D -m 0644 $(@D)/drydock-logger.service \
		$(TARGET_DIR)/usr/lib/systemd/system/drydock-logger.service
	$(INSTALL) -D -m 0644 $(@D)/99-drydock.rules \
		$(TARGET_DIR)/usr/lib/udev/rules.d/99-drydock.rules
endef

$(eval $(generic-package))
