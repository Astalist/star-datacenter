# 星图接口抽样与 MySQL 落库判断

核对日期：2026-11-12。前身项目：D:/gitCode/datacenter-all。

## 结论

可以采用“接口采集 → MySQL → 当前中台”。需要轻量解析、类型转换、关联与快照管理，不必搬旧项目整套 Kafka、Doris、独立 ETL 服务。

原始 JSON 能直接入库留档；供页面筛选、分页、排序和汇总的字段应解析成结构化列并建立索引。不要每次页面请求才扫描全部原始 JSON。

## 实际抽样

本次 5 次只读上游 GET，全部 HTTP 200、业务状态 0。仅采一个账号（天御剧场）：

| 接口 | 抽样结果 | 主要结构 |
|---|---:|---|
| mission/mine/card/list | 3 个任务 | mission_cards[]、next_cursor、has_more |
| challenge/author_get_challenge_order_list | 两个任务各 3 条，共 6 条订单 | orders[].item、order、star_task_item_info、pagination |
| creator/item/mget | 3 个素材指标 | items[].id、metrics、video_info、review |
| creator/user/info | 1 个账号 | user_profile |

完整路径及样本在 [样本目录](../.tools/star-upstream-sample/)。[整理后的 6 条预览](../.tools/star-upstream-sample/normalized-preview.json)已验证：任务请求 ID 与响应 ID 一致，3 条指标能按素材 ID 关联，6 个订单业务键不重复，未抽到指标的另外 3 条保留 null。

采样脚本：[sample-star-upstream.mjs](../scripts/sample-star-upstream.mjs)。只读业务库凭证，只发 GET；未执行 pullAll、消息投递、数据库写入或整库导入。

样本增加了请求上下文和采集时间，隐藏凭证/手机号等字段，超长整数转字符串防精度丢失。这是保留业务结构的样本，并非逐字节 HTTP 原文。正式采集建议另存原始响应文本。

## 原始结构示例

真实有收益订单节选（大整数按字符串展示）：

```json
{
  "orders": [{
    "item": {
      "item_id": "7701673562171591977",
      "reward_amount": 7998580,
      "bill_detail": {"2002": 7998580, "2013": 6147760, "2028": 1848210},
      "title": "看了第一集，想看第二集，看了第二集，想看第三集的短剧 #短剧 #好看的短剧 #短剧推荐 #AI短剧 #热门短剧"
    },
    "order": {
      "id": "7701673477447696418",
      "reward_amount": 0
    },
    "star_task_item_info": {
      "author_id": "7641113648529670207",
      "core_user_id": "759122186742019",
      "item_id": "7701673562171591977",
      "task_id": "7699696976032268339"
    }
  }]
}
```

账号标识 `77136984938` 来自请求上下文，与 author_id、core_user_id 不同，不能互相替代。任务名称从任务接口/任务表关联。

指标接口单独返回，例如 `metrics.view_count = "5"`、`completion_rate = "0.000000"`，数字为字符串。`video_info.duration = 303267` 应按接口时长单位解释，不能与秒制发布时间混用。

## 与旧 docs / 代码的差别

- 旧文档说任务接口只有 ID、名称、开始/结束 4 个字段；实测还有 brand_name、card_status、行业、task_commission。旧 DTO 只接收 4 个字段，并非上游只有 4 个字段。
- 订单 DTO 只取 item 的少量字段和 star_task_item_info，未保留 order 等；指标 DTO 只取 ID 和 15 项 metrics，实测还有封面、时长、文案、审核等。旧 Kafka RawMessage 是选字段后重新组装的消息，并非完整响应原文。
- 文档认为多账号关联同一素材意味着多份独立收益，证据不足。本次只抽一个账号，不能证明跨账号金额可以相加。应先保存账号/任务/订单/素材完整维度，再确认去重和归属口径。
- 旧 ETL 用 fetchedAt 转上海日期作为 stat_date，再原样保存 reward_amount；它不是上游返回的每日新增收益。当前用户 SQL 的“截至日期最高累计差分”与“相邻日最后值相减”也不同，发生回调时不能混用。

## 必须做的轻量处理

| 工作 | 做法 |
|---|---|
| 展开 JSON | item、order、star_task_item_info 映射成列，完整原文留档 |
| 身份关联 | 分别保存请求账号、请求任务、响应任务、order_id、item_id、author_id、core_user_id |
| 类型 | ID 用 VARCHAR 或精确 BIGINT，返回前端用字符串；计数用整数，比例用 DECIMAL，缺值用 NULL |
| 金额 | 旧口径取 item.reward_amount；样本同一条 order.reward_amount 却为 0，不能取错 |
| 单位与分类 | 金额原整数入库，查询按当前 /1000 规则；bill_detail 有重叠分类，不能把所有键相加 |
| 时间 | fetched_at、批次、源 stat_time、上海时区日期分别保存；发布时间不是收益日期 |
| 分页 | 样本任务 total_num=990、has_more=true，3 条仅用于抽样，生产需完整翻页 |
| 幂等与失败 | 同批次重试不重复；缺失不补 0，失败不覆盖成功值，批次标记完整/部分失败 |

## 建议 MySQL 结构

| 表 / 类别 | 主要用途 |
|---|---|
| ingest_batch | 采集起止、成功/部分失败、页数、行数与发布状态 |
| raw_response | batch_id、api_code、请求账号/任务/分页、fetched_at、业务状态、完整响应 JSON |
| account + account_snapshot | 身份映射、账号信息与各次粉丝等快照 |
| task + account_task | 任务信息、账号接取关系 |
| material + task_material | 素材信息与账号/任务/订单关联 |
| reward_snapshot | 账号 + 请求任务 + 订单 + 素材 + batch_id，金额原值、bill_detail、源时间 |
| metric_snapshot | 请求账号 + 素材 + batch_id，指标值及来源；确认归属后再去重汇总 |

小时采集按 batch_id 留快照，避免用 `(item_id, 日期)` 覆盖不同账号/任务及当天不同批次。每日值/峰值可从成功批次派生，是否增加汇总表根据实际查询性能决定。

页面查询走结构化列与索引，原始报文只用于回溯、重新解析和新增字段。完整批次校验成功后再发布，失败批次不伪装成完整的零收益数据。查询索引围绕账号/任务/素材及采集时间设计，用 EXPLAIN 校验。

## 日期和收益限制

已核对的订单请求只有 challenge_id/page/limit，指标请求只有 ids/fields，没有历史日期参数；本次响应也不包含每日收益序列。

一次只能取得当前快照。持续每小时采集才能积累历史；14 天区间收益需要区间开始前累计基线及期间快照。历史可从旧库回填，不能用一次当前响应还原。

本次金额 7998580 按当前 /1000 规则是 7998.58 元，只代表这次采集值，不是今日或近 14 天收益。本次没有独立核验平台货币单位，也不能证明累计值始终单调增长。

## 当前项目如何接

现有 /api/star 查询结构化 star 表，不能直接把嵌套 JSON 塞进现有表使用。可以生成兼容整理表/视图，也可以把后端 SQL 改读新结构、保持前端接口格式不变。

推荐让后端读新结构化表，避免再把完整维度压进旧 `(item_id, stat_date)` 收益主键。前端无需重做。此次仅做代码核对和样本验证，没有覆盖 mydb 测试表，没有启动定时采集。
