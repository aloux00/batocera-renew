本目录放该板子的 DTB 文件。

斐讯 T1（S912）：
  1. 把你在 43.1 上验证可用的 DTB 复制到本目录，命名为 board.env 里 DTB_FILE 所写的名字（默认 meson-gxm-t1.dtb）。
  2. 来源建议：Armbian S912 包 /usr/lib/linux-image-*/amlogic/ 下的 meson-gxm-*.dtb，
     或 mainline 内核源码编译 arch/arm64/boot/dts/amlogic/meson-gxm-*.dtb。
  3. 推送前用本地工具自检（工作空间 Windows工具\dtb-info.exe）：
     - 内存合计 ≈ 2048 MiB
     - serial0 别名存在（console=ttyAML0 才有效）
     - ethernet / mmc / usb / hdmi / gpu 节点齐全

新板适配：复制本目录为 boards/<新板名>/，改 board.env（DTB 文件名、mmc 设备号、cmdline），
再放对应 DTB。S905L 系板把 BOOT_ARGS 里 console 保持 ttyAML0（GXL 同串口），
并在跑 workflow 时把 build_kernel_with_lima 设为 true（Mali-450 需要）。

AI生成
