#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail

repo=$(cd -- "$(dirname -- "$0")/.." && pwd)
upstream=${ERHAI_UPSTREAM:-"$(cd -- "$repo/.." && pwd)/onepluspad-2pro-mainline"}
export ERHAI_WORKSPACE=${ERHAI_WORKSPACE:-"$repo"}
export OUT_DIR=${OUT_DIR:-"$ERHAI_WORKSPACE/out/kernel"}
export ALLOW_UNPINNED_KERNEL=${ALLOW_UNPINNED_KERNEL:-1}

rust_root="$ERHAI_WORKSPACE/cache/tools/rust-toolchain"
[[ -d "$rust_root" ]] || rust_root="$repo/cache/tools/rust-toolchain"
if [[ -d "$rust_root" ]]; then
	export RUSTC=${RUSTC:-"$rust_root/bin/rustc"}
	export BINDGEN=${BINDGEN:-"$rust_root/bin/bindgen"}
	export LIBCLANG_PATH=${LIBCLANG_PATH:-"$rust_root/usr/lib/llvm-18/lib"}
	export RUST_LIB_SRC=${RUST_LIB_SRC:-"$rust_root/rust-src/library"}
	export BINDGEN_EXTRA_CLANG_ARGS=${BINDGEN_EXTRA_CLANG_ARGS:-"-I$rust_root/usr/lib/llvm-18/lib/clang/18/include -D__counted_by__(x)="}
	export LD_LIBRARY_PATH="$rust_root/usr/lib/llvm-18/lib:$rust_root/usr/lib/x86_64-linux-gnu:${LD_LIBRARY_PATH:-}"
	export PATH="$rust_root/bin:$PATH"
fi

pahole_root="$ERHAI_WORKSPACE/cache/tools/pahole"
[[ -d "$pahole_root" ]] || pahole_root="$repo/cache/tools/pahole"
if [[ -d "$pahole_root/usr/bin" ]]; then
	export LD_LIBRARY_PATH="$pahole_root/usr/lib:${LD_LIBRARY_PATH:-}"
	export PATH="$pahole_root/usr/bin:$PATH"
fi

exec "$upstream/tools/build-kernel.sh" "$@"
