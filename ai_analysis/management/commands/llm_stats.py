# -*- coding: utf-8 -*-
"""llm_stats（M4-5）：LLM 用量聚合探针 —— 只读汇总 llm_usage.record 落盘的 JSONL。

    python manage.py llm_stats [--days 7] [--source agent.fc]
                               [--price-in P] [--price-out P] [--json]

- 单价单位＝元/百万 token（in 计 input、out 计 output，各除 1e6 后相加，保留 4 位小数）；
  未给单价时成本显示 `—`。
- 文件不存在＝合法空态：提示后退出码 0（不报错）。
- 坏行（JSON 不可解析/非对象）跳过并计数；缺失字段按 0/None 处理（不得抛 KeyError）。
- 数据源口径与红线见 ai_analysis/services/llm_usage.py。
"""

import json
import math
import os
from collections import defaultdict
from datetime import date, timedelta

from django.core.management.base import BaseCommand

from ai_analysis.services.llm_usage import log_path

DASH = "—"


def _num(v):
    """按 0 兜底的数值读取（None/bool/字符串等非数字 → 0，不抛异常）。"""
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def _p95(sorted_vals):
    """最近秩法 p95（升序表）；空表 → None。"""
    if not sorted_vals:
        return None
    return sorted_vals[max(0, math.ceil(0.95 * len(sorted_vals)) - 1)]


def _fmt(v):
    return DASH if v is None else str(v)


class Command(BaseCommand):
    help = "M4-5 LLM 用量聚合：总计/按来源/按日（calls、tokens、平均与 p95 延迟、成本估算）"

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=7,
                            help="统计最近 N 天（含今天，按 ts 日期过滤）；默认 7")
        parser.add_argument("--source", default=None, help="按来源精确过滤（如 agent.fc）")
        parser.add_argument("--price-in", dest="price_in", type=float, default=None,
                            help="输入单价（元/百万 token）")
        parser.add_argument("--price-out", dest="price_out", type=float, default=None,
                            help="输出单价（元/百万 token）")
        parser.add_argument("--json", dest="as_json", action="store_true",
                            help="输出 JSON：{total, by_source, by_day}")

    def handle(self, *args, **options):
        p = log_path()
        days = max(1, options["days"])
        lo = (date.today() - timedelta(days=days - 1)).isoformat()
        hi = date.today().isoformat()

        records, skipped = [], 0
        exists = os.path.exists(p)
        if exists:
            with open(p, encoding="utf-8") as f:
                for raw in f:
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        obj = json.loads(raw)
                    except json.JSONDecodeError:
                        skipped += 1
                        continue
                    if not isinstance(obj, dict):
                        skipped += 1
                        continue
                    ts = str(obj.get("ts") or "")
                    day = ts[:10]
                    if len(day) != 10 or not (lo <= day <= hi):
                        continue
                    src = options["source"]
                    if src is not None and obj.get("source") != src:
                        continue
                    records.append(obj)

        if not records:
            if options["as_json"]:
                self.stdout.write(json.dumps(
                    {"exists": exists, "total": None, "by_source": [], "by_day": [],
                     "skipped": skipped, "days": days, "source": options["source"]},
                    ensure_ascii=False))
                return
            self.stdout.write("无用量记录（%s）" % p if not exists
                              else "窗口内无用量记录（%s｜最近 %d 天%s）" % (
                                  p, days,
                                  "｜来源=%s" % options["source"] if options["source"] else ""))
            if skipped:
                self.stdout.write("跳过 %d 行不可解析记录" % skipped)
            return

        has_price = options["price_in"] is not None or options["price_out"] is not None
        pin = options["price_in"] or 0.0
        pout = options["price_out"] or 0.0

        def agg(rows):
            lats = sorted(_num(r.get("latency_ms")) for r in rows
                          if r.get("latency_ms") is not None)
            inp = sum(_num(r.get("input_tokens")) for r in rows)
            outp = sum(_num(r.get("output_tokens")) for r in rows)
            tot = sum(_num(r.get("total_tokens")) for r in rows)
            cost = round(inp / 1e6 * pin + outp / 1e6 * pout, 4) if has_price else None
            return {
                "calls": len(rows),
                "success": sum(1 for r in rows if r.get("ok") is True),
                "fail": sum(1 for r in rows if r.get("ok") is not True),
                "input": inp,
                "output": outp,
                "total": tot,
                "avg_latency_ms": round(sum(lats) / len(lats), 1) if lats else None,
                "p95_latency_ms": _p95(lats),
                "cost": cost,
            }

        total = agg(records)
        by_src = defaultdict(list)
        by_day = defaultdict(list)
        for r in records:
            by_src[str(r.get("source"))].append(r)
            by_day[str(r.get("ts"))[:10]].append(r)
        sources = [{"source": s, **agg(rows)} for s, rows in sorted(by_src.items())]
        days_rows = [{"day": d, **agg(by_day[d])} for d in sorted(by_day)]

        if options["as_json"]:
            self.stdout.write(json.dumps(
                {"total": total, "by_source": sources, "by_day": days_rows,
                 "skipped": skipped, "days": days, "source": options["source"]},
                ensure_ascii=False))
            return

        self.stdout.write("== LLM 用量统计（最近 %d 天｜%s%s）==" % (
            days, p, "｜来源=%s" % options["source"] if options["source"] else ""))
        self.stdout.write("总计：calls=%d｜成功=%d｜失败=%d｜input=%s｜output=%s｜total=%s｜"
                          "平均延迟=%s｜p95延迟=%s" % (
                              total["calls"], total["success"], total["fail"],
                              total["input"], total["output"], total["total"],
                              _fmt(total["avg_latency_ms"]), _fmt(total["p95_latency_ms"])))
        self.stdout.write("-- 按来源 --")
        for s in sources:
            self.stdout.write("%s | calls=%d | input=%s | output=%s | total=%s | 平均延迟=%s" % (
                s["source"], s["calls"], s["input"], s["output"], s["total"],
                _fmt(s["avg_latency_ms"])))
        self.stdout.write("-- 按日 --")
        for d in days_rows:
            self.stdout.write("%s | calls=%d | total=%s | 估算成本=%s" % (
                d["day"], d["calls"], d["total"],
                DASH if d["cost"] is None else "%.4f元" % d["cost"]))
        if skipped:
            self.stdout.write("跳过 %d 行不可解析记录" % skipped)