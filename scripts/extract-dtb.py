#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
extract-dtb.py — 从任意 MBR 磁盘镜像的 FAT 分区里提取 DTB 文件（纯 Python，无外部依赖）

用途：CI 里从 Armbian 官方镜像（ophub Releases）中自动取出 boards/<板>/ 需要的 DTB，
     避免本地下载 1 GB 镜像。

支持：MBR 分区表 + FAT16/FAT32（长文件名 LFNs）。
用法：
  python extract-dtb.py <镜像.img> <输出.dtb> [--prefer 正则]
示例：
  python extract-dtb.py armbian.img boards/phicomm-t1/meson-gxm-t1.dtb --prefer 'gxm.*t1|t1.*gxm'
"""
import argparse
import re
import struct
import sys


def u16(b, o):
    return struct.unpack('<H', b[o:o + 2])[0]


def u32(b, o):
    return struct.unpack('<I', b[o:o + 4])[0]


class FatFs:
    def __init__(self, f, offset):
        self.f = f
        self.off = offset
        f.seek(offset)
        bpb = f.read(512)
        if bpb[510:512] != b'\x55\xaa':
            raise ValueError('FAT 引导扇区签名不符')
        self.bps = u16(bpb, 11)
        self.spc = bpb[13]
        self.reserved = u16(bpb, 14)
        self.nfats = bpb[16]
        root_entries = u16(bpb, 17)
        fatsz16 = u16(bpb, 22)
        fatsz32 = u32(bpb, 36)
        self.root_clus = u32(bpb, 44)
        self.fat_size = fatsz32 if fatsz32 else fatsz16
        self.cluster_bytes = self.bps * self.spc
        self.fat_off = offset + self.reserved * self.bps
        self.data_off = self.fat_off + self.nfats * self.fat_size * self.bps
        self.root_dir_bytes = root_entries * 32
        self.is_fat32 = fatsz32 != 0

    def cluster_off(self, c):
        return self.data_off + (c - 2) * self.cluster_bytes

    def next_cluster(self, c):
        self.f.seek(self.fat_off + c * 4)
        v = u32(self.f, 0) if False else struct.unpack('<I', self.f.read(4))[0]
        return v & 0x0FFFFFFF

    def chain(self, c, limit=200000):
        out, seen = [], set()
        while 2 <= c < 0x0FFFFFF8 and c not in seen and len(out) < limit:
            seen.add(c)
            out.append(c)
            c = self.next_cluster(c)
        return out

    def read_chain(self, c, size=None):
        data = bytearray()
        for cc in self.chain(c):
            self.f.seek(self.cluster_off(cc))
            data += self.f.read(self.cluster_bytes)
        return bytes(data[:size]) if size is not None else bytes(data)

    def iter_dir(self, clus):
        if not self.is_fat32:
            self.f.seek(self.off + self.reserved * self.bps + self.nfats * self.fat_size * self.bps)
            raw = self.f.read(self.root_dir_bytes)
        else:
            raw = self.read_chain(clus)
        lfn = ''
        for i in range(0, len(raw), 32):
            e = raw[i:i + 32]
            if len(e) < 32 or e[0] == 0:
                break
            if e[0] == 0xE5:
                lfn = ''
                continue
            if e[11] == 0x0F:
                s = (e[1:11] + e[14:26] + e[28:32]).decode('utf-16le', 'replace')
                if s and s[0] not in ('\uffff', '\x00'):
                    lfn = s.rstrip('\uffff\x00 ') + lfn
                continue
            base = e[0:8].decode('ascii', 'replace').rstrip()
            ext = e[8:11].decode('ascii', 'replace').rstrip()
            name = lfn if lfn else (base + ('.' + ext if ext else ''))
            lfn = ''
            attr = e[11]
            hi = u16(e, 20)
            lo = u16(e, 26)
            clus = lo | (hi << 16)
            size = u32(e, 28)
            yield name, attr, clus, size

    def walk(self, clus, path=''):
        for name, attr, c, size in self.iter_dir(clus):
            if name in ('.', '..'):
                continue
            full = path + '/' + name
            yield full, attr, c, size
            if attr & 0x10 and c >= 2:
                yield from self.walk(c, full)

    def read_file(self, clus, size):
        return self.read_chain(clus, size)


def find_fat_partitions(f):
    f.seek(0)
    mbr = f.read(512)
    parts = []
    for i in range(4):
        e = mbr[446 + i * 16: 446 + (i + 1) * 16]
        if not any(e):
            continue
        ptype = e[4]
        if ptype in (0x01, 0x04, 0x06, 0x0B, 0x0C, 0x0E):
            lba = u32(e, 8)
            parts.append(lba * 512)
    return parts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('img')
    ap.add_argument('out')
    ap.add_argument('--prefer', default=r'phicomm|t1|gxm')
    ap.add_argument('--list', action='store_true')
    a = ap.parse_args()

    prefer = re.compile(a.prefer, re.I)
    f = open(a.img, 'rb')
    offs = find_fat_partitions(f)
    if not offs:
        print('未找到 FAT 分区', file=sys.stderr)
        return 1

    candidates = []
    for off in offs:
        try:
            fs = FatFs(f, off)
        except Exception as e:
            print(f'分区 {off} 不是可识别 FAT: {e}', file=sys.stderr)
            continue
        root = fs.root_clus if fs.is_fat32 else 0
        for full, attr, c, size in fs.walk(root):
            if not (attr & 0x10) and full.lower().endswith('.dtb'):
                candidates.append((full, c, size, fs, off))
                if a.list:
                    print(f'{full}  {size} B  (partition@{off})')

    if not candidates:
        print('未找到任何 .dtb', file=sys.stderr)
        return 1

    # 排序：路径+文件名越像目标板越靠前，其次文件更大的优先（通常带完整描述）
    def score(item):
        path, c, size, fs, off = item
        name = path.rsplit('/', 1)[-1].lower()
        return (0 if prefer.search(name) else 1, -size)

    candidates.sort(key=score)
    path, c, size, fs, off = candidates[0]
    data = fs.read_file(c, size)
    if data[:4] != b'\xd0\x0d\xfe\xed':
        print(f'警告：{path} 不是合法 FDT（魔数不符）', file=sys.stderr)
        return 1
    open(a.out, 'wb').write(data)
    print(f'已提取: {path} -> {a.out} ({len(data)} 字节, 分区偏移 {off})')
    print(f'候选共 {len(candidates)} 个，取最优；如不合适可用 --prefer 指定')
    f.close()
    return 0


if __name__ == '__main__':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    sys.exit(main())