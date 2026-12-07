> 当前分组目录及启动/暂停机制以 docs/group-uploader.md 为准。新扫码和重新扫码回默认组；调组剪切登录态；掉线清理登录态并保留业务历史。本文较早部署记录仅作为历史说明。

# 数据切换与账号授权

## 业务数据

`app/api/star/route.ts` 的收益/账号查询已使用 account_info、account_day_details、material_day_details，不读取旧 star_* 表补字段。account_info 保留原来的八个业务字段。按用户确认，本机 202 个账号已统一初始化为 offline，原因是尚未扫码授权；这不是定时复位。名称、标题、发布时间等新表没有的字段显示为 —。

总累计读 account_info；区间和折线汇总 day 表 revenue/views，排除 is_baseline=1，金额已经为元，不再除以 1000。两张 day 表不能合并求和。可选历史为 2026-10-14 至 2026-11-12，2026-10-13 为基线。归属冲突素材仍隔离。

## 授权流程

1. 上传器读取其原有浏览器 profile 的登录态并调用真实平台接口验证；中台不定时遍历账号，也不因数据库有 Cookie 就判定正常。
2. 分组上传器只有在重开 Edge 复核后仍确认登录失效时才上报 auth_invalid，并将账号设为 offline。接稿、任务页、网络和普通发布错误由账号队列轮转处理，不改变账号状态。
3. “新增账号”和“重新授权”共用新扫码流程。扫码服务为每个任务创建临时 profile，由 Playwright 直接启动可见 Edge 持久化上下文，浏览器只负责发起任务和展示进度，不接收 Token 或 Cookie。
4. 扫码服务读取平台抖音号和 STS 用户 ID，关闭并重新打开临时 profile，再次核对两项身份；关闭浏览器后将 profile 精简到登录所需文件。指定账号时，平台抖音号必须与目标 account_id 一致，但旧 UID 不会锁死该账号。
5. 中台确认新 UID 没有绑定到其他账号后更新数据库，再通知扫码服务登记新 profile、清理旧 profile，最后标记 online。扫码失败、错号或身份冲突保留旧绑定和旧登录态；页面每三秒查询进度。

未指定目标账号时，扫码结果中的平台抖音号决定 account_id；已有账号更新授权，真正的新账号才新增 account_info。原有收益、分组和历史数据保持不变。已验证但尚未提交的扫码结果会保存在本机，服务重启后仍可继续完成绑定。

状态不是实时在线探测；正常表示最近一次实际验证通过。账号之后可能自然过期，等下次上传验证发现时更新。

## 扫码后自动更新资料

新增扫码及重新授权验证成功后，Python 自动读取创作者用户接口的真实公开资料：nick_name、avatar_url、follower_count、following_count、total_favorited、signature。回调触发中台向扫码服务核验结果，并在同一事务内更新资料和授权状态；前端清除旧缓存并重新读取列表，关闭进度面板也继续监听本次任务完成。

执行 sql/account-profile-schema.sql 创建 account_profile（当前 mydb 已执行）。昵称、头像、简介、关注数、获赞数、地区及采集时间存入该表；粉丝数更新 account_info.total_follows，其原有八个业务字段结构不变。资料身份必须与已验证账号一致；迟到的旧资料不能覆盖新资料；接口未返回的字段不清空旧值。不会保存手机号、Cookie、secret_id 等私密字段。

收益、播放、星图任务数和关联素材数来自业务数据库，不从账号资料接口推断。所选日期没有日报时详情保留空值，并注明无已采集日报。授权成功消息不再作为异常警告展示。重新授权后的资料接口短暂失败会重试，仍失败时保留旧资料并在任务结果说明，不把资料缺失误报为登录失效。

账号收益列表与详情使用相同缺失口径：所选区间没有日报时显示“— / 区间暂无日报”，不能因为 account_info 有历史累计余额就填 0。只有实际日报汇总为 0 才显示 0。展开收益来源时区分“没有采集日报”和“已有日报但没有收益”。扫码后的资料自动同步已经接通，收益和播放采集任务尚未挂接扫码成功流程。

## 本机检查结果和未接通部分

- 用户原文件：C:/Users/admin/Desktop/scan_service.py，原文件保留未修改。
- 接入修正版：services/scan/scan_service.py。扫码和分组上传由 Playwright 持有持久化 Edge 上下文；profile 独占锁与实际 Edge 进程检查保护并发扫码、上传和目录迁移。
- 中台平台请求封装位于 services/group-uploader/platform_api.py，账号仍使用已绑定的真实 Edge profile。
- 原“星图上传系统_换机包_20261010/accounts.json”有 37 个账号，但它们指向的 D:/file/profiles/... 目录本机全部不存在；没有将这些历史记录直接作为有效绑定。当前使用项目独立的 services/scan/accounts.json。
- 中台 account_id 和 STS 返回的 user_id 是两套 ID。旧表可找到部分 core_user_id 候选关系，但存在历史归属冲突，未自动写成授权映射。
- 本机 services/scan/config.json 和服务端环境密钥已配置，扫码服务运行于 http://127.0.0.1:18765，登录态根目录为 D:/file/profiles（可在其他设置修改）。健康检查和新增账号准备接口均通过。启动服务本身不会打开扫码浏览器，点击“开始扫码”才创建任务。
- 初次部署时 202 个业务账号全部 offline、无登录态绑定。2026-11-13 用户完成账号 81221306793 扫码后，已真实验证该账号资料读取、重新授权回调、资料事务更新及页面展示；其余账号需按实际扫码结果更新。上传器适配器已接入状态上报；分组入口与当前运行条件见 docs/group-uploader.md，尚未运行真实上传任务。

## 部署

本机日常启动中台和扫码服务，在项目根目录执行 `npm run local`。脚本会复用已运行的服务，并确认两个服务就绪；日志分别写入 `.tools/startup/next.*.log` 和 `.tools/startup/scan.*.log`。首次使用需先执行 `npm install`，并配置 `.env.local` 与 `services/scan/config.json`。启动服务不会自动开始上传；上传仍由分组卡片控制。

先执行 sql/account-login-schema.sql（当前 mydb 已执行），创建运行辅助表：

已有旧版扫码表的环境还需执行 sql/account-enrollment-migration.sql，补充新增账号任务类型和目标账号字段；当前 mydb 已完成。

- app_settings：按命名空间保存运行设置 JSON，后续可扩充参数，无需修改账号业务字段。
- account_login_binding：中台账号与扫码用户 ID 的明确一对一绑定，不保存 Cookie。
- account_scan_job：中台发起的任务、校验身份和结果；已验证的待提交结果在本机持久化，尚在扫码中的任务重启后仍需重试。
- account_status_event：上传/验证状态历史、错误原因、时间和是否应用，重复或更早事件不能覆盖新状态。

同一个账号的状态更新持有数据库行锁。扫码成功按任务发起时间排序，所以扫码期间新产生的上传异常优先，避免迟到结果把异常覆盖成正常。所有状态时间使用 UTC 存储，API 返回带 Z 的时间；业务日报日期口径不变。

在有实际 profile 的上传机器上：

```powershell
pip install -r services/scan/requirements.txt
Copy-Item services/scan/config.example.json services/scan/config.json
# 填入实际 accounts_file、upload_project、API Token、callback_url 和 callback_token
python services/scan/scan_service.py --config services/scan/config.json
```

在“其他设置 → 账号登录态”填写登录态根目录和扫码服务地址，保存到 MySQL。每次扫码使用根目录下新的 `edge-<任务 ID>` 目录，验证成功后才替换账号绑定。存在目录或 Cookie 本身不代表登录正常。新配置只影响新任务，已创建任务固定使用原服务地址和目录。

accounts.json 由扫码提交流程自动维护；不存在时初始化为空列表。每行包含 user_id、user_data_dir 和 enabled 等字段。旧账号的 cdp_port 字段仅为旧工具兼容保留，扫码、分组上传和空闲 profile 采集都由 Playwright 管理 Edge 生命周期，不需要监听 CDP 端口。扫码服务和分组上传均使用中台 services/group-uploader/platform_api.py 中的本地凭证验证。

中台 `.env.local` 添加以下变量并重启开发服务（不要使用 NEXT_PUBLIC_ 前缀）：

```dotenv
SCAN_SERVICE_TOKEN=与扫码配置api_token相同的随机密钥
SCAN_CALLBACK_TOKEN=与扫码配置callback_token相同的另一随机密钥
UPLOAD_STATUS_TOKEN=上传器状态上报专用随机密钥
```

跨机器部署时 URL 需改为能互通的地址，使用受控网络/HTTPS。中台本身目前仍是本地测试应用，没有用户登录权限系统，公开部署前需补权限。

正常新增不需要手工执行绑定 SQL：通过前端“新增账号”发起扫码，Python 验证身份后由中台事务写入绑定；不能用昵称推断账号身份。

## 统一运行时登录态上报

上传、小时采集、旧全任务采集、独立登录检查及扫码中的旧登录态检查，确认授权失效后都写入 `account_status_event`，同步 `account_info.account_status='offline'` 并进入掉线账号组。分组上传器的接稿和普通发布错误只轮转账号，不写入上传异常状态。采集失败审计与账号状态是两份不同用途的记录，不能只写采集日志。账号掉线后不再进入上传可用清单；网络超时、限流、目录占用等不等同于授权失效。

状态上报沿用下面的鉴权接口和 outbox。`source` 支持 `uploader`（默认）、`collector`、`verifier`；后两者须携带 `expected_user_id` 和读取凭据时的 `profile_revision`，服务端核对当前绑定。旧版本凭据的迟到错误只留痕，不能覆盖后来重新扫码的登录态。后台采集/校验确认掉线时保留浏览器文件；原上传错误的清理策略保持不变。历史 Cookie 采集器会先复核当前本机绑定，避免用旧库里失效的 Cookie 错误地标记新的有效登录态。

账号页通过 `GET /api/accounts/status-events?since=版本` 每 10 秒同步状态，重新聚焦页面时立即查询；没有变更只返回版本。状态脱离一小时收益查询缓存，并同步更新已打开的账号详情。

可复用 scripts/report_upload_status.py，配置 DATACENTER_URL、UPLOAD_STATUS_TOKEN。在实际失败分支调用；不要把所有异常笼统上报为 auth_invalid。

```python
from report_upload_status import report, flush, load_runtime_settings, login_profile
settings = load_runtime_settings()
# 在上传器读 Cookie/启动 Edge 之前使用这个路径，替代写死的目录：
profile = login_profile(account["user_data_dir"], settings)
flush()  # 启动时重发未送达事件
report(account_id, "auth_invalid", "平台明确返回登录已失效")
report(account_id, "rate_limited", "平台明确返回限流")
report(account_id, "upload_error", "文件读取失败")
# 只有实际验证成功、身份匹配时：
report(account_id, "auth_verified", "上传登录态验证通过", verified_user_id=uid)
```

上报失败会落入本地 outbox；重试保留同一事件 ID 和原观察时间。远端只收到必要状态和短原因，不能发送登录凭据或带凭据的原始异常信息。

接口为 POST /api/accounts/status-events，Bearer Token 鉴权。字段：event_id、account_id、event、observed_at（带时区）、message；auth_verified 还必须传 verified_user_id。扫码启动 POST /api/login/scan，查询 GET /api/login/scan?job_id=...，终态回调 POST /api/login/scan-events。

新增扫码使用 POST /api/login/scan/new，参数为 account_id（全新账号可留空）和 idempotency_key（UUID）。GET 同一路径读取安全的配置就绪状态。未绑定账号调用重新授权时返回 account_unbound，前端自动转入新增账号。扫码职责始终在 services/scan/scan_service.py 中。

## 验证

TypeScript 检查、扫码 HTTP 协议测试、使用临时账号的 MySQL 状态事务测试已通过。新增流程测试覆盖成功前不建账号或绑定、重复请求、自动识别、保留已有收益、错号与身份冲突拒绝、超时不落绑定、重新打开浏览器后的身份核对。资料测试覆盖真实字段映射、私密字段排除、新增与重授权成功后自动保存、旧资料不覆盖新资料、身份不符拒绝。真实账号“神火好剧”已验证平台资料读取、重授权回调及 MySQL 资料更新时间自动推进，页面名称、头像、粉丝、关注、获赞与简介均已接入。上传器状态上报已通过 scripts/run_datacenter_upload.py 接入原主流程，尚待配置真实视频目录、重启扫码服务后进行实际上传验证。

