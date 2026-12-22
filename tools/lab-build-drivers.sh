#!/usr/bin/env bash
# After lab-build-rattle.sh: installs Bazelisk in the chroot and builds the four Rattle zlib benchmark drivers that
# E34 measures (faster / assembly, proved / `proved = False`), then checks that a clean rebuild works with the
# network down (E35 builds offline). Run as root in a transient unit:
#
#   sudo systemd-run --unit=e34-drivers -p MemoryMax=28G -p MemorySwapMax=0 bash /var/lib/wattch/e34/lab-build-drivers.sh /mnt/e34
#
# Output: /var/lib/wattch/e34/drivers/rattle-{faster,assembly}{,-unproved} and BUILD-INFO-rattle.txt.
set -euo pipefail
root=${1:?ROOT}; c=$root/chroot
out=/var/lib/wattch/e34/drivers
phase() { echo "== PHASE $1 $(date +%s) $(date '+%F %T')"; }
asb() { chroot --userspec=1000:1000 "$c" /usr/bin/env -i HOME=/home/b USER=b PATH=/home/b/.cargo/bin:/usr/local/bin:/usr/bin:/bin LC_ALL=C bash -c "cd ~/rattle-src/rattle && $*"; }
TARGET=//examples/zlib/benchmark/drivers/rattle:driver
FLAGS="--jobs=16 --local_resources=memory=14000 --color=no --curses=no --noshow_progress"
BUILD=examples/zlib/benchmark/drivers/rattle/BUILD.bazel
links() { for i in /sys/class/net/*; do n=${i##*/}; [ "$n" = lo ] || ip link set dev "$n" "$1"; done; }
trap 'links up' EXIT

phase bazelisk
if [ ! -x "$c/usr/local/bin/bazel" ]; then
  curl -sSfL -o /tmp/bazelisk https://github.com/bazelbuild/bazelisk/releases/download/v1.31.0/bazelisk-linux-amd64
  echo "37c6c243a5a0d2cb6a16a74012c108c47ae9eb5c0455251881e66e7f393a4ce1  /tmp/bazelisk" | sha256sum -c --quiet
  install -m 755 /tmp/bazelisk "$c/usr/local/bin/bazel"
fi
asb 'git status --porcelain --untracked-files=no; bazel --version; ls -l build/rattle'
mkdir -p "$out"

build() {  # VARIANT MODE NAME
  local variant=$1 mode=$2 name=$3
  asb "git checkout -- $BUILD"
  [ "$mode" = P ] || asb "sed -i 's/^    name = \"driver\",\$/    name = \"driver\",\n    proved = False,/' $BUILD && grep -c 'proved = False' $BUILD"
  phase "build-$name"
  local t0=$(date +%s)
  asb "bazel build $FLAGS --define=variant=$variant $TARGET"
  echo "built $name in $(( $(date +%s) - t0 )) s"
  # bazel-bin is a symlink that resolves only inside the chroot
  asb "mkdir -p ~/drivers-out && install -m 755 bazel-bin/examples/zlib/benchmark/drivers/rattle/driver ~/drivers-out/$name"
  install -m 755 "$c/home/b/drivers-out/$name" "$out/$name"
}
build faster P rattle-faster
build assembly P rattle-assembly
build faster U rattle-faster-unproved
build assembly U rattle-assembly-unproved
asb "git checkout -- $BUILD && git status --porcelain --untracked-files=no"

phase info
{ asb 'git rev-parse HEAD; sha256sum build/rattle; bazel --version'
  cd "$out" && sha256sum rattle-faster rattle-assembly rattle-faster-unproved rattle-assembly-unproved
  ls -l rattle-*; } | tee "$out/BUILD-INFO-rattle.txt"

phase offline-clean-rebuild
links down
t0=$(date +%s)
asb "bazel shutdown && bazel clean && bazel build $FLAGS --define=variant=faster $TARGET" && echo "offline clean rebuild OK in $(( $(date +%s) - t0 )) s" || echo "offline clean rebuild FAILED"
links up
asb 'sha256sum bazel-bin/examples/zlib/benchmark/drivers/rattle/driver'
phase done
