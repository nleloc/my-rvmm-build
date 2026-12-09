# My custom RVMM

> [!NOTE]
> This is my fork of j-hc's RVMM \
> Rewritten to build module/apk that support NoMount and CorePatch
>
> NoMount variant needs [NoMount](https://github.com/maxsteeel/nomount) to install. \
> CorePatch variant needs [CorePatch](https://github.com/LSPosed/CorePatch)/[PMPatch](https://github.com/vova7878-modules/PMPatch) to install. \
> Non-Root variant may require GmsCore [MicroG-RE](https://github.com/MorpheApp/MicroG-RE/releases) to work.

> [!IMPORTANT]
> **This project is NOT provided by / related to original author repo.** \
> DO **NOT** REPORT ISSUES TO ORIGINAL AUTHOR

- Get the [latest CI release here](https://github.com/nleloc/my-rvmm-build/releases)

- If you want, use [HMA-OSS](https://github.com/frknkrc44/HMA-OSS) to hide apps from Play Store to prevent update

## To include/exclude patches or patch other apps

 * Star the [original repo](https://github.com/j-hc/revanced-magisk-module) :eyes:
 * Fork this repo
 * Customize [`config.toml`](./config.toml) using [rvmm-config-gen](https://j-hc.github.io/rvmm-config-gen/)
 * Run the build [workflow](../../actions/workflows/build.yml)
 * Grab your modules and APKs from [releases](../../releases)

also see [`CONFIG.md`](./CONFIG.md)

## Building Locally
### On Linux
```console
$ git clone https://github.com/nleloc/my-rvmm-build --depth 1
$ cd my-rvmm-build
$ ./build.sh
```

## DISCLAIMER
> [!IMPORTANT]
> I'm not responsible for anything that can happen on your device by using this module. \
> Including bricked device, data loss or accidentally trigger a thermonuclear war.

## CREDITS
- [NoMount](https://github.com/maxsteeel/nomount): Provide in-kernel VFS file redirection without mounting for NoMount variant
- [CorePatch](https://github.com/LSPosed/CorePatch) & [PMPatch](https://github.com/vova7878-modules/PMPatch): Disable signature verification for CorePatch variant
- [RVMM](https://github.com/j-hc/revanced-magisk-module): Original project
