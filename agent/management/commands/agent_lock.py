# -*- coding: utf-8 -*-

"""agent_lock（M3-10）：分布式锁 CLI 探针（抢占→持锁→释放；TTL/并发观察）。

    python manage.py agent_lock --student-id N [--ttl SECONDS] [--hold SECONDS] [--json]

行为：SET NX EX 抢占（失败**立即** PlanLockError，不等待）→（可选持锁 --hold）→
CAS 释放。退出码：0 抢占成功；1 抢锁失败/锁非法（PlanLockError）→ stdout {"error": …}；
2 参数错误（缺 --student-id、--ttl<=0）。
🔴 零写库：本探针**不**调用 commit_plan、**不**创建 Plan——纯锁面观察。
"""

import json
import time

from django.core.management.base import BaseCommand

from ...locking import acquire_plan_lock, lock_key, release_plan_lock

class Command(BaseCommand):
    help = "M3-10 Redis 锁探针：抢占/持锁/释放（仅写路径锁的独立观察面）"

    def add_arguments(self, parser):
        parser.add_argument("--student-id", dest="student_id", type=int, required=True)
        parser.add_argument("--ttl", type=int, default=None, help="锁 TTL 秒（缺省=AGENT_CONFIG.LOCK_TTL；仅入参覆盖）")
        parser.add_argument("--hold", type=float, default=0, help="持锁秒数（制造并发窗口）")
        parser.add_argument("--json", action="store_true", dest="as_json")

    def handle(self, *args, **options):
        sid = options["student_id"]
        if sid <= 0:
            self.stderr.write("--student-id 非法（需正整数）")
            raise SystemExit(2)
        if options["ttl"] is not None and options["ttl"] <= 0:
            self.stderr.write("--ttl 非法（必须 >0，禁止无过期锁）")
            raise SystemExit(2)
        try:
            token = acquire_plan_lock(sid, ttl=options["ttl"])
        except Exception as e:                     # PlanLockError（含非法 TTL 与抢占失败）
            from ...locking import PlanLockError
            if isinstance(e, PlanLockError):
                self.stdout.write(json.dumps({"error": str(e)}, ensure_ascii=False, indent=2))
                raise SystemExit(1)
            self.stderr.write("未预期异常 %s: %s" % (type(e).__name__, e))
            raise SystemExit(2)

        from django.conf import settings
        ttl = options["ttl"] if options["ttl"] is not None else settings.AGENT_CONFIG["LOCK_TTL"]
        if options["hold"] > 0:
            time.sleep(options["hold"])
        released = release_plan_lock(sid, token)
        if options["as_json"]:
            self.stdout.write(json.dumps({
                "acquired": True, "key": lock_key(sid), "ttl": ttl,
                "token_prefix": token[:8], "hold": options["hold"],
                "released": bool(released)}, ensure_ascii=False, indent=2))
        else:
            self.stdout.write("acquired=true key=%s ttl=%ss token=%s…" % (lock_key(sid), ttl, token[:8]))
            self.stdout.write("released=%s" % ("true" if released else "false（锁已过期或已易主，CAS 不删他人锁）"))