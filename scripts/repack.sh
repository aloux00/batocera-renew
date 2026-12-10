#!/usr/bin/env bash
# repack.sh — 把板级文件（DTB / boot.scr / 可选新内核与模块）打进 Batocera 镜像的 FAT 分区
# 用法: repack.sh <board> <image.img>
#
# 环境变量（由工作流传入，均可选）：
#   KERNEL_OVERRIDE  指向新的 arm64 Image；设置则替换 boot/linux
#   MODULES_DIR      指向解压后的 modules 目录（内含 lib/modules/<ver>）；设置则做 squashfs 手术
#
# 依赖: u-boot-tools(mkimage), dosfstools, mtools, squashfs-tools
set -euo pipefail

BOARD="${1:?用法: repack.sh <board> <image.img>}"
IMG="${2:?缺少镜像参数}"
BOARD_DIR="boards/$BOARD"
FAT_OFFSET=2097152      # P1 (BOOT) 起始字节（MBR 实测 LBA 4096 × 512）
MNT=/mnt/batocera-boot
WORK="${WORKDIR:-/tmp}"      # squashfs 中间文件目录（CI 传 /builder，避免占用根分区）

[ -d "$BOARD_DIR" ] || { echo "错误: 板级预设 $BOARD_DIR 不存在"; exit 1; }
[ -f "$IMG" ] || { echo "错误: 镜像 $IMG 不存在"; exit 1; }
# shellcheck disable=SC1091
source "$BOARD_DIR/board.env"

DTB_PATH="$BOARD_DIR/$DTB_FILE"
[ -f "$DTB_PATH" ] || { echo "错误: 缺少 DTB 文件 $DTB_PATH（见 dtb-README.txt）"; exit 1; }

# --- 1) 渲染 boot.cmd（模板 + board.env）---
sed -e "s|@@DTB_FILE@@|$DTB_FILE|g" \
    -e "s|@@MMC_DEV@@|$MMC_DEV|g" \
    -e "s|@@BOOT_ARGS@@|$BOOT_ARGS|g" \
    -e "s|@@KERNEL_ADDR@@|$KERNEL_ADDR|g" \
    -e "s|@@FDT_ADDR@@|$FDT_ADDR|g" \
    -e "s|@@INITRD_ADDR@@|$INITRD_ADDR|g" \
    "$BOARD_DIR/boot.cmd.template" > /tmp/boot.cmd

echo ">> 生成的 boot.cmd："
sed 's/^/   /' /tmp/boot.cmd

mkimage -A arm64 -O linux -T script -C none -n "batocera-$BOARD" -d /tmp/boot.cmd /tmp/boot.scr

# --- 2) 挂载 FAT 分区并写入 ---
sudo mkdir -p "$MNT"
sudo mount -o loop,offset="$FAT_OFFSET",rw "$IMG" "$MNT"
trap 'sync; sudo umount "$MNT" || true' EXIT

sudo cp "$DTB_PATH" "$MNT/boot/$DTB_FILE"
echo ">> 已写入 DTB: boot/$DTB_FILE"

if [ -n "${KERNEL_OVERRIDE:-}" ] && [ -f "$KERNEL_OVERRIDE" ]; then
  echo ">> 替换内核 boot/linux（$(stat -c%s "$KERNEL_OVERRIDE") 字节）"
  sudo cp "$KERNEL_OVERRIDE" "$MNT/boot/linux"
fi

sudo cp /tmp/boot.scr "$MNT/boot.scr"
echo ">> 已写入 boot.scr"

if [ -f "$BOARD_DIR/board.txt" ]; then
  sudo cp "$BOARD_DIR/board.txt" "$MNT/batocera.board"
  echo ">> 已写入 batocera.board"
fi

# --- 3) 可选：把新内核的模块注入 squashfs（换版本内核时必须做）---
if [ -n "${MODULES_DIR:-}" ] && [ -d "$MODULES_DIR/lib/modules" ]; then
  ROOTFS="$WORK/rootfs"
  NEWSQ="$WORK/batocera.new"
  echo ">> 开始 squashfs 模块注入（unsquashfs → 替换 /lib/modules → mksquashfs）"
  df -h "$WORK" | tail -1

  rm -rf "$ROOTFS" "$NEWSQ"
  time sudo unsquashfs -d "$ROOTFS" "$MNT/boot/batocera"

  echo "   - 旧模块: $(ls "$ROOTFS/lib/modules" 2>/dev/null || echo 无)"
  echo "   - 新模块: $(ls "$MODULES_DIR/lib/modules")"
  sudo rm -rf "$ROOTFS/lib/modules"
  sudo mkdir -p "$ROOTFS/lib/modules"
  sudo cp -a "$MODULES_DIR/lib/modules/." "$ROOTFS/lib/modules/"
  sudo chown -R root:root "$ROOTFS/lib/modules"

  # Batocera 原 squashfs 为 ZSTD + 128 KiB 块；level 3 兼顾速度与体积
  time sudo mksquashfs "$ROOTFS" "$NEWSQ" \
        -comp zstd -b 131072 -Xcompression-level 3 -noappend -no-progress
  echo "   新 squashfs: $(stat -c%s "$NEWSQ") 字节（原 $(stat -c%s "$MNT/boot/batocera")）"

  sudo cp "$NEWSQ" "$MNT/boot/batocera"
  sudo rm -rf "$ROOTFS" "$NEWSQ"
  echo ">> squashfs 已更新"
fi

# --- 4) 校验 ---
sync
echo ">> boot 目录内容："
ls -la "$MNT/boot" | sed 's/^/   /'
echo ">> boot.scr 头部："
od -An -tx1 -N8 /tmp/boot.scr

sync
sudo umount "$MNT"
trap - EXIT
echo ">> 完成：$IMG 已适配 $BOARD"