#!/usr/bin/env bash
# =============================================================================
# 路温集合预报排名核验 API —— 可试跑请求脚本（只依赖 curl 与 python3）
#
# 前置：服务已启动，例如：
#   docker compose up --build        # 首次启动会自动写入演示数据
# 或本地：
#   RW_SEED_ON_START=1 python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8000
#
# 可选：BASE_URL=http://127.0.0.1:8000 bash examples/requests.sh
# =============================================================================
set -u

BASE_URL="${BASE_URL:-http://127.0.0.1:8000}"
PYTHON_BIN="${PYTHON:-python3}"
PASS=0
FAIL=0

section() { printf '\n============================================================\n# %s\n============================================================\n' "$1"; }

# call <名称> <METHOD> <path> [JSON body] [期望HTTP状态]
call() {
  local name="$1" method="$2" path="$3" data="${4:-}" want="${5:-200}"
  local tmp; tmp="$(mktemp)"
  local args=(-sS -o "$tmp" -w '%{http_code}' -X "$method" "$BASE_URL$path")
  if [ -n "$data" ]; then
    args+=(-H 'Content-Type: application/json' --data "$data")
  fi
  section "$name"
  printf '$ curl -sS -X %s "%s%s"' "$method" "$BASE_URL" "$path"
  if [ -n "$data" ]; then printf ' \\\n  -H "Content-Type: application/json" \\\n  -d %q' "$data"; fi
  printf '\n'
  local code
  code="$(curl "${args[@]}")"
  echo "---- HTTP $code (期望 $want) ----"
  if "$PYTHON_BIN" -c 'import json,sys; json.load(open(sys.argv[1], encoding="utf-8"))' "$tmp" 2>/dev/null; then
    "$PYTHON_BIN" -m json.tool "$tmp"
  else
    cat "$tmp"; echo
  fi
  if [ "$code" = "$want" ]; then
    PASS=$((PASS + 1)); echo "ASSERT PASS: HTTP $code"
  else
    FAIL=$((FAIL + 1)); echo "ASSERT FAIL: 期望 HTTP $want，实际 $code"
  fi
  rm -f "$tmp"
}

# 每次运行使用唯一站号，保证脚本可重复执行（预报登记后不可改，故不重复用同一键）。
DEMO="ROAD-DEMO-$(date -u +%m%d%H%M%S)"
DEMO_HOUR="2026-12-01T08:00:00Z"

call "0. 健康检查" GET "/health" "" 200

call "1. 扩容前（2026-11-01..11-10，每站时 n=5 成员），B=10" \
  GET "/api/v1/verification/rank-histogram?start_date=2026-11-01&end_date=2026-11-10&buckets=10"

call "2. 扩容后（2026-11-11..11-20，每站时 n=11 成员），同一把 [0,1] 尺，B=10" \
  GET "/api/v1/verification/rank-histogram?start_date=2026-11-11&end_date=2026-11-20&buckets=10"

call "3. 全时段 B=10（计数总量应为 160 个有效站时）" \
  GET "/api/v1/verification/rank-histogram?start_date=2026-11-01&end_date=2026-11-20&buckets=10"

call "4. 同一数据换桶数 B=5（不重读原始明细）" \
  GET "/api/v1/verification/rank-histogram?start_date=2026-11-01&end_date=2026-11-20&buckets=5"

call "5. 只看 ROAD-01 扩容前" \
  GET "/api/v1/verification/rank-histogram?start_date=2026-11-01&end_date=2026-11-10&buckets=10&station_id=ROAD-01"

call "6. 登记一条演示预报：n=4，成员 [1,2,3,4]" \
  POST "/api/v1/forecasts" \
  "{\"forecasts\":[{\"station_id\":\"$DEMO\",\"hour_utc\":\"$DEMO_HOUR\",\"members\":[1.0,2.0,3.0,4.0]}]}" \
  201

call "7. 预报已登记、实测未到：有效站时为 0" \
  GET "/api/v1/verification/rank-histogram?start_date=2026-12-01&end_date=2026-12-01&buckets=10&station_id=$DEMO"

call "8. 成批补报实测 2.5（位于成员 2 与 3 之间：l=2,e=0 -> [0.4,0.6]）" \
  POST "/api/v1/observations" \
  "{\"observations\":[{\"station_id\":\"$DEMO\",\"hour_utc\":\"$DEMO_HOUR\",\"temperature\":2.5}]}" \
  200

call "9. 核验：B=10 时桶 4/桶 5 应各得 0.5" \
  GET "/api/v1/verification/rank-histogram?start_date=2026-12-01&end_date=2026-12-01&buckets=10&station_id=$DEMO"

call "10. 更正实测为 2.0（与成员相等：l=1,e=1 -> [0.2,0.6]）" \
  POST "/api/v1/observations" \
  "{\"observations\":[{\"station_id\":\"$DEMO\",\"hour_utc\":\"$DEMO_HOUR\",\"temperature\":2.0}]}" \
  200

call "11. 更正后核验：桶 2/3/4/5 应各得 0.25，tie_station_hours=1" \
  GET "/api/v1/verification/rank-histogram?start_date=2026-12-01&end_date=2026-12-01&buckets=10&station_id=$DEMO"

call "12. 重复登记同一预报 -> 409（预报登记后不改，整批拒绝）" \
  POST "/api/v1/forecasts" \
  "{\"forecasts\":[{\"station_id\":\"$DEMO\",\"hour_utc\":\"$DEMO_HOUR\",\"members\":[9.0]}]}" \
  409

call "13. 非法桶数 buckets=0 -> 422" \
  GET "/api/v1/verification/rank-histogram?start_date=2026-12-01&end_date=2026-12-01&buckets=0" "" 422

call "14. 成批撤回演示实测" \
  POST "/api/v1/observations/withdraw" \
  "{\"items\":[{\"station_id\":\"$DEMO\",\"hour_utc\":\"$DEMO_HOUR\"}]}" \
  200

call "15. 撤回后核验：有效站时回到 0" \
  GET "/api/v1/verification/rank-histogram?start_date=2026-12-01&end_date=2026-12-01&buckets=10&station_id=$DEMO"

# ---- 机器断言：对种子数据与演示流程的数值不变量做一次独立核对 ----
section "16. Python 数值断言（种子总量 + 演示站精确分摊）"
BASE_URL="$BASE_URL" DEMO="$DEMO" "$PYTHON_BIN" - <<'PY'
import json
import os
import urllib.request

base = os.environ["BASE_URL"].rstrip("/")
demo = os.environ["DEMO"]

def get(path):
    with urllib.request.urlopen(base + path, timeout=10) as resp:
        return json.load(resp)

def post(path, payload):
    req = urllib.request.Request(
        base + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, json.load(resp)

failures = []

def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" :: {detail}" if detail else ""))
    if not cond:
        failures.append(name)

pre = get("/api/v1/verification/rank-histogram?start_date=2026-11-01&end_date=2026-11-10&buckets=10")
post_era = get("/api/v1/verification/rank-histogram?start_date=2026-11-11&end_date=2026-11-20&buckets=10")
full = get("/api/v1/verification/rank-histogram?start_date=2026-11-01&end_date=2026-11-20&buckets=20")
check("pre era valid=80", pre["valid_station_hours"] == 80, pre["valid_station_hours"])
check("post era valid=80", post_era["valid_station_hours"] == 80, post_era["valid_station_hours"])
check("full valid=160", full["valid_station_hours"] == 160, full["valid_station_hours"])
check("counts sum == valid (B=20)", abs(sum(full["counts"]) - 160) < 1e-9, sum(full["counts"]))
check("all counts non-negative", all(c >= 0 for c in full["counts"]))

# 全新演示站：精确的无并列/有并列分摊。
st = "ROAD-SMOKE-" + demo.split("-")[-1]
hour = "2026-12-02T10:00:00Z"
st_code, _ = post("/api/v1/forecasts", {"forecasts": [
    {"station_id": st, "hour_utc": hour, "members": [1.0, 2.0, 3.0, 4.0]}]})
check("smoke forecast created", st_code == 201, st_code)
post("/api/v1/observations", {"observations": [
    {"station_id": st, "hour_utc": hour, "temperature": 2.5}]})
h1 = get(f"/api/v1/verification/rank-histogram?start_date=2026-12-02&end_date=2026-12-02&buckets=10&station_id={st}")
check("no-tie split 0.5/0.5",
      abs(h1["counts"][4] - 0.5) < 1e-12 and abs(h1["counts"][5] - 0.5) < 1e-12,
      h1["counts"])
post("/api/v1/observations", {"observations": [
    {"station_id": st, "hour_utc": hour, "temperature": 2.0}]})
h2 = get(f"/api/v1/verification/rank-histogram?start_date=2026-12-02&end_date=2026-12-02&buckets=10&station_id={st}")
check("tie split 4 x 0.25",
      all(abs(h2["counts"][k] - 0.25) < 1e-12 for k in (2, 3, 4, 5)), h2["counts"])
post("/api/v1/observations/withdraw", {"items": [{"station_id": st, "hour_utc": hour}]})
h3 = get(f"/api/v1/verification/rank-histogram?start_date=2026-12-02&end_date=2026-12-02&buckets=10&station_id={st}")
check("after withdraw valid=0", h3["valid_station_hours"] == 0, h3["valid_station_hours"])

if failures:
    raise SystemExit("python assertions failed: " + ", ".join(failures))
print("python assertions: all passed")
PY

section "结果汇总：curl 状态断言 PASS=$PASS FAIL=$FAIL"
if [ "$FAIL" -ne 0 ]; then
  echo "requests.sh 存在失败断言"
  exit 1
fi
echo "requests.sh 全部完成。交互式文档：$BASE_URL/docs"
