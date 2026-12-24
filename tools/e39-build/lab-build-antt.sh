#!/usr/bin/env bash
# Builds AnTT's release binary (anthropics/rattle@3237c14, antt/) on the lab, in a tmpfs, so the lab's system is not
# changed. Run as root in a transient unit:
#   sudo systemd-run --unit=e39-build --collect -p MemoryMax=24G bash /tmp/lab-build-antt.sh
# Output: /mnt/e39build/out/{antt,BUILD-INFO.txt}; the tmpfs goes at reboot.
set -euo pipefail
root=/mnt/e39build; commit=3237c1496bb7566637d2bacf51c67d8c984d4e56
mkdir -p $root; mountpoint -q $root || mount -t tmpfs -o size=14G,mode=755 tmpfs $root
mkdir -p $root/out $root/tmp
export HOME=$root/home CARGO_HOME=$root/cargo RUSTUP_HOME=$root/rustup TMPDIR=$root/tmp PATH=$root/cargo/bin:/usr/bin:/bin
mkdir -p $HOME
command -v rustup >/dev/null || curl -sSf https://sh.rustup.rs | sh -s -- -y -q --profile minimal --default-toolchain none --no-modify-path
[ -d $root/src/.git ] || { git init -q $root/src; git -C $root/src fetch -q --depth 1 https://github.com/anthropics/rattle $commit; git -C $root/src checkout -q FETCH_HEAD; }
cd $root/src/antt
rustup toolchain install "$(sed -n 's/^channel = "\(.*\)"/\1/p' rust-toolchain.toml)" --profile minimal
cargo build --release --locked -p antt
install -m 755 target/release/antt $root/out/antt
{ git rev-parse HEAD; cargo --version; rustc --version; echo "cargo build --release --locked -p antt"; gcc --version | head -1; sha256sum $root/out/antt; ldd $root/out/antt; file $root/out/antt 2>/dev/null || true; } > $root/out/BUILD-INFO.txt
echo BUILD-DONE >> $root/out/BUILD-INFO.txt
