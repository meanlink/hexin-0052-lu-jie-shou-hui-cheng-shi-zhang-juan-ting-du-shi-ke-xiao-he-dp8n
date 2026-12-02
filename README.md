# 路节 · 手绘城市长卷停读时刻校核

松潮美育馆用可拖动的手绘长卷给访客展示旧城市站房。志愿者过去以一个平均速度讲解，图注密集处停留太短，在预约结束前又常跳过最后的尾章。路节按停读点估算一张分段时刻卡，为保留必要景标而裁掉可选标记。主管用模拟地面剧本逐点读过后签发领览。演示画卷位置和时间为合成数据。

```sh
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:18481/health
docker compose exec -T backend python -m scripts.seed_demo
```

网关 18481，直连 19481，数据库 17981。使用 `/openapi.json` 查接口。向 `POST /auth/login` 发送用户名和密码获取 JWT。

| 账号 | 演示密码 | 工作 |
|---|---|---|
| operator | operator-hexin-demo | 记分段彩排与申请时刻卡 |
| admin | admin-hexin-demo | 独立逐点读过、签发 |
| viewer | viewer-hexin-demo | 查看长卷、计划和见证 |

1. 08:30 通过 `GET /scrolls/SC-04` 查白桦站房长卷的四个停读点。
2. 通过 `POST /scrolls/SC-04/practice` 登记彩排的毫米位置、图注数和停读时间。
3. 08:45 向 `POST /scrolls/SC-04/walkthroughs` 提交 10,000 ms 的测试窗口。它放不下必要景标，任务返回阻断。
4. 改为 22,000 ms，worker 保留起始门标和尾章，删除部分可选标记。
5. 09:00 由主管按 `GET /walkthroughs/{id}` 的先后索引完成 `POST /witness`。抢先提交尾章或驻留时间太短会被拒。
6. 实际按所有选中标走完且未超窗口，管理员才可 `POST /close` 签认。

### 见证撤回与补走重排

试走中发现某个必读景标只路过没读时，主管（admin）可在签发前撤回那条见证：

- `POST /walkthroughs/{id}/withdraw`，体 `{"mark":"GATE"}`（另有 `DELETE /walkthroughs/{id}/witness/{mark}`、`POST /walkthroughs/{id}/witness/{mark}/withdraw` 等同义入口）。
- 撤回在卡片行锁内完成：原见证保留并标记 `withdrawn`（`GET /walkthroughs/{id}` 的 `witnesses` 可对账），旧站序批次立即 `active=false` 停用；撤回与下一站见证并发提交时按行锁串行，先入账的站照算，补走折返起点取提交后最后到过的景标。
- 漏站按零停留计入已走时间；补走停留沿用开卡时彩排模型写入 `guide_stops.dwell_ms` 的估算，不重新拟合。补走路线从最后到过的景标按每毫米 3ms 折返到漏站，再顺卷补读所有尚无有效见证的后续站（含尾章），形成新的 `phase` 站序与 `guide_retraces` 批次。
- 已走与补走共用原 `max_run_ms` 窗口：`walked_ms + route_ms` 超窗时批次与卡片置 `held`（`blocker=insufficient_remaining_time`），不扣时、不接受见证、不能签发；`POST /walkthroughs/{id}/retraces/{rid}/retry` 或 `POST /walkthroughs/{id}/replan` 幂等重排，已就绪批次重试不重复插站、不重复扣时。
- 签认门槛在原“当前站序全部见证”之外，再加“全部必读景标与尾章均有有效见证”和共享窗口校验；`GET /walkthroughs/{id}` 返回 `card/stops/witnesses/withdrawals/retraces/reconciliation`，可对上原见证与补走结果。

模型以卷上相对位置的二次 B 样条基和图注数做岭回归，估计毫秒停留。按彩排组留出末组核对 MAE，之后用全量样本拟合。预计时间同时计入移动耗时。实体、状态和类型见 `backend/migrations`、`backend/domain`。网关、FastAPI、worker、PostgreSQL、Redis 五服务。可先启动 db 和 redis，再于 backend 安装依赖并分开运行 `uvicorn main:app` 和 `python -m core.queue_worker`。许可证见 LICENSE。
