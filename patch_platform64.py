#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
《战舰世界》macOS 平台校验绕过工具

背景
----
游戏主程序 bin/<build>/bin64/WorldOfWarships64.exe 会调用 platform64.dll 导出的
    int getHostVersionFromWine(char** sysname, char** release);
向 Wine 询问宿主系统名。当 sysname 里包含 "darwin" 时，游戏判定为 macOS，
弹出 "unsupported operating system: macOS support has been discontinued" 并退出。

做法
----
把 platform64.dll 中 getHostVersionFromWine 的入口改成跳转到一小段自定义代码，
让它固定写出：
    *sysname = "Linux"
    *release = NULL
    return 1
这样游戏会把它当成“Linux 上的 Wine”（这是被允许的环境），不再命中 darwin 分支。
getWineVersion 保持原样，Wine 相关的其他逻辑不受影响。

用法
----
    python3 patch_platform64.py             # 给当前目录下所有 platform64.dll 打补丁
    python3 patch_platform64.py --check     # 查看每个文件是否已打补丁
    python3 patch_platform64.py --restore   # 用 *.orig 备份还原
    python3 patch_platform64.py 路径...     # 只处理指定文件

首次打补丁时会把原文件备份为同目录下的 platform64.dll.orig。
如果游戏更新后校验恢复，重新运行本脚本即可（脚本永远从 .orig 生成补丁版）。
"""
from __future__ import annotations

import argparse
import os
import shutil
import struct
import sys

FUNC_NAME = "getHostVersionFromWine"
STUB_LEN = 18
LINUX = b"Linux\x00"
ORIG_SUFFIX = ".orig"

# 原始 getHostVersionFromWine 的前 5 个字节：
#   48 89 5c 24 08   mov qword ptr [rsp+8], rbx
ORIGINAL_PROLOGUE = bytes.fromhex("48895c2408")


class PatchError(Exception):
    pass


def parse_pe(data: bytes) -> dict:
    if data[:2] != b"MZ":
        raise PatchError("不是 PE 文件")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe : pe + 4] != b"PE\x00\x00":
        raise PatchError("PE 头无效")
    nsec = struct.unpack_from("<H", data, pe + 6)[0]
    opt_size = struct.unpack_from("<H", data, pe + 20)[0]
    opt = pe + 24
    magic = struct.unpack_from("<H", data, opt)[0]
    if magic != 0x20B:  # PE32+
        raise PatchError("只支持 64 位 PE (PE32+)")
    ib = struct.unpack_from("<Q", data, opt + 24)[0]
    exp_rva, _ = struct.unpack_from("<II", data, opt + 112)  # DataDirectory[0]
    sec_off = opt + opt_size
    sections = []
    for i in range(nsec):
        o = sec_off + i * 40
        name = data[o : o + 8].split(b"\x00", 1)[0].decode("latin1")
        vsize, vaddr, rsize, raddr = struct.unpack_from("<IIII", data, o + 8)
        sections.append(
            {"name": name, "va": vaddr, "vs": vsize, "ra": raddr, "rs": rsize}
        )
    return {"ib": ib, "sections": sections, "export_rva": exp_rva}


def rva_to_off(pe: dict, rva: int) -> int:
    for s in pe["sections"]:
        size = max(s["vs"], s["rs"])
        if s["va"] <= rva < s["va"] + size:
            return s["ra"] + (rva - s["va"])
    raise PatchError(f"RVA 0x{rva:x} 不在任何节内")


def find_export(data: bytes, pe: dict, name: str) -> int:
    eo = rva_to_off(pe, pe["export_rva"])
    num_names = struct.unpack_from("<I", data, eo + 24)[0]
    addr_funcs, addr_names, addr_ords = struct.unpack_from("<III", data, eo + 28)
    names_off = rva_to_off(pe, addr_names)
    ords_off = rva_to_off(pe, addr_ords)
    funcs_off = rva_to_off(pe, addr_funcs)
    for i in range(num_names):
        nr = struct.unpack_from("<I", data, names_off + i * 4)[0]
        off = rva_to_off(pe, nr)
        if data[off : off + len(name) + 1] == name.encode("ascii") + b"\x00":
            ordi = struct.unpack_from("<H", data, ords_off + i * 2)[0]
            return struct.unpack_from("<I", data, funcs_off + ordi * 4)[0]
    raise PatchError(f"导出表中找不到 {name}")


def find_cc_runs(data: bytes, pe: dict, min_len: int = 6) -> list[tuple[int, int]]:
    text = next((s for s in pe["sections"] if s["name"] == ".text"), None)
    if text is None:
        raise PatchError("找不到 .text 节")
    raw = data[text["ra"] : text["ra"] + text["rs"]]
    runs = []
    i = 0
    while i < len(raw):
        if raw[i] == 0xCC:
            j = i
            while j < len(raw) and raw[j] == 0xCC:
                j += 1
            if j - i >= min_len:
                runs.append((text["va"] + i, j - i))
            i = j
        else:
            i += 1
    return runs


def build_patched(data: bytes) -> tuple[bytes, dict]:
    pe = parse_pe(data)
    func_rva = find_export(data, pe, FUNC_NAME)
    func_off = rva_to_off(pe, func_rva)
    if data[func_off : func_off + 5] != ORIGINAL_PROLOGUE:
        raise PatchError(
            f"getHostVersionFromWine 入口字节与预期不符（0x{func_rva:x}），"
            "该文件可能已不是原始版本"
        )

    runs = find_cc_runs(data, pe, min_len=6)
    stub_candidates = [r for r in runs if r[1] >= STUB_LEN]
    if not stub_candidates:
        raise PatchError("找不到足够大的代码空隙（0xCC 填充）放置 stub")
    # 取最大的空隙放 stub
    stub_rva, stub_size = max(stub_candidates, key=lambda r: r[1])

    # 再找一个不同的空隙放 "Linux" 字符串
    string_candidates = sorted(
        (r for r in runs if r[0] != stub_rva and r[1] >= len(LINUX)),
        key=lambda r: r[1],
        reverse=True,
    )
    if not string_candidates:
        raise PatchError("找不到空隙放置字符串常量")
    str_rva, str_size = string_candidates[0]

    stub_off = rva_to_off(pe, stub_rva)
    str_off = rva_to_off(pe, str_rva)
    if data[stub_off : stub_off + STUB_LEN] != b"\xcc" * STUB_LEN:
        raise PatchError("stub 位置不是预期的 0xCC 填充")
    if data[str_off : str_off + len(LINUX)] != b"\xcc" * len(LINUX):
        raise PatchError("字符串位置不是预期的 0xCC 填充")

    # 构造 stub:
    #   lea rax, [rip + "Linux"]
    #   mov [rcx], rax        ; *sysname = "Linux"
    #   xor eax, eax
    #   mov [rdx], rax        ; *release = NULL
    #   mov al, 1
    #   ret                   ; return 1
    disp = str_rva - (stub_rva + 7)
    stub = (
        b"\x48\x8d\x05"
        + struct.pack("<i", disp)
        + b"\x48\x89\x01"
        + b"\x31\xc0"
        + b"\x48\x89\x02"
        + b"\xb0\x01"
        + b"\xc3"
    )
    assert len(stub) == STUB_LEN

    # 入口处 jmp stub
    jmp = b"\xe9" + struct.pack("<i", stub_rva - (func_rva + 5))

    patched = bytearray(data)
    patched[func_off : func_off + 5] = jmp
    patched[stub_off : stub_off + STUB_LEN] = stub
    patched[str_off : str_off + len(LINUX)] = LINUX

    info = {
        "func_rva": func_rva,
        "stub_rva": stub_rva,
        "string_rva": str_rva,
    }
    return bytes(patched), info


def discover_targets(base: str) -> list[str]:
    out = []
    for dirpath, _dirnames, filenames in os.walk(base):
        if "platform64.dll" in filenames:
            out.append(os.path.join(dirpath, "platform64.dll"))
    return sorted(out)


def status(path: str) -> str:
    orig = path + ORIG_SUFFIX
    if not os.path.exists(orig):
        return "未打补丁（无 .orig 备份）"
    with open(path, "rb") as f:
        cur = f.read()
    with open(orig, "rb") as f:
        base = f.read()
    if cur == base:
        return "原始文件"
    try:
        data_expected, _ = build_patched(base)
        if cur == data_expected:
            return "已打补丁"
        return "已修改（但不是本脚本的补丁）"
    except PatchError:
        return "已修改"


def patch_one(path: str) -> bool:
    orig = path + ORIG_SUFFIX
    if not os.path.exists(orig):
        with open(path, "rb") as f:
            data = f.read()
        pe = parse_pe(data)
        func_off = rva_to_off(pe, find_export(data, pe, FUNC_NAME))
        if data[func_off : func_off + 5] != ORIGINAL_PROLOGUE:
            raise PatchError(
                f"{path}: 文件已被修改且没有 .orig 备份，请先用原始文件还原"
            )
        shutil.copy2(path, orig)
        print(f"已备份: {path} -> {orig}")
    with open(orig, "rb") as f:
        original = f.read()
    patched, info = build_patched(original)
    with open(path, "wb") as f:
        f.write(patched)
    print(
        f"已打补丁: {path}\n"
        f"  getHostVersionFromWine @ RVA 0x{info['func_rva']:x} -> stub @ RVA 0x{info['stub_rva']:x}, "
        f"\"Linux\" @ RVA 0x{info['string_rva']:x}"
    )
    return True


def restore_one(path: str) -> bool:
    orig = path + ORIG_SUFFIX
    if not os.path.exists(orig):
        print(f"跳过（没有备份）: {path}")
        return False
    shutil.copy2(orig, path)
    print(f"已还原: {path}")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="绕过战舰世界 macOS 平台校验（修改 platform64.dll）")
    ap.add_argument("--check", action="store_true", help="只检查状态")
    ap.add_argument("--restore", action="store_true", help="从 .orig 备份还原")
    ap.add_argument("paths", nargs="*", help="要处理的 platform64.dll（默认自动查找当前目录下全部）")
    args = ap.parse_args()

    base = os.path.dirname(os.path.abspath(__file__))
    targets = [os.path.abspath(p) for p in args.paths] if args.paths else discover_targets(base)
    if not targets:
        print("没有找到 platform64.dll", file=sys.stderr)
        return 1

    if args.check:
        for t in targets:
            print(f"{status(t):<24} {t}")
        return 0

    failed = 0
    for t in targets:
        try:
            if args.restore:
                restore_one(t)
            else:
                patch_one(t)
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"失败: {t}: {e}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())