# 小米 6 iOS 移植实验

这套源码补丁对应一次在小米 6（`sagit`，Snapdragon 835）上进入 iOS 18.7.10（22H374）桌面的真机测试。它基于 [MC-XiaoXiao/ios_sagit 的固定提交](https://github.com/MC-XiaoXiao/ios_sagit/tree/673f85070fe9f7872793015eb230a5c3987d4a8c)，包括 UFS 上配对 APFS 的引导修复、USB 引导修复和音量加键作为 Home 的映射。系统会显示 `iPhoneMi6,1`。

公开版本提供源码补丁、本地构建脚本和安装说明。构建需要自行提供 Apple IPSW 和对应的米 6 原厂固件。生成的 `boot.img` 和 `ios.apfs` 要成对使用。

## 真机状态

| 项目 | 当前结果 |
| --- | --- |
| 启动 | 一台 6 GB RAM、128 GB 存储的米 6 已从本地 APFS 启动到桌面 |
| 触摸和 Home | 触摸有反应。音量加可打开锁屏并进入桌面 |
| 显示 | 测到过灭屏后无法唤醒。将自动锁定设为「永不」后，静置约 30 秒仍亮屏 |
| Wi‑Fi | 开关暂不可用，上游的硬件驱动对接仍未完成 |
| 其他按键 | 实体 Home 以及左右电容键仍需适配和验证 |

已验证范围限于记录中的硬件配置和测试条件。[不包含设备标识的实测记录](verification.json)

## 本地构建

使用 x86‑64 Linux，安装 Python 3.11+、Git、LLVM 23、EDK2 所需的 AArch64 交叉编译器和 `uv`。首次构建会下载依赖并产生数十 GB 的临时文件。[上游主机依赖](https://github.com/MC-XiaoXiao/ios_sagit/tree/673f85070fe9f7872793015eb230a5c3987d4a8c#build-requirements)

~~~bash
git clone https://github.com/mutoukj/mi6-ios.git
cd mi6-ios
PORT="$PWD"
SRC="$PORT/ios_sagit"
WORK="$PORT/work"
git clone https://github.com/MC-XiaoXiao/ios_sagit.git "$SRC"
git -C "$SRC" checkout --detach 673f85070fe9f7872793015eb230a5c3987d4a8c
~~~

先准备三个输入。

1. 下载 iPad 10.2 的 18.7.10 IPSW，保存到任意本地目录。脚本会核对完整 SHA‑256。[Apple CDN 原始 IPSW](https://updates.cdn-apple.com/2026WinterFCS/fullrestores/140-97955/A3F72236-89AD-47C5-8394-5E824079C175/iPad_10.2_18.7.10_22H374_Restore.ipsw)
2. 把米 6 Global V11.0.6.0 固件文件放入 `$SRC/firmware/inputs/sagit-stock/`，保留原文件名。[固件文件](https://github.com/XiaomiFirmwareUpdaterReleases/firmware_xiaomi_sagit/releases/download/stable-23.03.2020/fw_sagit_miui_MI6Global_V11.0.6.0.PCAMIXM_47fd8ee4ef_9.0.zip)
3. 从自己的米 6 Android `/vendor` 或对应的原厂镜像，提取 `a530_pfp.fw`、`a530_pm4.fw`、`a540_gpmu.fw2` 和 `a540_zap.mbn`。如果只有 `a540_zap.mdt` 与 `.b00`、`.b01`、`.b02`，下面的脚本会重组并核对四份文件的 SHA‑256。

~~~bash
python3 stage-gpu.py /path/to/extracted-gpu "$SRC"
python3 build-local.py --source "$SRC" --workspace "$WORK" \
  --ipsw /path/to/iPad_10.2_18.7.10_22H374_Restore.ipsw -j 3
~~~

结果位于 `$WORK/output/`，包括 `boot.img`、`ios.apfs`、`ios.apfs.json` 和 `release.json`。脚本从本次 APFS 生成配套引导参数。只检查源码补丁时，可运行 `python3 build-local.py --source "$SRC" --prepare-only`。

此公开构建入口已在干净检出中验证补丁应用，并用本地输入复核 GPU 固件组装、驱动来源校验和 APFS 绑定。完整冷构建和按下面上游 USB 存储方式安装仍待验证。真机已验证的是发布记录中列出的本地构建。

## 安装与临时启动

**首次安装会清空 Android 用户数据并修改 GPT。** 在继续前备份个人资料并准备适用于此机的原厂恢复包。只在 bootloader 已解锁的米 6 `sagit` 上测试。已经装有 iOS 的设备替换 APFS 也会清空其现有 iOS 系统和数据。

1. 在上游检出中运行 `./project.sh configure --board xiaomi/sagit --firmware ios/22H374-j171ap --profile desktop --workspace "$WORK"`，使用上面相同的 `$WORK`。
2. 导出设备的 UFS LUN，查看只读分区计划。纯 EDK2 镜像在 `$WORK/obj/edk2/boot-sagit.img`。用本次的 `ios.apfs.json` 生成计划，确认设备和分区后才写入同次生成的 `ios.apfs`，最后做完整读回校验。[上游 APFS 安装流程](https://github.com/MC-XiaoXiao/ios_sagit/tree/673f85070fe9f7872793015eb230a5c3987d4a8c#installing-apfs)
3. 手机回到原厂 Fastboot，电脑只接一台 Fastboot 设备。确认 `fastboot getvar product` 返回 `sagit`，再执行 `fastboot boot "$WORK/output/boot.img"` 临时启动。
4. 看到锁屏后短按音量加。进入桌面后，可以在「设置 → 显示与亮度 → 自动锁定」选择「永不」，暂时避免自动灭屏后的唤醒故障。

若出现黑屏，先长按电源键与音量下回到原厂 Fastboot。临时启动本身不写入 boot 分区，APFS 安装写入的磁盘和用户数据变更仍在。

## 来源

上游 XNU、EDK2、驱动和工具沿用各自的许可证及署名。本项目在本地核对上游公开 Git 源码和固定的平台依赖，原作者的历史私有来源清单不属于该公开校验范围。[上游许可证及署名](https://github.com/MC-XiaoXiao/ios_sagit/tree/673f85070fe9f7872793015eb230a5c3987d4a8c#references-and-licenses)
