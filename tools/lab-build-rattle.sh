#!/usr/bin/env bash
# Builds the Rattle compiler (anthropics/rattle@3237c14, rattle/bootstrap.sh) on the lab, inside an Ubuntu 24.04.5
# chroot under ROOT, so the lab's own system is not changed. Run as root inside a memory-capped transient unit:
#
#   sudo systemd-run --unit=e34-build -p MemoryMax=28G -p MemorySwapMax=0 -p CPUAffinity=0-9 \
#        bash /var/lib/wattch/e34/lab-build-rattle.sh ROOT [tmpfs]
#
# ROOT is a mount point: with "tmpfs" a 22 GiB tmpfs is mounted there (RAM, gone at reboot); otherwise ROOT must
# already be a writable ext4 mount (the USB disk). CPUAffinity 0-9 makes nproc = 10, below the README's 12 cores /
# 32 GiB, since a tmpfs build shares the 31 GiB. Phases print "== PHASE <name> <epoch>" for the energy log.
set -euo pipefail
root=${1:?ROOT}; mode=${2:-disk}
phase() { echo "== PHASE $1 $(date +%s) $(date '+%F %T')"; }
BASE=ubuntu-base-24.04.5-base-amd64.tar.gz
BASE_SHA=e77b6f10c2590cef872b33ee9f635a0e3fd1f57fb074c0e52b5c7f56147a0c86
COMMIT=3237c1496bb7566637d2bacf51c67d8c984d4e56

phase setup
mkdir -p "$root"
if [ "$mode" = tmpfs ] && ! mountpoint -q "$root"; then mount -t tmpfs -o size=22G,mode=755 tmpfs "$root"; fi
c=$root/chroot
if [ ! -x "$c/usr/bin/apt-get" ]; then
  mkdir -p "$c"
  curl -sSfL -o "$root/$BASE" "https://cdimage.ubuntu.com/ubuntu-base/releases/24.04/release/$BASE"
  echo "$BASE_SHA  $root/$BASE" | sha256sum -c --quiet
  tar xzf "$root/$BASE" -C "$c"
  rm -f "$root/$BASE"
fi
for d in proc sys dev dev/pts; do mountpoint -q "$c/$d" || mount --bind "/$d" "$c/$d"; done
mkdir -p "$c/dev/shm"; mountpoint -q "$c/dev/shm" || mount -t tmpfs -o size=4G tmpfs "$c/dev/shm"
cp /etc/resolv.conf "$c/etc/resolv.conf" 2>/dev/null || cp -L /etc/resolv.conf "$c/etc/resolv.conf"
inroot() { chroot "$c" /usr/bin/env -i HOME=/root PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C "$@"; }
asb() { chroot --userspec=1000:1000 "$c" /usr/bin/env -i HOME=/home/b USER=b PATH=/home/b/.cargo/bin:/usr/local/bin:/usr/bin:/bin LC_ALL=C bash -lc "cd ~ && $*"; }

phase packages
inroot bash -c 'export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq --no-install-recommends \
  build-essential git curl ca-certificates python3 xz-utils zstd unzip pkg-config file >/dev/null'
inroot bash -c 'id b >/dev/null 2>&1 || useradd -m -u 1000 -s /bin/bash b'

phase rustup
asb 'command -v rustup >/dev/null || curl -sSf https://sh.rustup.rs | sh -s -- -y -q --profile minimal --default-toolchain none >/dev/null'

phase clone
asb "[ -d rattle-src/.git ] || git clone -q https://github.com/anthropics/rattle.git rattle-src; cd rattle-src && git checkout -q $COMMIT && git log --oneline -1"

phase toolchain
asb 'cd rattle-src/antt && rustup toolchain install && rustup target add x86_64-unknown-linux-musl && rustc --version && cargo --version'

phase bootstrap
asb 'cd rattle-src/rattle && nproc && free -g | head -2 && time ./bootstrap.sh'

phase done
asb 'cd rattle-src/rattle && ls -l build/rattle && sha256sum build/rattle && build/rattle --version 2>&1 | head -3 || true'
df -h "$root" | tail -1
