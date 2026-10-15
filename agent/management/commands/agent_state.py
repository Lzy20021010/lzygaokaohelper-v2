# -*- coding: utf-8 -*-

"""agent_state（M3-5）：状态机 CLI 探针（--matrix / --from→--to）。

    python manage.py agent_state --matrix
    python manage.py agent_state --from 待生成 --to 已确认
    python manage.py agent_state --from 待确认 --to 已确认 --require-confirm --confirmed-by 2

退出码：0 允许（{"allowed": true, "status": ...}）；1 拒绝/守卫拦截
（{"allowed": false, "error": ...}，**不抛 traceback**）；2 参数错误（状态名非法等）。
--from 支持字面 未设置（映射 None，仅可初始化到 待生成）。
🔴 零写库、零 LLM、零检索：纯内存状态判定，确定性同输入同输出。
"""

import json

from django.core.management.base import BaseCommand

from ...statemachine import (ALL_STATUSES, STATE_LABEL_ORDER, UNSET, UNSET_LABEL,
                             can_transition, transition)

_STATE_NAMES = {UNSET_LABEL, *ALL_STATUSES}


class Command(BaseCommand):
    help = "M3-5 状态机探针：--matrix 打印转移矩阵；--from/--to 判定单次迁移"

    def add_arguments(self, parser):
        parser.add_argument("--matrix", action="store_true", help="打印完整转移矩阵（行=当前态，列=目标态）")
        parser.add_argument("--from", dest="src", help="当前状态（含字面 未设置）")
        parser.add_argument("--to", dest="dst", help="目标状态")
        parser.add_argument("--confirmed-by", dest="confirmed_by", type=int, default=None,
                            help="confirmed_by（验证 待确认→已确认 守卫）")
        parser.add_argument("--require-confirm", action="store_true", dest="require_confirm",
                            help="require_confirm=True（验证守卫）")
        parser.add_argument("--json", action="store_true", dest="as_json", help="JSON 输出")

    def handle(self, *args, **options):
        if options["matrix"]:
            self._print_matrix()
            return
        if not options["src"] or not options["dst"]:
            self.stderr.write("请提供 --matrix 或 --from <状态> --to <状态>")
            raise SystemExit(2)
        src_raw, dst = options["src"], options["dst"]
        if src_raw not in _STATE_NAMES or dst not in _STATE_NAMES:
            self.stderr.write("状态名非法：--from %r --to %r（可用：%s）"
                              % (src_raw, dst, "/".join(STATE_LABEL_ORDER)))
            raise SystemExit(2)
        src = UNSET if src_raw == UNSET_LABEL else src_raw

        state = {"trace": []}
        if src is not UNSET:
            state["status"] = src
        if options["require_confirm"]:
            state["require_confirm"] = True
        if options["confirmed_by"] is not None:
            state["confirmed_by"] = options["confirmed_by"]

        if not can_transition(src, dst):
            self._emit(options, False, None,
                       "非法状态迁移：%s → %s（不可跳变）" % (src or UNSET_LABEL, dst))
            raise SystemExit(1)
        try:
            delta = transition(state, dst, reason="CLI agent_state 探针")
        except RuntimeError as e:                     # StateTransitionError（守卫拦截）
            self._emit(options, False, None, str(e))
            raise SystemExit(1)
        self._emit(options, True, delta["status"], None,
                   entry=(delta["trace"][-1] if delta["trace"] else None))

    def _emit(self, options, allowed, status, error, entry=None):
        if options["as_json"]:
            payload = {"allowed": allowed, "status": status} if allowed \
                else {"allowed": False, "error": error}
            self.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            if allowed:
                self.stdout.write("allowed=True status=%s" % status)
            else:
                self.stdout.write("allowed=False error=%s" % error)

    def _print_matrix(self):
        self.stdout.write("状态机转移矩阵（行=当前态 → 列=目标态；√=允许 ×=拒绝）")
        header = "当前\\目标".ljust(10) + "".join(s.ljust(8) for s in ALL_STATUSES)
        self.stdout.write(header)
        allowed_cells = []
        for src in STATE_LABEL_ORDER:
            s_val = UNSET if src == UNSET_LABEL else src
            row = src.ljust(10)
            for dst in ALL_STATUSES:
                ok = can_transition(s_val, dst)
                row += ("√".ljust(8) if ok else "×".ljust(8))
                if ok:
                    allowed_cells.append("%s→%s" % (src, dst))
            self.stdout.write(row)
        self.stdout.write("允许格共 %d：%s" % (len(allowed_cells), "、".join(allowed_cells)))