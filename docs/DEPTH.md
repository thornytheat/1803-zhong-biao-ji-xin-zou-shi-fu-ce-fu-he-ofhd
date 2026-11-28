# 深度登记 · AI/ML

## 功能模块

| 模块 ID | 职责 | 算法与约束 | 核心实现 | 独立测试 |
| --- | --- | --- | --- | --- |
| M1 | movement_slip · 单据规范校验、同版冲突隔离和来源对账 | 机芯走时检验单 | `src/beatfolio/movement_slip/service.py` | `tests/test_movement_slip.py` |
| M2 | position_book · 按收件与标签成熟时点分别回放三套时间窗 | 机芯走时检验单 | `src/beatfolio/position_book/service.py` | `tests/test_position_book.py` |
| M3 | balance_signals · 按工艺派生指标、锁定训练窗口尺度和异常边界 | 机芯走时检验单 | `src/beatfolio/balance_signals/service.py` | `tests/test_balance_signals.py` |
| M4 | rate_huber · 训练主模型、逐单推断并留存可追溯参数 | 机芯走时检验单 | `src/beatfolio/rate_huber/service.py` | `tests/test_rate_huber.py` |
| M5 | bench_replay · 使用独立校准与留出窗，报告区间覆盖和历史基线 | 机芯走时检验单 | `src/beatfolio/bench_replay/service.py` | `tests/test_bench_replay.py` |
| M6 | jewel_variation · 按历史分桶和工位构成报告分布变化 | 机芯走时检验单 | `src/beatfolio/jewel_variation/service.py` | `tests/test_jewel_variation.py` |
| M7 | chronometer_queue · 按多条状态约束和可用容量形成处置单 | 机芯走时检验单 | `src/beatfolio/chronometer_queue/service.py` | `tests/test_chronometer_queue.py` |
| M8 | atelier_signoff · 原子签发、并发拦截和 CSV 守恒导出 | 机芯走时检验单 | `src/beatfolio/atelier_signoff/service.py` | `tests/test_atelier_signoff.py` |
| M9 | calibration_policy · 按姿态历史复测误差与样本支持选择分姿态校准或全台回退，区间跨复测线路由人工覆核 | 机芯走时检验单 | `src/beatfolio/calibration_policy/service.py` | `tests/test_calibration_policy.py` |

## 陷阱登记

| TRAP | 输入情况 | 设计 | 实现 | 测试锚点 |
| --- | --- | --- | --- | --- |
| TRAP-14 | 同修订版本冲突 | 显式边界验证与可定位回执 | `src/beatfolio/movement_slip/service.py` | `tests/test_movement_slip.py::test_revision_collision_quarantines_both` |
| TRAP-19 | 异常证据优先于容量条件 | 显式边界验证与可定位回执 | `src/beatfolio/chronometer_queue/service.py` | `tests/test_chronometer_queue.py::test_rule_order_is_explicit_when_failures_overlap` |
| TRAP-23 | 迟到记录只有收件后才可见 | 显式边界验证与可定位回执 | `src/beatfolio/position_book/service.py` | `tests/test_position_book.py::test_event_and_receipt_must_both_be_visible` |
| TRAP-24 | 分配总量与剩余容量守恒 | 显式边界验证与可定位回执 | `src/beatfolio/chronometer_queue/service.py` | `tests/test_chronometer_queue.py::test_default_reservation_reconciles` |
| TRAP-32 | 恒定观测列稳健缩放 | 显式边界验证与可定位回执 | `src/beatfolio/balance_signals/service.py` | `tests/test_balance_signals.py::test_zero_spread_is_well_defined` |
| TRAP-42 | 未来修订隔离 | 显式边界验证与可定位回执 | `src/beatfolio/position_book/service.py` | `tests/test_position_book.py::test_future_correction_cannot_reach_training` |
| TRAP-43 | 空正例平均精确率 | 显式边界验证与可定位回执 | `src/beatfolio/bench_replay/service.py` | `tests/test_bench_replay.py::test_class_prior_never_explodes` |
| TRAP-44 | 分布外警戒转人工 | 显式边界验证与可定位回执 | `src/beatfolio/balance_signals/service.py` | `tests/test_balance_signals.py::test_ood_can_veto_a_high_point_forecast` |
| TRAP-53 | 逐笔与批量推断一致 | 显式边界验证与可定位回执 | `src/beatfolio/rate_huber/service.py` | `tests/test_rate_huber.py::test_batch_and_singleton_agree` |
| TRAP-54 | 上游变化更新预览指纹 | 显式边界验证与可定位回执 | `src/beatfolio/atelier_signoff/service.py` | `tests/test_atelier_signoff.py::test_changed_input_rejects_old_preview` |
| TRAP-55 | 全台校准盖住个别姿态偏差，样本太少时单独校准又不稳 | 最小样本支持下分姿态校准，不足显式回退全台并留原因 | `src/beatfolio/calibration_policy/service.py` | `tests/test_calibration_policy.py::test_sparse_pose_falls_back_to_global_calibration` |
| TRAP-56 | 校准截止后入账的晚到样本混入本班校准 | 时间窗回放只认截止前入账，晚到样本仅在依据中计数留痕 | `src/beatfolio/calibration_policy/service.py` | `tests/test_calibration_policy.py::test_late_samples_after_cutoff_never_enter_calibration` |
| TRAP-57 | 校准区间跨过复测线时自动排产会误占名额 | 跨线转人工覆核、整段线下不占名额，区间位置随签名单据快照留存 | `src/beatfolio/chronometer_queue/service.py` | `tests/test_calibration_policy.py::test_plan_holds_band_routing_invariants` |

## 对账与不变量规则

- 恒温台可用分钟 = 已预留量 + 剩余量。
- 预览绑定输入数据、建模结果和容量参数。签发凭当前版本比较并返回可回放快照。
- 原始交付数量等于接收笔数和隔离笔数之和。
- 校准依据按姿态独立选择：本班成熟样本达到最小支持（8 笔）用分姿态修正，否则回退全台校准并挂 `CALIBRATION_REVIEW`。
- 校准截止（`calibration_end`）后入账的样本不进入本班校准，只在姿态依据的 `late_samples` 留痕。
- 校准区间跨过复测线的机芯转人工覆核且不占名额；区间整段在线下转持续观测、同样不占名额。
- 校准依据快照与区间判定写入预览指纹和签发文档；源数据更新后旧指纹失效，已签名单据仍可回放当时依据。
