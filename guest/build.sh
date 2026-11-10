#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
version=2026.08
tree="$root/guest/buildroot"
out="$root/guest/build"

if [ ! -d "$tree" ]; then
    mkdir -p "$root/guest"
    curl -fsSL "https://buildroot.org/downloads/buildroot-${version}.tar.gz" | tar -xz -C "$root/guest"
    mv "$root/guest/buildroot-${version}" "$tree"
fi

make -C "$tree" O="$out" BR2_EXTERNAL="$root/guest/external" drydock_aarch64_defconfig
make -C "$out"

qemu-img convert -f raw -O qcow2 "$out/images/rootfs.ext2" "$root/images/guest.qcow2"
cp "$out/images/Image" "$root/images/Image"
echo "image: $root/images/guest.qcow2"
echo "kernel: $root/images/Image"
