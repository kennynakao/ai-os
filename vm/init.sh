#!/bin/busybox sh
# Early userspace runs only in the Linux guest, before the persistent root switch.
export PATH=/sbin:/usr/sbin:/bin:/usr/bin
/bin/busybox --install -s
fail() {
    echo "[AI OS] boot stopped: $*" >/dev/console
    sync
    while :; do sleep 60; done
}
mkdir -p /sys /dev /proc /sysroot /modules
mount -t devtmpfs devtmpfs /dev 2>/dev/null || :
mount -t sysfs sysfs /sys
mount -t proc proc /proc
echo "[AI OS] Alpine Linux starting"
for module in virtio_pci virtio_mmio virtio_blk ext4 squashfs; do
    modprobe "$module" 2>/dev/null || :
done
# Disk ordering is not stable when a browser disk is also attached.
root=
modules=
for n in $(seq 1 16); do
    for disk in /sys/block/vd*; do
        [ -r "$disk/serial" ] || continue
        device="/dev/${disk##*/}"
        [ -b "$device" ] || continue
        case "$(cat "$disk/serial")" in
            AIOS-system) root="$device" ;;
            AIOS-modules) modules="$device" ;;
        esac
    done
    [ -n "$root" ] && [ -n "$modules" ] && break
    sleep 1
done
[ -n "$root" ] && [ -n "$modules" ] || fail "Missing system or modules disk"
mount -t ext4 -o rw,noatime "$root" /sysroot || fail "Cannot mount AI OS disk"
mount -t squashfs -o ro "$modules" /modules || fail "Cannot mount kernel modules"
mkdir -p /sysroot/proc /sysroot/sys /sysroot/dev /sysroot/run /sysroot/.modloop
if [ ! -e /sysroot/etc/aios-installed ]; then
    echo "[AI OS] Preparing first boot"
    [ -f /media/pkgs/packages.txt ] || fail "Rebuild with --bootstrap on first use"
    mkdir -p /sysroot/etc/apk/keys /sysroot/media/pkgs
    cp /media/pkgs/keys/* /sysroot/etc/apk/keys/
    mount --bind /media/pkgs /sysroot/media/pkgs || fail "package cache mount"
    mount --bind /dev /sysroot/dev
    mount --bind /proc /sysroot/proc
    mount --bind /sys /sysroot/sys
    printf '/media/pkgs/main\n/media/pkgs/community\n' >/sysroot/etc/apk/repositories
    apk add --no-network --no-cache --root /sysroot --initdb $(cat /media/pkgs/packages.txt) || fail "Package installation"
    umount /sysroot/media/pkgs
    umount /sysroot/dev
    umount /sysroot/proc
    umount /sysroot/sys
    printf 'https://dl-cdn.alpinelinux.org/alpine/v3.23/main\nhttps://dl-cdn.alpinelinux.org/alpine/v3.23/community\n' >/sysroot/etc/apk/repositories
    touch /sysroot/etc/aios-installed
fi
echo '[AI OS] Starting desktop'
cp -a /aios/. /sysroot/ || fail "OS overlay copy"
mkdir -p /sysroot/lib
if [ ! -e /sysroot/lib/modules ]; then ln -sfn /.modloop/modules /sysroot/lib/modules; fi
mount -o move /modules /sysroot/.modloop
mount -o move /dev /sysroot/dev
mount -o move /proc /sysroot/proc
mount -o move /sys /sysroot/sys
sync
exec /bin/busybox switch_root /sysroot /sbin/init
