"""真机车道固定输入单点（引擎官方发布 zip + GUT addon 稀疏子树）。

引擎：Godot 官方发布 zip，SHA512 与 .github/workflows/ci-realmachine.yml
的 GODOT_SHA512 逐字相同；Bazel http_archive 的 integrity 按 SRI 规范用
sha512 的 base64 表达（本文件纯 Starlark hex→base64 转换，不引入外部值）。
GUT：KOL 仓固定提交上的 addons/gut 子树（sparse_checkout_patterns 只检出
该路径，不设 strip_prefix，保留真实 addons/gut/... 目录树）。
"""

load("@bazel_tools//tools/build_defs/repo:http.bzl", "http_archive")
load("@bazel_tools//tools/build_defs/repo:git.bzl", "git_repository")

GODOT_VERSION = "4.6.2"
GODOT_SHA512 = "b6e4d5a716085e9649905be2afe77f723f97853544fb33392ce3d32594c730a95d9eb4d1042ed51508904c9e1d996bd36b7c7a2bf4f93f5b1885e98d81b792e7"

GUT_KOL_COMMIT = "869fee92372282f55f9aa416376d4c70da16e9b1"

_B64_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
_HEX_DIGITS = "0123456789abcdef"


def _hex_to_bytes(hexstr):
    out = []
    n = len(hexstr)
    if n % 2 != 0:
        fail("hex string must have even length")
    for i in range(0, n, 2):
        hi = _HEX_DIGITS.find(hexstr[i])
        lo = _HEX_DIGITS.find(hexstr[i + 1])
        if hi < 0 or lo < 0:
            fail("invalid hex digit in " + hexstr)
        out.append(hi * 16 + lo)
    return out


def _base64_encode(data):
    out = []
    n = len(data)
    for i in range(0, n, 3):
        rem = n - i
        b0 = data[i]
        b1 = data[i + 1] if rem > 1 else 0
        b2 = data[i + 2] if rem > 2 else 0
        out.append(_B64_ALPHABET[b0 >> 2])
        out.append(_B64_ALPHABET[((b0 & 3) << 4) | (b1 >> 4)])
        out.append(_B64_ALPHABET[((b1 & 15) << 2) | (b2 >> 6)] if rem > 1 else "=")
        out.append(_B64_ALPHABET[b2 & 63] if rem > 2 else "=")
    return "".join(out)


def godot_integrity(sha512_hex):
    """hex sha512 -> SRI 串（sha512-<base64>）。"""
    return "sha512-" + _base64_encode(_hex_to_bytes(sha512_hex))


def _real_inputs_impl(module_ctx):
    ver = GODOT_VERSION
    http_archive(
        name = "godot_engine",
        url = "https://github.com/godotengine/godot/releases/download/" + ver + "-stable/Godot_v" + ver + "-stable_linux.x86_64.zip",
        integrity = godot_integrity(GODOT_SHA512),
        build_file_content = """filegroup(
    name = "godot",
    srcs = ["Godot_v%s-stable_linux.x86_64"],
    visibility = ["//visibility:public"],
)
""" % ver,
    )
    git_repository(
        name = "gut",
        remote = "https://github.com/Popkit-Games/KingOfLikes-Godot.git",
        commit = GUT_KOL_COMMIT,
        init_submodules = False,
        sparse_checkout_patterns = ["addons/gut/"],
        build_file_content = """filegroup(
    name = "gut",
    srcs = glob(["addons/gut/**"]),
    visibility = ["//visibility:public"],
)

filegroup(
    name = "gut_cmdln",
    srcs = ["addons/gut/gut_cmdln.gd"],
    visibility = ["//visibility:public"],
)
""",
    )
    return module_ctx.extension_metadata(reproducible = True)


real_inputs = module_extension(
    implementation = _real_inputs_impl,
)
