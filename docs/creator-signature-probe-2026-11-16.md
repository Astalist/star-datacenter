# creator.douyin.com 签名对照（2026-11-16）

## 范围与保护

- 用已绑定账号的独立 Edge 进程，先通过只读 `user/info` 校验账号身份。
- 启用 CDP `Fetch` 的 Request 阶段拦截，对**所有 POST**执行 `Fetch.failRequest`。哨兵 POST 先验证拦截确实生效。
- 用占位任务、视频 ID 和请求体分别触发接稿与发布接口的前端签名。四个目标请求均被捕获并在发送前取消；没有实际接稿或发布。
- 仅输出字段名及布尔对照结果，不保存 Cookie、令牌、完整 URL、签名值和请求体。

## 独立结果

| 流程 | 当前接口 | 浏览器签名 | 已拦截 | YuKnight 算法对照 |
| --- | --- | --- | --- | --- |
| 接稿预检 | `pre_participate_challenge` | `a_bogus` | 是 | 未匹配 |
| 正式接稿 | `participate_challenge` | `a_bogus` | 是 | 未匹配 |
| 发布前检测 | `fast_detect/poll` | `a_bogus` | 是 | 未匹配 |
| 正式发布 | `aweme/create_v2/` | `a_bogus` | 是 | 未匹配 |

四条请求的 URL 查询均有 `msToken`、`a_bogus`，另有 `x-secsdk-csrf-token` 和 `bd-ticket-guard-web-sign-type` 等头。均未出现 `X-Bogus` 或 `x-secsdk-web-signature`，因此该仓库的这两种算法与这四条请求无直接对应关系。

对仓库的 `a_bogus` 实现做了本地自检：候选签名解码后，查询、后缀、UA 的哈希片段及时间字段均匹配。对浏览器捕获的四条签名做相同解码，编码格式可解析，但仓库定义的载荷结构、查询哈希、后缀哈希和 UA 哈希均不匹配。可确认**当前候选实现尚未通过对照**；不能仅因字段同名就替换上传器的页面签名。

## 结论与边界

接稿和发布都没有通过离线签名对照，正式上传代码保持原样。探测没有向平台提交目标 POST，所以也没有验证平台是否接受某个替代签名。后续若获得适用于当前 creator 页面环境的签名实现，应先对同一请求逐字段对照，再对接稿、发布分别安排受控的真实业务验证；两步均通过后再替换对应段落。

运行命令：`py scripts/probe_creator_signatures.py --account-id <已授权账号 ID>`。脚本要求账号所在分组暂停，并持有登录态目录锁；结束后关闭自建 Edge，释放锁。

## 定向追踪补充

按 `--trace` 重新在独立 Edge 里做了分层追踪。探针在页面脚本加载前包裹 `fetch` 与 `XMLHttpRequest.open`，逐层只记录 URL 的路径与查询字段名；CDP 同时拦截并取消所有 POST。接稿预检、接稿提交、发布前检测和发布提交四条链路均出现相同的边界：进入 `bdms.js` 包装层时还没有 `a_bogus`；从该层调用下一层时，URL 已同时带有 `msToken` 和 `a_bogus`。因此该版本的签名添加点定位为 `https://lf-c-flwb.bytetos.com/obj/rc-client-security/web/stable/1.0.1.16/bdms.js`，接稿走它的 XHR 包装，发布走它的 fetch 包装。

已下载该公开脚本进行静态检查，大小 147,679 字节，SHA-256 前 16 位为 `121a83b68e0719c6`。页面 `window.bdms` 只暴露 `init` 与 `getReferer`；脚本中的签名处理落在虚拟机解释器与编码载荷里，没有可直接调用的独立签名函数。该定位明确了继续分析的对象，但**尚未恢复纯 Python/Node 算法，也没有得到字节一致的替代签名**。保留现有浏览器签名链路。

复现命令：`py scripts/probe_creator_signatures.py --account-id <已授权账号 ID> --trace`。成功输出中，四个路径的 `signing_wrapper.source` 均应指向 `bdms.js`，且四个目标请求的 `blocked_before_send` 均为 `true`。

## 无界面 Edge 的受控实验

同一账号、同一隔离与拦截条件下，使用 `--headless --trace` 重测。四条目标 POST 均在发送前被拦截，且都生成了含 `a_bogus` 与 `msToken` 的 URL；签名添加点仍为 `bdms.js`。同时，带这两个查询字段的只读 `GET /aweme/v1/creator/user/info/` 返回了与登录态绑定一致的账号身份。这说明**本机当前页面 SDK 在无界面 Edge 中仍能工作到生成签名请求的阶段**，并能完成该只读调用；它仍依赖浏览器引擎和页面脚本，不能算纯 HTTP 签名方案。只读成功也不能代替接稿、发布 POST 的平台接受验证，因此正式上传流程仍未改动。

## 原上传器的无界面兼容试跑

探针新增 `--uploader-flow`：在确认 CDP 拦截哨兵有效后，直接调用原上传器的 `_signed_challenge_post` 和 `publish_via_cdp`。接稿预检、接稿提交、发布前检测、发布提交的四条原函数调用均抵达 CDP，且 POST 均在发出前被取消。此前只测了同形状的手写请求；这次覆盖了原函数本身。占位 ID 不会参与真实业务操作。

`--compat` 下，原上传器的发布页标签、双标签、Cookie、STS 身份和已接任务读取在无界面 Edge 中通过。对已接任务及待接任务各测一次详情页，两个 URL 都先返回 HTTP 200，然后页面客户端导航到 `/`，再到 `/creator-micro/home`；任务详情没有渲染。当前证据无法区分是该详情路由已经变化，还是无界面环境触发了客户端回退。原接稿函数可用 STS 取得作者 ID，但此回退不能替代真实接稿结果验证。

中台先通过 `--dry-run --headless-experimental` 做只读规划验证，由独立的 `scripts/headless_browser_boot.py` 启动 Edge。用一个已授权账号试跑：身份校验通过，读取 754 条已接任务，完成 10 条视频的只读规划，成功上传数为 0。退出后无该登录态的 Edge 进程，账号分组仍暂停。后续受控真实试跑见下节；此阶段普通分组启动方式尚未切换。

复现命令：

```powershell
py scripts/probe_creator_signatures.py --account-id <已授权账号 ID> --headless --compat --uploader-flow
py scripts/run_datacenter_upload.py --dry-run --headless-experimental --group <分组 ID> --account <账号 ID>
```

## 默认组的单账号真实试跑

在默认组中只选乐风剧场，限制并发为 1、每批最多 1 条、成功目标为 1 条，从分组控制器启动 `--headless-experimental`。首次试跑真实接稿并在已接列表取得可上传订单，但发布前发现无界面启动器错误地拒绝复用同一账号已经打开的无界面 Edge；随即暂停，没有发布。修复为只复用**同一登录态目录、同一调试端口且带 `--headless=new` 的 Edge**，其他进程仍拒绝接管。

第二次试跑在无界面模式完成真实接稿、读取订单、视频与封面上传、`fast_detect/poll` 及 `create_v2`。平台发布返回 `status_code=0` 和素材 ID `7708708653368462619`；本地台账记录成功 1 条、失败 0 条。视频传输中第一次 TOS 请求返回 504，原上传器重试后成功。成功目标达成后该组自动结束；检查时中台首页 HTTP 200、默认组停止、该账号 Edge 进程为 0。

这个结果验证了**一个账号的一次接稿和一次发布**可在不显示浏览器窗口的 Edge 中完成。签名仍由页面 SDK 产生，不是纯 HTTP 实现。试跑入口由分组控制器的一次性 `headless-trial.json` 指定单账号，消费后即删除；此阶段普通分组启动仍采用原有方式。扩大到整组持续运行前，还需要观察多账号和长时间轮转。

## 所有分组持续无界面运行

经单账号接稿与发布验证后，先以本机 `headless.enabled` 标记启动默认组，确认了持续运行的无界面 Edge。现在已取消逐组标记：分组控制器为**每个正常上传分组**的子进程传入 `--headless-run`；上传适配器也会对所有受控分组启动默认选择无界面 Edge，包含以后新增的分组。只读规划同样默认无界面。原上传器的任务分配、每日目标、并发和发布逻辑没有改变；扫码时供手机扫描的浏览器仍需显示。

持续模式启动检查：默认组有 8 个可用账号，分组状态为 `running`，上传子进程带有 `--headless-run`；首个账号的 Edge 主进程带 `--headless=new`，登录与已接任务读取成功，已进入真实接稿流程。整组长时间运行及其后续成功率需继续从分组日志观察。
