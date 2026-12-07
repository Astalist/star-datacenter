# 指定 profile 与目录的独立上传程序

这个服务从旧上传器拆出“一个固定 profile + 一个上传目录”的运行方式。每个目录对应一个进程；不同目录可以并行，同一个 profile 或同一个目录只能由一个进程占用。所有进程共享一套 SQLite 去重台账和文件领取锁；旧项目仍负责接稿、上传视频、封面和调用星图发布接口。

## 启动

先做只读检查（默认不会启动浏览器，也不会接稿或发布）：

```powershell
python services\direct-upload\verify_direct_upload.py `
  --profile "D:\file\profiles\edge-账号唯一标识" `
  --upload-dir "D:\待上传\账号A"
```

检查登录并列出待上传视频的预览（仍不会接稿或发布）：

```powershell
python services\direct-upload\direct_upload.py `
  --profile "D:\file\profiles\edge-账号唯一标识" `
  --upload-dir "D:\待上传\账号A" `
  --verify-login
```

正式运行必须显式加 `--run`：

```powershell
python services\direct-upload\direct_upload.py `
  --profile "D:\file\profiles\edge-账号唯一标识" `
  --upload-dir "D:\待上传\账号A" `
  --run
```

也可以使用批处理入口，参数相同：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File services\direct-upload\run-direct-upload.ps1 `
  -Profile "D:\file\profiles\edge-账号唯一标识" `
  -UploadDir "D:\待上传\账号A" `
  -Run
```

要同时跑多个账号，各开一个 PowerShell，传不同的 profile 和不同的上传目录即可。任何实例使用相同 profile 或相同上传目录，都会在启动时被拒绝。

## 文件名和标题

支持当前剪辑产物的命名：

```text
剧名-19位任务ID-2026-11-16-160116_01.mp4
剧名-19位任务ID-20261116_160116.mp4
```

任务 ID、剧名、唯一时间坐标和集号会一起参与去重。同一个任务 ID 可以有多集不同视频；同一任务、同一时间坐标、同一集号则视为同一个视频，即使复制到另一个目录也不会重复上传。损坏或不满足命名要求的视频会跳过，不会标记成已上传。

发布标题由剧名加旧上传器的普通发布文案组成，例如 `剧名｜短剧推荐`，并遵守平台的 30 字长度限制。

## 状态与去重

共享状态默认在 `D:\star-datacenter\.tools\direct-upload`：

- `uploads.sqlite3`：跨进程领取、成功、失败重试和中断待核对的唯一台账。
- `profiles/`、`directories/`、`ports/`、`media/`：跨进程独占锁。
- `profiles/<profile-key>/logs/`：每个 profile 自己的日志。

成功发布后同时写旧台账回调和新的 SQLite 台账。启动时会把 `config.json` 中 `legacyLedgerPath` 指向的旧台账中的成功记录迁移过来，因此以前已经传过的视频不会被新程序再次上传。`uncertain` 表示程序在平台请求后异常中断，无法确认平台是否已经成功；这种视频会保守地不重复上传，应在平台发布记录中人工核对。

## 配置

`config.json` 的 `uploadProject` 指向保持原有发布逻辑的旧项目。默认端口范围是 `21000-21999`，每个实例独立使用一个 CDP 端口。其他并发、每日额度和每剧视频数参数也在这个文件中调整。

测试：

```powershell
python -m unittest discover -s services\direct-upload -p "test_*.py" -v
```
