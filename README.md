# Batocera 板级适配 CI（GitHub Actions 版）

官方镜像提供 L4（内核+initrd+rootfs），CI 只替换 **L3（DTB + 引导脚本）** 并重打包；需要 lima 或换内核时，先由内核工作流编译，再连同模块注入。全程跑在免费 runner 上，本地零占用。

## 仓库结构

```
.github/workflows/adapt-batocera.yml  主流程：下载官方镜像 → 换 L3 （可选换内核+模块）→ 重打包 → 发 Release
.github/workflows/build-kernel.yml    可复用内核工作流（adapt 调用；也可单独跑）
boards/<板名>/board.env               板级预设：DTB 文件名、mmc 设备号、cmdline、加载地址
boards/<板名>/boot.cmd.template       引导脚本模板（@@占位符@@ 被 board.env 替换）
boards/<板名>/dtb-README.txt          说明：把 DTB 放进本目录
config/batocera-44-6.6.56.config      从官方 44 内核 IKCFG 提取的完整 .config
scripts/repack.sh                     打包逻辑：挂载 FAT → 写 DTB/boot.scr → 可选替换内核 → 可选 squashfs 模块注入
```

## 三种内核模式（关键设计）

| 模式 | 内核来源 | 版本 | 模块处理 | 适用 |
|---|---|---|---|---|
| `none` | 官方镜像自带 | 6.6.56 | 不动 | **T1（S912）推荐**：Mali-T820 走 Panfrost，官方内核已够 |
| `batocera-config` | vanilla 6.6.56 + 官方 config + `DRM_LIMA=y` | 仍是 6.6.56 | 沿用 rootfs 里的官方模块（vermagic 匹配） | 只要开 lima、又想保持“同版本”的最小改动 |
| `unifreq` | unifreq/linux-6.6.y + ophub `config-6.6` + `DRM_LIMA=y` | 随源码（当前 6.6.164） | **必须替换**：unsquashfs → 换 `/lib/modules` → mksquashfs | S905L 等需要 Amlogic 私有补丁、且接受 squashfs 手术的场合 |

> 为什么 unifreq 必须做 squashfs 手术：内核版本变了，rootfs 里 `/lib/modules/6.6.56` 与新内核的 `6.6.164` 不匹配，模块（WiFi/红外/GPU）全部加载失败。`DRM_LIMA` 在 ophub config 里是 `=m`，也只能靠模块提供。

**兼容性核对（ophub stable config-6.6 实测）**：`CONFIG_LOCALVERSION=""`（版本号干净）、`CONFIG_RD_LZ4=y`（Batocera 的 LZ4 initrd 内核可直接解压）、`CONFIG_MODULE_COMPRESS_NONE=y`（.ko 不压缩，注入后即可用）、`CONFIG_SERIAL_MESON_CONSOLE=y`（ttyAML0 控制台）、`CONFIG_SQUASHFS_ZSTD=y`（与 rootfs 压缩算法一致）。`DRM_LIMA`/`DRM_PANFROST` 原为 `=m`，工作流里用 `scripts/config -e` 改为内建。

## 首次使用（4 步）

1. **仓库设置为 public**（否则免费 ARM64 runner 不可用；私有仓库请把 `build-kernel.yml` 的 `runs-on` 改成 `ubuntu-24.04`，脚本会自动检测并启用交叉编译）。
2. **放 DTB**：
   - `dtb_source=repo`：把你的 DTB 复制到 `boards/<板名>/`，文件名与 `board.env` 的 `DTB_FILE` 一致；
   - `dtb_source=armbian`：**不用本地下载 1 GB 镜像**——工作流会在 runner 上按 `armbian_tag` + `armbian_asset` 从 ophub Releases 取镜像，用 `scripts/extract-dtb.py` 自动抽出 DTB 放进 `boards/`，并打印候选清单。T1 的默认资产已填好（`Armbian_26.11.0_amlogic_s912-phicomm-t1_resolute_6.12.120_...img.gz`）。
3. **跑 workflow**：Actions → `adapt-batocera` → Run workflow：
   - `image_url`：官方 Batocera `.img.gz` 直链（默认已填 `mirrors.o2switch.fr/batocera/odroidn2/stable/44/…20261116.img.gz`，实测 HTTP 206 可下）
   - `board`：预设名（默认 `phicomm-t1`）
   - `kernel_mode`：`none` / `batocera-config` / `unifreq`
   - `dtb_source`：`repo` / `armbian`
4. **取产物**：跑到最后会发到 **Releases**（标签 `batocera-<板名>-44`，永久保存）。下载全部 `part-*` 分卷后：
   - Windows：`copy /b part-00+part-01 batocera.img.gz`
   - Linux/macOS：`cat part-* > batocera.img.gz`
   - 按 `sha256.txt` 校验 → 解压 → 写卡

> `extract-dtb.py` 已在本地用 Batocera 44 镜像验证：能从 MBR + FAT32 里正确列出并抽出 `meson-g12b-odroid-n2.dtb`（MD5 与镜像内文件一致）。Armbian 镜像里的 `boot/dtb/amlogic/*.dtb` 同样适用，可用 `--prefer` 指定板名匹配。

产物按 1.9 GB 分卷，是因为 GitHub 单个 Release 资产上限 2 GiB（我们的 `img.gz` 约 2.08 GiB）。

## 借鉴 ophub 的四个工程手段

1. **磁盘扩容**：先删预装软件（dotnet/android/ghc）+ 关 swap，再把根分区剩余空间做成 `truncate` 文件 → `losetup` → `mkfs.xfs` → 挂 `/builder`。这是免费 runner 跑重活的前提。
2. **原生 ARM64 runner**：`ubuntu-24.04-arm`（公开仓库免费），内核直接 `make`，不交叉编译；x86 runner 上脚本自动装 `gcc-aarch64-linux-gnu` 并加 `CROSS_COMPILE`。
3. **Releases 当产物库**：不经 artifact（90 天过期），`gh release upload` 永久保存、可被后续流程复用。
4. **内核与镜像解耦**：内核单独一个可复用工作流（`workflow_call`），可独立跑、也可被主流程按需调用；配置来源可选 ophub 已验证的 `kernel-config/release/stable/config-6.6`。

## 耗时与额度（实测口径）

| 路线 | 耗时 | 说明 |
|---|---|---|
| `kernel_mode: none` | ~10–15 min | 下载 2 GB + 解压 8.5 GB + 重压缩 |
| `batocera-config` | +30–50 min | 4 vCPU 编译 Image（不含模块） |
| `unifreq` | +50–90 min | 编译 Image + modules，再加 unsquashfs/mksquashfs（约 15–25 min） |

单 job 上限 6 小时；本流程最重也在 2 小时内。cache 已去除——GitHub-hosted 下载 2 GB 通常 1–2 分钟，缓存反而增加复杂度。

## 风险与边界

- `unifreq` 路线对 squashfs 做了重打包：mksquashfs 参数按 ZSTD + 128 KiB 块对齐官方（level 3 换速度），体积会略有浮动；若空间紧张可在 `repack.sh` 里调 `-Xcompression-level`。
- 换内核后 `/lib/modules` 变体多了，Batocera 用户空间对某些内核符号的假设可能不成立（极少见）；出问题就退回 `none` 或 `batocera-config`。
- 全量源码构建（buildroot 全包）依然不在免费 runner 的能力内——这正是只做 L3/L4 替换的原因。

## 本地仍需要的工具

`Windows工具\dtb-info.exe`（烧录前自检 DTB）、`Windows工具\make-bootscr.exe`（不跑 CI 时手工生成 boot.scr）。

> AI生成
