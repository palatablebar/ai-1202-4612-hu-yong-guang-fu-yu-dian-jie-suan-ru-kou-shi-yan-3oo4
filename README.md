> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 户用光伏余电结算入口实验（`solarrebate`）

面向**电网分布式能源产品运营**的纯 Python 3.11 标准库后端服务，围绕**户用光伏余电上网账单核对会话**提供在线检索、目录暂存发布与回滚、禁售与窗口校验、双时点遥测兼容及回执审计能力，最终输出**带层间互斥校验与失败归因降级的结算引导方案**。

## 核心特性

- **零第三方依赖**：全程仅使用 Python 3.11 标准库（`sqlite3`、`http.server.ThreadingHTTPServer`、`dataclasses`、`argparse`、`unittest`），无需联网装包。
- **持久化状态与版本传播**：内置 SQLite WAL 账本与原子 JSON 回执导出，维护 `lexicon`、`catalog`、`restriction`、`telemetry` 四维世代号。
- **双形态交互**：提供结构化 CLI 子命令与 JSON HTTP API，内置 `sample_data/baseline_seed.json` 与 `sample_data/dirty_scenario.json`。

## 模块结构

- **M1 `grid_query`（结算账单问询规整）**：规范并网电价与补贴俗称并维护查询原文字符映射。
- **M2 `tariff_catalog`（结算方案目录增量）**：隔离缺费率项草稿并按乐观锁执行目录发布与撤回。
- **M3 `eligibility_fence`（并网资格与停办拦截）**：按半开结算期与停办清单拦截失效的余电结算方案。
- **M4 `plan_recall`（电价条文与县域召回）**：组合电价倒排与县域适配规则进行抗尺差 RRF 召回。
- **M5 `bucket_health`（分桶健康与失衡监测）**：双时点汇总实验桶失败归因与 SRM 偏移并在缺测时保守兜底。
- **M6 `traffic_splitter`（正交互斥分流与降级）**：执行冲突域互斥分桶，触发失败阈值即持久化熔断并回退对照组。
- **M7 `experiment_audit`（实验归因与回执核对）**：记录分桶、层版本与熔断态，实验变更后作废旧会话回执。

## 快速开始

```bash
# 1. 初始化数据并检查状态
PYTHONPATH=src python3 -m solarrebate init-db
PYTHONPATH=src python3 -m solarrebate status

# 2. 执行常规查询与脏数据退化演示
PYTHONPATH=src python3 -m solarrebate route-rebate --query "屋顶卖电核对 余电" --at "2026-12-02T10:00:00Z"
PYTHONPATH=src python3 -m solarrebate demo-dirty

# 3. 启动 HTTP 服务（默认端口 18251）
PYTHONPATH=src python3 -m solarrebate serve --host 0.0.0.0 --port 18251
```

## 运行测试

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -p "test_*.py" -v
pytest -q
```

## Docker Compose 部署

```bash
docker compose up -d --build
curl -s http://127.0.0.1:18251/healthz
```

更多契约与运维细节请参阅 `docs/SPEC.md`、`docs/DEPTH.md` 与 `docs/RUNBOOK.md`。
