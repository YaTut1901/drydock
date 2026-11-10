# Guest image

Buildroot 2026.08 external tree for the aarch64 QEMU virt guest.

```sh
guest/build.sh
```

That downloads Buildroot, builds `drydock_aarch64_defconfig`, and writes:

- `images/guest.qcow2` — 128 MB root filesystem
- `images/Image` — kernel

The kernel patch `board/virt/0001-i2c-virtio-allow-qemu-6.2.patch` lets `i2c-virtio` probe on QEMU 6.2, whose vhost-user I2C device does not advertise the zero-length-request feature. The image boots with systemd. `drydock-bind.service` attaches `mpu6050` at I2C `0x68` and `airframe` at `0x69`. `drydock-logger.service` appends one line per second to `/var/log/drydock/sensors.log`. `drydock-log-mount.service` mounts virtiofs tag `drydock-log` on that directory when the guest has virtiofs.

Airframe registers are big-endian int16: rpm0..rpm3 at `0x00`, `0x02`, `0x04`, `0x06`, heading in centidegrees at `0x08`. The MPU-6050 register map is the one `inv-mpu6050` already uses. Shrinking the image is a later step.
