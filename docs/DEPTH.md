# 户用光伏余电结算入口实验架构与工程深度登记

- **所属领域**：AI/ML — 搜索与推荐（A-B 实验分流与流量互斥熔断）
- **服务角色**：面向电网分布式能源产品运营，承接户用光伏余电上网账单核对会话并输出带层间互斥校验与失败归因降级的结算引导方案
- **运行依赖**：Python 3.11 纯标准库（零第三方依赖），持久化基于 SQLite WAL 与原子 JSON 导出
- **跨模块版本传播**：词典（lexicon）、目录（catalog）、限制/授权（restriction）、遥测（telemetry）四维世代号经 SQLite 台账单调推进，并在回执核验与反馈提交时严格校对

## 功能模块

| 编号 | 模块名称 | 职责摘要 | 核心文件 | 验证测试 |
| --- | --- | --- | --- | --- |
| M1 | 结算账单问询规整 | 规范并网电价与补贴俗称并维护查询原文字符映射。 | `src/solarrebate/grid_query/contracts.py`, `src/solarrebate/grid_query/tariff_lexicon.py`, `src/solarrebate/grid_query/service.py` | `tests/test_grid_query.py` |
| M2 | 结算方案目录增量 | 隔离缺费率项草稿并按乐观锁执行目录发布与撤回。 | `src/solarrebate/tariff_catalog/contracts.py`, `src/solarrebate/tariff_catalog/plan_editions.py`, `src/solarrebate/tariff_catalog/service.py` | `tests/test_tariff_catalog.py` |
| M3 | 并网资格与停办拦截 | 按半开结算期与停办清单拦截失效的余电结算方案。 | `src/solarrebate/eligibility_fence/contracts.py`, `src/solarrebate/eligibility_fence/grid_compliance.py`, `src/solarrebate/eligibility_fence/service.py` | `tests/test_eligibility_fence.py` |
| M4 | 电价条文与县域召回 | 组合电价倒排与县域适配规则进行抗尺差 RRF 召回。 | `src/solarrebate/plan_recall/contracts.py`, `src/solarrebate/plan_recall/tariff_recall.py`, `src/solarrebate/plan_recall/service.py` | `tests/test_plan_recall.py` |
| M5 | 分桶健康与失衡监测 | 双时点汇总实验桶失败归因与 SRM 偏移并在缺测时保守兜底。 | `src/solarrebate/bucket_health/contracts.py`, `src/solarrebate/bucket_health/chi_monitor.py`, `src/solarrebate/bucket_health/service.py` | `tests/test_bucket_health.py` |
| M6 | 正交互斥分流与降级 | 执行冲突域互斥分桶，触发失败阈值即持久化熔断并回退对照组。 | `src/solarrebate/traffic_splitter/contracts.py`, `src/solarrebate/traffic_splitter/layer_breaker.py`, `src/solarrebate/traffic_splitter/service.py` | `tests/test_traffic_splitter.py` |
| M7 | 实验归因与回执核对 | 记录分桶、层版本与熔断态，实验变更后作废旧会话回执。 | `src/solarrebate/experiment_audit/contracts.py`, `src/solarrebate/experiment_audit/split_receipt.py`, `src/solarrebate/experiment_audit/service.py` | `tests/test_experiment_audit.py` |

## 深度陷阱登记表

| 陷阱编号 | 业务边界与故障场景 | 处理位置 | 验证测试 |
| --- | --- | --- | --- |
| TRAP-19 | 禁售与授权有效窗口严格按左闭右开 [start, end) 判定，起止边界不误放也不误杀 | `src/solarrebate/eligibility_fence/grid_compliance.py` | `tests/test_eligibility_fence.py::TestTariffGuideRestriction::test_half_open_window_boundary` |
| TRAP-23 | 目录发布与回滚校验预期世代号（乐观锁），冲突返回冲突异常，回滚时世代继续单调递增 | `src/solarrebate/tariff_catalog/service.py` | `tests/test_tariff_catalog.py::TestTariffGuideCatalog::test_optimistic_lock_and_monotonic_restore` |
| TRAP-26 | 回执与审计快照经临时文件刷盘后原子替换写入，服务重启后可完整回读状态 | `src/solarrebate/experiment_audit/split_receipt.py` | `tests/test_experiment_audit.py::TestTariffGuideAudit::test_atomic_receipt_export_and_reload` |
| TRAP-35 | 回执绑定词典/目录/限制/遥测四维世代摘要，任一上游变更后沿用旧回执立即拦截 | `src/solarrebate/experiment_audit/service.py` | `tests/test_experiment_audit.py::TestTariffGuideAudit::test_stale_receipt_rejected_after_mutation` |
| TRAP-42 | 结合词条倒排与代码编码双路召回并采用倒数秩融合（RRF）生成稳定候选集 | `src/solarrebate/plan_recall/tariff_recall.py` | `tests/test_plan_recall.py::TestTariffGuideRecall::test_dual_channel_rrf_fusion` |
| TRAP-43 | 禁售/停权规则独立于目录快照持久化，目录回滚至旧世代后不会复活已禁售项 | `src/solarrebate/eligibility_fence/service.py` | `tests/test_eligibility_fence.py::TestTariffGuideRestriction::test_restriction_survives_catalog_restore` |
| TRAP-45 | 严格匹配无命中时按预设层级记录放宽轨迹或返回明确零结果/拒答状态码 | `src/solarrebate/plan_recall/tariff_recall.py` | `tests/test_plan_recall.py::TestTariffGuideRecall::test_zero_result_or_relaxation_trace` |
| TRAP-50 | 监测实验分组流量配比偏斜（SRM）及异常失败率，超阈值立即触发护栏告警与熔断 | `src/solarrebate/bucket_health/chi_monitor.py` | `tests/test_bucket_health.py::TestTariffGuideTelemetry::test_srm_guardrail_breach_detection` |
| TRAP-53 | 上游词典、目录、禁售或遥测任一变更均推进对应世代位并向回执与审计模块实时传播 | `src/solarrebate/experiment_audit/service.py` | `tests/test_experiment_audit.py::TestTariffGuideAudit::test_edition_vector_propagation` |
| TRAP-54 | 脏查询、空白字符或过期凭据进入请求链时优雅退化并返回清晰可观测状态，不崩溃 | `src/solarrebate/grid_query/service.py` | `tests/test_grid_query.py::TestTariffGuideLexicon::test_dirty_query_graceful_degradation` |
| TRAP-56 | 冷启动新页（无实测遥测或累计曝光不足）不得排在同县已验证方案之前，但保留在结果中继续累积曝光 | `src/solarrebate/traffic_splitter/layer_breaker.py` | `tests/test_traffic_splitter.py::TestTariffGuideRanker::test_cold_start_guard_demotes_unproven_new_page` |
| TRAP-57 | 排序分纳入时间衰减后的实测结算错误率，同分按错误率升序，老页不得仅凭历史位次/基础分反超 | `src/solarrebate/traffic_splitter/layer_breaker.py` | `tests/test_traffic_splitter.py::TestTariffGuideRanker::test_historical_position_cannot_override_error_signal` |
| TRAP-58 | 停办规则窗口生效即作废引用该方案的旧回执，核验与反馈入口按核验时刻拒收（世代未漂移亦失效） | `src/solarrebate/experiment_audit/service.py` | `tests/test_experiment_audit.py::TestTariffGuideAudit::test_suspension_window_invalidates_receipt` |
| TRAP-59 | 目标县无可用方案时跨县放宽命中标记为 tier1 放宽结果（SLR_RELAXED_OK），不得算直达命中 | `src/solarrebate/plan_recall/tariff_recall.py` | `tests/test_plan_recall.py::TestTariffGuideRecall::test_cross_county_hit_is_not_direct` |
