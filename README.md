# 路温集合预报排名核验服务

路温预报增加集合成员后，养护气象组需要在**同一把 [0,1] 尺度**上查看扩容前后的实测值
分别落在预报分布的什么位置。本项目用 FastAPI 提供核验接口，SQLite 按
`(站号, UTC 小时)` 保存已发布的预报成员温度列表与实测，并按题目给定的并列分摊规则
返回 [0,1] 上等宽桶的计数与有效站时数。

- 技术栈：Python 3.11+ / FastAPI / Pydantic v2 / SQLite（标准库 `sqlite3`，WAL）/ pytest
- 启动方式：`docker compose up --build`（自动播种扩容前后演示数据），或本地 uvicorn
- 试跑：`bash examples/requests.sh`（16 个 HTTP 状态断言 + 9 个数值断言），
  或用 `examples/requests.http`（VS Code / JetBrains REST Client），或打开 `http://localhost:8000/docs`

---

## 1. 核验口径

对每个**预报与实测俱全**的站时，设预报有 `n` 个成员温度，实测为 `y`：

- `l` = 严格低于 `y` 的成员数；
- `e` = 与 `y` 数值相等的成员数（按存储的 JSON 数值做 `==` 比较）。

按题意，把该站时的**一份计数**均匀摊在区间

\[
\left[\frac{l}{n+1},\ \frac{l+e+1}{n+1}\right]
\]

上，再按该区间与每个等宽桶 `[k/B, (k+1)/B]`（`k=0..B-1`）的**重叠长度比例**分配。

要点：

1. 分母统一是 `n+1`。扩容前 `n=5`（6 个秩格）、扩容后 `n=11`（12 个秩格）都映射到
   同一个 `[0,1]`，所以不同成员数的时期可以直接用相同桶数对比。
2. 无并列（`e=0`）时区间恰好是第 `l` 个秩格 `[l/(n+1),(l+1)/(n+1)]`；
   有并列时区间宽度为 `(e+1)/(n+1)`，质量在其中均匀展开。
3. 每个站时分到所有桶的权重之和恒为 1，因此 `sum(counts) == 有效站时数`。
4. 实现中把端点放大到公共整数尺度 `d*B`（`d=n+1`），重叠长度全部是整数，
   权重用 `fractions.Fraction` 精确累加，输出时才转 float，避免桶边界浮点误差。

手工算例（均有测试覆盖）：

| 场景 | n | l | e | 桶数 B | 结果 |
|---|---|---|---|---|---|
| 实测低于全部成员 | 4 | 0 | 0 | 5 | 桶 0 得 1 |
| 实测落在成员 2、3 之间 | 4 | 2 | 0 | 10 | 桶 4、桶 5 各 0.5 |
| 两个成员与实测相等 `[1,2,2,3]`, y=2 | 4 | 1 | 2 | 5 | 桶 1/2/3 各 1/3 |
| 区间 `[0.1,0.3]` | 9 | 1 | 1 | 10 | 桶 1、桶 2 各 0.5 |
| 区间 `[0.25,0.75]` | 3 | 1 | 1 | 10 | 桶 2..7 权重 `0.1,0.2,0.2,0.2,0.2,0.1` |

---

## 2. API 一览

基址默认 `http://127.0.0.1:8000`，交互式文档 `/docs`（OpenAPI 见 `/openapi.json`）。

### 2.1 核验直方图（核心接口）

```
GET /api/v1/verification/rank-histogram
    ?start_date=2026-11-01      # UTC 起始日期，含当天，YYYY-MM-DD（必填）
    &end_date=2026-11-20        # UTC 结束日期，含当天（必填）
    &buckets=10                 # 等宽桶数，1..200（必填）
    &station_id=ROAD-01         # 可选，只看单个站号
```

日期按 UTC 整天、含端点处理：实际过滤区间为
`[start_date 00:00Z, end_date+1天 00:00Z)`；站时一律归一到 UTC 整点
（传入 `2026-12-01T08:30:00Z` 会按 `08:00Z` 存储与统计）。

响应示例（演示数据全时段 B=10，节选）：

```json
{
  "scale": "unit-interval-rank",
  "start_date": "2026-11-01",
  "end_date": "2026-11-20",
  "bucket_count": 10,
  "station_id": null,
  "edges": [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0],
  "counts": [8.4, 8.2, 7.8, 7.6, 7.5, 8.7, 8.35, 7.65, 8.25, 7.5],
  "valid_station_hours": 160,
  "tie_station_hours": 2,
  "allocated_total": 160.0,
  "buckets": [{"index": 0, "start": 0.0, "end": 0.1, "count": 8.4}]
}
```

- `counts[k]` / `buckets[k].count`：第 `k` 个桶 `[k/B,(k+1)/B]` 收到的计数（并列分摊后可为小数）。
- `valid_station_hours`：范围内预报与实测俱全的站时数；预报-only / 实测-only 不计入。
- `tie_station_hours`：其中 `e>0`（存在成员与实测相等）的站时数，便于解读分摊。

### 2.2 预报登记（登记后不可改）

```
POST /api/v1/forecasts
Content-Type: application/json

{
  "forecasts": [
    {"station_id": "ROAD-01", "hour_utc": "2026-11-01T00:00:00Z",
     "members": [3.1, 3.4, 3.0, 3.6, 3.2]}
  ]
}
```

- 批次 1..1000 条；成员 1..500 个有限数；时间接受带时区 ISO-8601（无时区按 UTC）。
- 同一 `(station_id, hour_utc)` 已存在 -> **409 `forecast_already_registered`**，
  整批在同一事务内回滚，不会部分写入，也不会覆盖原预报。
- 若登记时实测已存在，会在同一事务内立即补建该站时的核验段。

### 2.3 实测成批补报 / 更正（原子 upsert）

```
POST /api/v1/observations
{
  "observations": [
    {"station_id": "ROAD-01", "hour_utc": "2026-11-01T00:00:00Z", "temperature": 3.25}
  ]
}
```

按主键 `(station_id, hour_utc)` upsert：新键=补报，已有键=更正。
整批一个事务：写实测 → **只对本批涉及的站时键**回读原始预报/实测 → 重算派生段。
任一步失败整体回滚，原始数据与既有核验结果都保持不变（有专门的故障注入测试）。

### 2.4 实测成批撤回（原子删除）

```
POST /api/v1/observations/withdraw
{"items": [{"station_id": "ROAD-01", "hour_utc": "2026-11-01T00:00:00Z"}]}
```

同一事务删除 `observations` 与对应的 `rank_segments`；返回
`requested / withdrawn_observations / removed_segments`。重复撤回幂等（删除 0 行也算成功）。

### 2.5 原始数据查询与健康检查

- `GET /api/v1/forecasts?start_date=&end_date=&station_id=&limit=`
- `GET /api/v1/observations?start_date=&end_date=&station_id=&limit=`
- `GET /health` → `{"status":"ok", ...}`（Compose 健康检查使用）
- `GET /` → 服务与文档入口

错误响应统一为 `{"error": {"code": ..., "message": ..., "details": ...}}`；
参数校验失败由 FastAPI 返回 422，日期区间非法返回 400，冲突返回 409，
数据库故障返回 500 且事务已回滚。

---

## 3. 存储与一致性设计

SQLite 数据库文件默认 `data/road_weather.db`（容器内 `/app/data/road_weather.db`，
由 Compose 命名卷 `road-rank-verify-data` 持久化），开启 WAL、`busy_timeout`。

| 表 | 作用 | 可变性 |
|---|---|---|
| `forecasts` | 按站号+UTC 小时保存 `member_count` 与成员温度 JSON 列表 | **只插入，无更新/删除接口**（登记后不改） |
| `observations` | 按站号+UTC 小时保存实测温度 | 成批 upsert（补报/更正）、成批 delete（撤回），单事务原子 |
| `rank_segments` | 派生读模型：每个俱全站时一行，保存 `n,l,e,lo_num,hi_num,denom` | 随实测/预报变更在同一事务内增量重建或删除 |

针对题目中的三条性能/一致性约束：

- **实测改动只回读涉及站时的原始数据**：批次写入后，用连接内临时键表 +
  `JOIN forecasts/observations` 只取本批键的原始成员与实测来重算段；
  测试用间谍函数断言回读键集合恰好等于本批键。
- **换日期范围或桶数不重读原始明细**：核验查询只 `SELECT ... FROM rank_segments`
  （单条 SQL、按小时索引过滤），重叠分配在 Python 中对段参数完成；
  测试 monkeypatch 原始表读取函数，连续三次不同范围/桶数查询断言原始读取为 0。
- **每次查询只用同一已提交状态**：每个请求开一个读事务，单次快照 SELECT 取全量段行后
  在内存聚合；写批次在 `BEGIN IMMEDIATE` 事务内提交原始表与派生表，
  读者不会看到半成品状态。

---

## 4. 快速开始

### 方式 A：Docker Compose（推荐，交付物可直接启动）

```bash
docker compose up --build          # 构建并后台启动，首次启动自动播种演示数据
# 服务：http://localhost:8000  ；文档：http://localhost:8000/docs
bash examples/requests.sh          # 跑一遍完整可试跑请求（需 curl、python3）
docker compose logs -f api         # 看日志
docker compose down                # 停止（命名卷保留数据）
docker compose down -v             # 停止并删除数据卷（下次启动重新播种）
```

`docker-compose.yml` 已配置端口映射、`RW_DB_PATH`、`RW_SEED_ON_START=1`、
命名卷与 `/health` 健康检查。

### 方式 B：本地直接运行

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

# 跑测试
pytest -q

# 初始化演示库并启动（二选一）
RW_SEED_ON_START=1 uvicorn app.main:app --host 127.0.0.1 --port 8000
# 或先显式播种（幂等）：
RW_DB_PATH=/tmp/rw-demo.db python -m app.seed
RW_DB_PATH=/tmp/rw-demo.db uvicorn app.main:app --port 8000
```

### 方式 C：只试几个请求

```bash
curl -sS 'http://127.0.0.1:8000/api/v1/verification/rank-histogram?start_date=2026-11-01&end_date=2026-11-10&buckets=10' | python3 -m json.tool
```

`examples/requests.http` 可在 VS Code（REST Client）或 JetBrains HTTP Client 中
逐节发送；`examples/requests.sh` 覆盖健康检查、扩容前后对比、登记/补报/更正/
冲突/非法参数/撤回全流程，并自带数值断言。

---

## 5. 演示数据（扩容前后同一尺度）

`app/seed.py` 用确定性公式生成（无随机数，重复运行一致）：

| 时期 | UTC 日期 | 每站时成员数 n | 秩格数 n+1 | 站数 × 天 × 时次 | 有效站时 |
|---|---|---|---|---|---|
| 扩容前 | 2026-11-01 ~ 2026-11-10 | 5 | 6 | 2 × 10 × 4 | 80 |
| 扩容后 | 2026-11-11 ~ 2026-11-20 | 11 | 12 | 2 × 10 × 4 | 80 |

每站每天 00/06/12/18Z 四个站时；实测目标秩格在 `0..n` 上确定性循环，
因此两个时期的排名直方图都铺满 `[0,1]`（实测运行 B=10 时每桶约 7.4~8.7 个计数），
直观说明“成员数扩容不改变尺子”。另在 `ROAD-01@2026-11-03T06Z`（n=5）与
`ROAD-02@2026-11-14T12Z`（n=11）各注入一个实测与成员精确相等的并列样例。

---

## 6. 自测记录（本次交付前实际执行）

环境：Linux x86_64，Python 3.11.2，依赖 FastAPI 0.165 / Starlette 1.10 /
Pydantic 2.14 / pytest 9.2 / httpx（用户站点安装）；SQLite 3.40。

1. **单元/集成测试：`python3 -m pytest tests/ -v` → `32 passed`。**
   - `tests/test_verify.py`（15 项）：题目全部手工算例、跨多桶不均匀重叠、
     B=1/200、37 个段的总量守恒、非法参数。
   - `tests/test_api_flow.py`（10 项）：完整生命周期精确分摊、预报 409 不可变且
     冲突整批原子、日期含端点与仅完整对计数、参数校验、**故障注入下批次回滚**
     （monkeypatch 段写入抛 `sqlite3.OperationalError`，断言旧实测/旧结果不变、
     同批另一键未写入）、**查询不触原始表间谍断言**、**增量重建只含受影响键**、
     跨进程重启持久化、空批次 422。
   - `tests/test_seed.py`（3 项）：种子形状与成员数、两时期各 80/全量 160、
     总量守恒、并列恰为 1/1/2、首尾桶非零、播种幂等。
2. **真实服务冒烟**：`RW_SEED_ON_START=1 python3 -m uvicorn app.main:app` 启动后
   运行 `bash examples/requests.sh` → 退出码 0，**16/16 HTTP 状态断言通过**
   （含 201/200/409/422 预期状态），脚本内 Python 数值断言 9/9 通过
   （种子 80/80/160、总量守恒、演示站 `0.5/0.5` 与 `4×0.25`、撤回后归零）。
3. **CLI 播种**：`python -m app.seed` 首次写入 160/160/160，再次运行幂等跳过；
   直连服务查询 `/docs`、`/openapi.json` 均 200，OpenAPI 含全部 6 个路径。
4. **Compose 文件**：已用 PyYAML 解析校验服务/端口/卷/环境/健康检查结构。

---

## 7. 需求对照

| 需求 | 实现位置 | 验证 |
|---|---|---|
| FastAPI 核验接口 | `app/routers/verification.py` | API 测试 + 线上脚本 |
| SQLite 按站号+UTC 小时存预报成员列表与实测 | `app/db.py`、`app/repositories.py` | 持久化重启测试 |
| 预报登记后不改 | 仅 `insert`；重复 409 整批拒绝；无 update/delete 路由 | 不可变/原子冲突测试 |
| 实测成批补报/更正/撤回，失败沿用原数据和结果 | `ObservationService` 单事务 upsert/delete + 段同事务重建/删除 | 故障注入回滚测试 |
| 传 UTC 日期范围与桶数，返回 [0,1] 等宽桶计数与有效站时数 | `GET .../rank-histogram` | 算例 + 端到端测试 |
| 只纳入预报实测俱全站时 | `rank_segments` 仅由 inner join 生成，撤回即删段 | 完整性过滤测试 |
| l/e 区间按重叠长度比例分摊 | `app/verify.py` 整数尺度 + Fraction | 5 个手工算例 |
| 实测改动只回读涉及站时原始数据 | 临时键表 + 按键 join 重建 | 间谍断言键集合 |
| 换日期/桶数不重读原始明细 | 查询只读 `rank_segments` | 间谍断言原始读取 0 次 |
| 每次查询同一已提交状态 | 每请求读事务 + 单快照 SELECT；WAL | 代码路径 + 全量测试 |
| 可启动 Docker Compose | `Dockerfile`、`docker-compose.yml` | YAML 校验；见下“未完成” |
| 可试跑 API 请求 | `examples/requests.sh`、`examples/requests.http`、`/docs` | 脚本实跑全绿 |

---

## 8. 未完成 / 已知限制

- **本沙箱没有 Docker 守护进程也没有 docker/podman 二进制**，因此
  `docker compose up --build` 与镜像构建未在本环境实际执行；Compose 与 Dockerfile
  已做静态校验，应用本身用与镜像相同的依赖（FastAPI/uvicorn/Pydantic）在本机
  Python 3.11 真实启动并跑通全部请求。交付目标环境具备 Docker 时应可直接
  `docker compose up --build`；若构建环境无法访问 PyPI，需要改用内部镜像源或预置基础镜像。
- 接口未加鉴权/多租户与速率限制（定位为养护气象组内网核验服务）；如需对外暴露应在
  反向代理或网关层加认证。
- 日期参数只支持 UTC 日期（`YYYY-MM-DD`，含端点）；带时分的范围可通过请求体时间
  归一逻辑间接支持站时录入，但查询入口刻意保持“日期范围 + 桶数”的题目形态。
- 温度相等按 JSON 数值的 IEEE 浮点 `==` 判定；若未来成员以字符串/高精度十进制存储，
  需要改为十进制比较。
- 未做大规模性能压测；当前聚合复杂度为 `O(有效站时 × 区间跨越桶数)`（每段只遍历
  相交桶），SQLite 单文件适合站网级（数百~数万站时/查询）规模；更大规模可把桶聚合
  下推 SQL 或加物化汇总。
- 按环境约定，代码改动尚未 `git commit`；工作区为全部新增文件，可在核对后自行提交。
