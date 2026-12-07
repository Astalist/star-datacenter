# 独立 Python 原始采集器

文件：`scripts/collect_star_ori.py`。可以复制到其他目录单独运行，不依赖 Next.js、Java、Kafka 或 Doris。只需要 Python 3.10+、两个 Python 包、数据库连接配置以及有效的账号 Cookie。

## 一次安装

```powershell
python -m pip install requests pymysql
```

当前机器依赖已存在。

## 在当前项目运行

```powershell
cd D:\star-datacenter
# 默认近 7 个自然日（含今天，上海时区），先取一个有凭证账号
python scripts/collect_star_ori.py --days 7

# 指定一个账号；可重复传 --account-id 采多个账号
python scripts/collect_star_ori.py --account-id 90778956315 --days 7

# 全部有凭证的星图账号，仍只保留近 7 天发布素材的原始记录
python scripts/collect_star_ori.py --all-accounts --days 7 --max-requests 200000
```

全部账号会涉及大量任务分页，不是几次请求；程序顺序限速采集，进度默认每 25 次请求输出一次，`--verbose` 可逐条输出。任务开始日期不用于截断，因为旧任务也可能有最近发布的素材。

**本次实际验证只选一个账号，没有跑全部账号。** 默认也只选一个有凭证账号，避免不经意启动数百账号采集。

已验证批次：`de1e2d8ec0fd4b97bb72e48df0058ee9`，状态 `complete`，日期 2026-11-06 至 2026-11-12。
共 466 份成功原始响应，5 个近 7 天发布的素材、5 条匹配订单、5 份指标、453 条任务元数据和 1 份账号信息。
已逐份核对响应 SHA256，并确认 469 条原始记录与各自来源响应中的原对象一致，5 个素材的作品/订单/指标 ID 完全匹配。

## “近 7 天”具体是什么意思

- 是近 7 天**发布的素材**；例如 2026-11-12 运行，窗口是上海时间 2026-11-06 00:00:00 至 2026-11-13 00:00:00（右端不含）。
- 保存这些素材**本次请求时的原始数据**，不是补拉过去 7 天的每日收益。
- 作品列表用 `min_cursor` 辅助筛选，并校验 `create_time`；订单补充作品时校验 `star_task_item_info.publish_time`。优先使用作品列表的发布时间。
- `--end-date 2026-11-12` 可固定发布日期窗口，但拿到的指标仍然是运行时的当前快照。
- 不做收益换算、差分、字段删减、指标合并或业务清洗，不执行修改/删除视频、登录换票等接口。

## 写入 localhost:3306/mydb 的表

| 表名 | 内容 |
|---|---|
| `ori_star_collect_run` | 每次运行的批次、发布日期窗口、账号/任务范围、完成状态和计数 |
| `ori_star_raw_response` | 完整 HTTP 响应内容，原始 UTF-8 JSON 字节放在 `resp_body`；另记接口、请求参数、账号、任务、时间、状态及 SHA256 |
| `ori_star_raw_record` | 从响应中摘出命中范围的**整个原始对象**，存在 `raw_json`，不删减对象字段；外加关联和查询用的元信息 |

`api_code`：`account` 账号，`works` 作品，`tasks` 任务，`orders` 素材订单，`metrics` 指标。

`ori_star_raw_record` 中作品、订单、指标严格按发布日期窗口筛选；账号、任务是关联元数据，不应用素材发布日期过滤。作品/任务/订单的**完整原始分页响应**可能带更早的数据，它们在原始响应表留档，不冒充近 7 天素材；这是为了保留真实原文、不裁剪响应。

`raw_json` 保持字段和值，重新序列化为 JSON；需要逐字节核对时读取 `resp_body`。Python 原生整数不会把 19 位 ID 四舍五入。保存金额整数原值，不 /1000。

只自动 `CREATE TABLE IF NOT EXISTS` 这三张表，不清空任何表、不修改现有页面的 star 表。每次执行生成新 `run_id`，保留每个时点的快照；同批次重复业务记录按键更新，重试响应另记 attempt。不同批次保留重复内容是有意的。

## 查看本次数据

```sql
SELECT run_id, status, published_from, published_through, summary_json
FROM mydb.ori_star_collect_run ORDER BY started_at DESC;

-- 从上一条查询选择需要的批次，不将多个批次当成多份独立收益相加
SET @run_id = '替换为上面的run_id';
SELECT api_code, COUNT(*) FROM mydb.ori_star_raw_record
WHERE run_id=@run_id GROUP BY api_code;

SELECT account_id, task_id, item_id, published_at, fetched_at, raw_json
FROM mydb.ori_star_raw_record
WHERE run_id=@run_id AND api_code='orders' ORDER BY published_at DESC;

SELECT api_code, CAST(resp_body AS CHAR CHARACTER SET utf8mb4) AS original_response
FROM mydb.ori_star_raw_response WHERE run_id=@run_id ORDER BY response_id;
```

## 独立部署时的配置

脚本先使用进程环境变量，再从 `--env-file` 指定文件读取；默认查找脚本目录、脚本父目录或当前目录的 `.env.local`。当前项目已有配置，可直接用。配置文件内容如下（替换占位值，不把真实密码写进 Python）：

```dotenv
MYSQL_USER=本地数据库用户
MYSQL_PASSWORD=本地数据库密码
SOURCE_ACCOUNT_HOST=现有账号凭证库地址
SOURCE_ACCOUNT_PORT=3306
SOURCE_ACCOUNT_USER=账号库只读用户
SOURCE_ACCOUNT_PASSWORD=账号库密码
SOURCE_ACCOUNT_DATABASE=账号库数据库
SOURCE_ACCOUNT_TABLE=tiktok_account_info
```

目标默认 `127.0.0.1:3306/mydb`，可用 `--mysql-host`、`--mysql-port`、`--database` 更改。目标数据库须已存在，用户须有建表/插入/查询/更新权限。

源账号库只执行 SELECT，读取 `is_deleted=0 AND is_star=1` 且非空的 `aweme_id,cookie_content`，不会更新源库。程序不会在输出或 ori 表中记录请求 Cookie/密码。业务响应原文含上游实际返回的账号信息。

也可不用源账号库，提供自己的本地凭证 JSON 文件：

```json
[{"aweme_id":"你的账号ID","cookie_content":{"sessionid":"已有凭证值"}}]
```

```powershell
python collect_star_ori.py --env-file collector.env --credentials-file accounts.json --days 7
```

支持原始 `a=b; c=d`、Cookie 数组、`cookies` 包装或键值对象。Cookie 过期会记失败并跳过当前账号，不伪造成功、不自动绕过验证。

## 采集凭证与上传登录态

当前脚本使用源账号库的 Cookie（或显式提供的凭证文件），**不会读取新中台扫码后保存在各分组目录中的浏览器登录态**。因此本机上传可用，并不表示源账号库中的 Cookie 仍然有效；在本机重新扫码也不会自动更新这里的源库 Cookie。

采集开始时校验账号接口的 user_profile.unique_id 与请求的账号 ID 一致；不使用内部 uid 替代该账号 ID。身份缺失或不匹配会记录 account_identity_missing / account_identity_mismatch，保留完整原始响应，但停止该账号后续采集，不写入被错误归属的原始记录。原始响应表的 success 表示 HTTP/API 是否成功；身份校验失败另记在批次 summary_json.issues 中，即使该 HTTP 请求成功，批次也不能视为采集成功。

账号接口业务码 8 记录为 account:login_required，同时保留原始业务码和响应。失败或列表缺页不等于账号没有发布视频，不能用来清空已有作品或历史收益，也不能据此把本机另一份浏览器登录态标为掉线。

作品列表和任务订单均用于发现窗口内素材：即使作品列表正常返回空列表，仍遍历任务订单并按订单中的发布时间筛选，随后获取发现素材的当前指标。作品接口请求失败仍会停止当前账号并标记失败；不会把请求失败当作正常空列表。任务开始时间不作为排除条件，旧任务也可能有新发布的素材。

2026-11-13 排查乐风剧场（73766422648）：旧源库凭证调用账号接口返回 HTTP 200、业务码 8、“用户未登录”；旧素材库该账号最新发布时间为 2026-09-23 12:14:30（上海时间）。这是数据未更新的证据，不能推断账号之后没有发布。前述已验证 ori 批次只采了 90778956315，并未采集乐风。上述防漏查和身份校验修复不代表采集凭证已接入本机扫码登录态。

无网络/数据库回归测试命令：python -m unittest discover -s scripts -p test_collect_star_ori.py -v。覆盖空作品时的订单补查、旧任务新素材、身份错配、过期凭证及截断状态。

## 限制、失败和复用

- `--task-id ID` 可重复指定任务，仅限制订单查询任务；作品/指标仍覆盖所选账号的发布日期范围，批次 scope_json 明确记录这个范围。此模式不取任务清单。
- `--max-tasks 3` 适合少量试跑，发生截断会标 `partial`；默认 0 不限制任务数。
- `--max-pages` 默认每个列表 500 页，`--max-requests` 默认整个批次 10000 次；碰到上限会标 `partial`，不是完整成功。
- 请求重试只针对网络错误、429、5xx；业务鉴权错误不重复冲击接口。请求失败原始响应也留档。
- `complete` 仅表示当前 scope 的接口遍历完成，不保证平台历史内容没有被删除或隐藏；`partial` 是缺页/限额/中断等，`failed` 是账号请求失败且无账号完成。
- 强制结束进程/断电可能留下 `running` 批次，应作为未完成处理。
- 退出码 0：完整完成；2：部分/失败批次；1：配置或启动失败。
- 可定时重复执行同一命令，每次会保留新的快照；本次没有创建自动定时任务。
- 本地检查：`python scripts/collect_star_ori.py --self-test`；更多参数：`--help`。
