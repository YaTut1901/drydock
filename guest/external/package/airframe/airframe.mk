AIRFRAME_VERSION = 1.0
AIRFRAME_SITE = $(BR2_EXTERNAL_DRYDOCK_PATH)/package/airframe/src
AIRFRAME_SITE_METHOD = local
AIRFRAME_LICENSE = GPL-2.0

$(eval $(kernel-module))
$(eval $(generic-package))
