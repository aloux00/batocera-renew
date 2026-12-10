#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dtb-info.py / dtb-info.exe — 设备树 (.dtb) 适配自检工具（纯 Python，无第三方依赖）

两种用法：
  1) 命令行： dtb-info.exe 文件.dtb  [--all]
  2) 双击运行：打开窗口 → 选择 .dtb → 查看报告 → 可保存为 txt

检查内容：model/compatible、内存合计、serial0 别名（控制台串口）、
ethernet/mmc/usb/显示/GPU 节点、WiFi/红外/按键节点、头部大小一致性。
"""
import struct
import sys
import argparse


def be32(b, o):
    return struct.unpack('>I', b[o:o + 4])[0]


class DTB:
    def __init__(self, data):
        self.d = data
        if len(data) < 40 or be32(data, 0) != 0xD00DFEED:
            raise ValueError('不是合法的 FDT/DTB 文件（魔数不是 d00dfeed）')
        self.totalsize = be32(data, 4)
        self.off_struct = be32(data, 8)
        self.off_strings = be32(data, 12)
        self.version = be32(data, 20)

    def string(self, off):
        s = self.d[self.off_strings + off:]
        return s.split(b'\x00')[0].decode('utf-8', 'replace')

    def parse(self):
        """返回 [(path, {prop: bytes})]，深度优先顺序"""
        nodes = []
        stack = []
        p = self.off_struct
        d = self.d
        while p < len(d):
            tok = be32(d, p)
            p += 4
            if tok == 1:                      # FDT_BEGIN_NODE
                end = d.index(b'\x00', p)
                name = d[p:end].decode('utf-8', 'replace')
                p = (end + 4) & ~3
                if stack:
                    parent = stack[-1]
                    path = (parent + name) if parent.endswith('/') else (parent + '/' + name)
                else:
                    path = '/'
                stack.append(path)
                nodes.append((path, {}))
            elif tok == 2:                    # FDT_END_NODE
                if stack:
                    stack.pop()
            elif tok == 3:                    # FDT_PROP
                ln = be32(d, p)
                nameoff = be32(d, p + 4)
                p += 8
                val = d[p:p + ln]
                p = (p + ln + 3) & ~3
                if nodes:
                    nodes[-1][1][self.string(nameoff)] = val
            elif tok == 9:                    # FDT_END
                break
        return nodes


def fmt_prop(v):
    try:
        return v.rstrip(b'\x00').decode('utf-8')
    except Exception:
        return ' '.join(v[i:i + 4].hex() for i in range(0, len(v), 4))


def build_report(path, show_all=False):
    """返回 (报告文本, 是否成功)"""
    out = []
    data = open(path, 'rb').read()
    fdt = DTB(data)
    nodes = fdt.parse()
    props = dict(nodes)

    out.append(f'文件        : {path}')
    out.append(f'大小        : {len(data)} 字节 (header totalsize={fdt.totalsize}, version={fdt.version})')
    if fdt.totalsize != len(data):
        out.append(f'  [!] 警告：头部声明大小 {fdt.totalsize} 与文件实际 {len(data)} 不一致')

    root = props.get('/', {})
    out.append(f'model       : {fmt_prop(root.get("model", b""))}')
    comp = root.get('compatible', b'')
    comps = [c.decode('utf-8', 'replace') for c in comp.split(b'\x00') if c]
    out.append(f'compatible  : {", ".join(comps)}')

    out.append('')
    out.append('--- 内存节点 ---')
    found_mem = False
    for path_, pr in nodes:
        if path_.startswith('/memory'):
            found_mem = True
            reg = pr.get('reg', b'')
            total = 0
            for i in range(0, len(reg) - 15, 16):
                base, size = struct.unpack('>QQ', reg[i:i + 16])
                total += size
                out.append(f'  {path_}: base=0x{base:X} size=0x{size:X} ({size / 2**20:.0f} MiB)')
            out.append(f'  合计: {total / 2**20:.0f} MiB  ({total / 2**30:.2f} GiB)')
    if not found_mem:
        out.append('  [--] 未找到 memory 节点（异常，内核无法获取内存布局）')

    chosen = props.get('/chosen', {})
    if chosen.get('bootargs'):
        out.append('')
        out.append(f'chosen/bootargs: {fmt_prop(chosen["bootargs"])}')

    aliases = props.get('/aliases', {})
    if 'serial0' in aliases:
        out.append(f'serial0 别名   : {fmt_prop(aliases["serial0"])}   (决定 ttyAML0 是否存在)')
    else:
        out.append('serial0 别名   : [--] 缺失（console=ttyAML0 会静默无效）')

    out.append('')
    out.append('--- 关键外设节点 ---')
    keys = {
        'ethernet': ('/soc/ethernet', '/ethernet'),
        'mmc 控制器': ('/soc/mmc',),
        'usb': ('/soc/usb',),
        'hdmi/显示': ('/soc/hdmi', '/soc/vpu', '/soc/display'),
        'gpu': ('/gpu', '/soc/gpu'),
    }
    for label, paths in keys.items():
        hit = [p for p, _ in nodes if any(p == x or p.startswith(x + '@') or p.startswith(x + '/') for x in paths)]
        out.append(f'  {label:10s}: {"[OK]" if hit else "[--]"}  {hit[0] if hit else ""}')

    others = [p for p, _ in nodes if any(k in p.lower() for k in ('wifi', 'sdio', 'ir@', 'remote-controller', 'keys'))]
    if others:
        out.append(f'  WiFi/红外/按键: {", ".join(others[:6])}{" ..." if len(others) > 6 else ""}')

    if show_all:
        out.append('')
        out.append('--- 全部节点 ---')
        for p, _ in nodes:
            out.append(' ' + p)

    return '\n'.join(out), True


def run_gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, scrolledtext

    root = tk.Tk()
    root.title('DTB 自检工具 — 星辰')
    root.geometry('900x640')

    bar = tk.Frame(root)
    bar.pack(fill='x', padx=10, pady=8)
    path_var = tk.StringVar(value='（尚未选择文件）')

    txt = scrolledtext.ScrolledText(root, wrap='none', font=('Consolas', 10))
    txt.pack(fill='both', expand=True, padx=10, pady=(0, 8))

    def show(text):
        txt.delete('1.0', 'end')
        txt.insert('1.0', text)

    def open_dtb():
        p = filedialog.askopenfilename(
            title='选择 DTB 文件', filetypes=[('Device Tree', '*.dtb'), ('所有文件', '*.*')])
        if not p:
            return
        path_var.set(p)
        try:
            report, _ = build_report(p)
            show(report)
            root.title(f'DTB 自检工具 — {p.split("/")[-1]}')
        except Exception as e:
            show(f'解析失败：{e}')
            messagebox.showerror('解析失败', str(e))

    def save_report():
        content = txt.get('1.0', 'end').strip()
        if not content:
            return
        p = filedialog.asksaveasfilename(
            title='保存报告', defaultextension='.txt',
            filetypes=[('文本文件', '*.txt')], initialfile='dtb-report.txt')
        if p:
            with open(p, 'w', encoding='utf-8') as f:
                f.write(content + '\n')
            messagebox.showinfo('已保存', p)

    tk.Button(bar, text='选择 DTB 文件…', command=open_dtb, width=16).pack(side='left')
    tk.Button(bar, text='保存报告', command=save_report, width=10).pack(side='left', padx=6)
    tk.Label(bar, textvariable=path_var, fg='#555', anchor='w').pack(side='left', fill='x', expand=True)

    txt.insert('1.0', '用法：点击左上角“选择 DTB 文件…”，或把 .dtb 文件直接拖到本程序图标上。\n\n'
                      '重点看四项：\n'
                      '  · 内存合计是否等于实物（2GB 应约 2048 MiB）\n'
                      '  · serial0 别名是否存在（决定 console=ttyAML0 是否有效）\n'
                      '  · ethernet / mmc / usb / hdmi / gpu 节点是否齐全\n'
                      '  · WiFi(SDIO)/红外 节点是否描述了你盒子的芯片')
    root.mainloop()


def main():
    ap = argparse.ArgumentParser(description='DTB 设备树自检工具')
    ap.add_argument('dtb', nargs='?', help='DTB 文件路径；省略则打开图形界面')
    ap.add_argument('--all', action='store_true', help='额外列出全部节点')
    a = ap.parse_args()

    if not a.dtb:
        run_gui()
        return

    report, _ = build_report(a.dtb, a.all)
    print(report)


if __name__ == '__main__':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    if getattr(sys, 'frozen', False):
        import os
        os.system('chcp 65001 >nul 2>&1')
    try:
        main()
    except Exception as e:
        print(f'错误: {e}', file=sys.stderr)
        sys.exit(1)