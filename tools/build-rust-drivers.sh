#!/usr/bin/env bash
# Builds the zlib-rs and miniz_oxide drivers of Rattle's zlib benchmark (anthropics/rattle@3237c14,
# examples/zlib/benchmark/build.sh, Apache-2.0) for the lab's CPU (Rocket Lake), without the benchmark's PGO profile.
# Runs inside ubuntu:24.04 amd64:   docker run --rm --platform linux/amd64 -v "$PWD":/work -w /work ubuntu:24.04 tools/e34-build/build-rust-drivers.sh OUT
# Pins (sha256 from the benchmark's sources.txt): rustc 1.98.0, libz-rs-sys/zlib-rs 0.6.8, miniz_oxide 0.9.1, simd-adler32 0.3.10.
set -euo pipefail
out=$(realpath -m "${1:?out dir}"); here=$(dirname "$(realpath "$0")")
mkdir -p "$out" /tmp/b/crates /tmp/b/src && cd /tmp/b
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq && apt-get install -y -qq build-essential curl ca-certificates zlib1g-dev >/dev/null
curl -sSf https://sh.rustup.rs | sh -s -- -y -q --profile minimal --default-toolchain 1.98.0 >/dev/null
. "$HOME/.cargo/env"
fetch() {  # SHA NAME VERSION
  curl -sSfL -o "src/$2.crate" "https://static.crates.io/crates/$2/$2-$3.crate"
  echo "$1  src/$2.crate" | sha256sum -c --quiet
  tar xzf "src/$2.crate" -C src
}
fetch 434324ee61a8e4a05dd3fdf03d51c073ea7fdaf5a35b2ca33c4ca9f3f37def4a libz-rs-sys 0.6.8
fetch b268e58e7c693d7c271f93ffc4ba3b380412554231c85bf61ca7af91042a4112 zlib-rs 0.6.8
fetch b63fbc4a50860e98e7b2aa7804ded1db5cbc3aff9193adaff57a6931bf7c4b4c miniz_oxide 0.9.1
fetch 3a219298ac11a56ea9a6d2120044824d6f01aeb034955e7af7bc16858527deea simd-adler32 0.3.10
CPU=rocketlake
flags="-Copt-level=3 -Ctarget-cpu=$CPU -Ccodegen-units=1 -Cpanic=abort -Cllvm-args=-enable-dfa-jump-thread"
crate() { local name=$1 edition=$2 type=$3 file=$4; shift 4
  rustc --crate-name $name --edition $edition --crate-type $type $file $flags "$@" --cap-lints allow -L crates --out-dir crates; }
features() { printf -- '--cfg=feature="%s" ' "$@"; }
export CARGO_PKG_VERSION=0.6.8 CARGO_PKG_VERSION_MAJOR=0
crate zlib_rs 2021 rlib src/zlib-rs-0.6.8/src/lib.rs $(features std rust-allocator __internal-api avx512 vpclmulqdq)
crate libz_rs_sys 2021 staticlib src/libz-rs-sys-0.6.8/src/lib.rs -Clto --extern zlib_rs $(features std rust-allocator export-symbols)
crate simd_adler32 2018 rlib src/simd-adler32-0.3.10/src/lib.rs $(features std)
crate miniz_oxide 2021 rlib src/miniz_oxide-0.9.1/src/lib.rs --extern simd_adler32 $(features with-alloc simd simd-adler32)
crate miniz_driver 2021 staticlib "$here/drivers/miniz_oxide.rs" -Clto --extern miniz_oxide=crates/libminiz_oxide.rlib
link="gcc -std=gnu2x -O3 -march=$CPU -Wl,-z,now -I $here/drivers $here/drivers/main.c"
$link "$here/drivers/zlib.c" crates/liblibz_rs_sys.a -ldl -pthread -o "$out/zlib-rs"
$link crates/libminiz_driver.a -ldl -pthread -o "$out/miniz_oxide"
{ rustc --version; gcc --version | head -1; echo "target-cpu=$CPU, no PGO"; sha256sum "$out/zlib-rs" "$out/miniz_oxide"; } | tee "$out/BUILD-INFO.txt"
