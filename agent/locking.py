# -*- coding: utf-8 -*-

"""M3-10 · Redis 分布式锁（FR-3.10，方案 §3.10：写路径并发加固）。

导出：PlanLockError / LOCK_KEY_PREFIX / lock_key / acquire_plan_lock / release_plan_lock / plan_lock。

语义（🔴 硬要求）：
- 键 `agent:lock:plan:<student_id>`；**SET NX EX 原子抢占**（TTL 必备，杜绝无过期锁）；
- **非阻塞**：抢不到立即 PlanLockError（无忙等/重试/静默降级）；
- **释放必须 CAS**（Lua：值==本人 token 才 DEL；他人/已过期锁绝不删）；
- **仅写路径**：只在 scenario.commit_plan 的 `Plan.objects.create` 临界区使用；
  读路径（agent_run / agent_confirm 不决策 / run_agent_demo 不 approve）**零触碰**。
依赖：复用既有 django_redis（CACHES['default']）＋标准库 uuid/contextlib——零新依赖；
配置：TTL 复用 settings.AGENT_CONFIG['LOCK_TTL']（=30s），探针可入参覆盖（不写回 settings）。
"""

import contextlib
import logging
from uuid import uuid4

from django.conf import settings
from django_redis import get_redis_connection

logger = logging.getLogger(__name__)

LOCK_KEY_PREFIX = "agent:lock:plan:"

# 释放必须 CAS：仅当值＝自己的 token 才删（防误删他人锁/防删已过期后被他人重取的锁）
_RELEASE_LUA = ("if redis.call('get', KEYS[1]) == ARGV[1] "
                "then return redis.call('del', KEYS[1]) else return 0 end")


class PlanLockError(RuntimeError):
    """目标考生正在被并发写入（抢锁失败）。"""


def lock_key(student_id):
    return "%s%s" % (LOCK_KEY_PREFIX, int(student_id))


def _ttl(ttl=None):
    v = int(ttl if ttl is not None else settings.AGENT_CONFIG["LOCK_TTL"])
    if v <= 0:
        raise PlanLockError("LOCK_TTL 非法：%r（必须 >0，禁止无过期锁）" % v)
    return v


def acquire_plan_lock(student_id, *, ttl=None, token=None):
    """SET NX EX 原子抢占；成功返回 token；失败**立即** PlanLockError（非阻塞）。"""
    conn = get_redis_connection("default")
    token = token or uuid4().hex
    t = _ttl(ttl)
    key = lock_key(student_id)
    ok = conn.set(key, token, nx=True, ex=t)
    if ok:
        logger.info("plan 锁已持有 key=%s ttl=%ss", key, t)
        return token
    raise PlanLockError("考生 %s 正在生成方案（锁 key=%s，TTL=%ss），请稍后重试"
                        % (int(student_id), key, t))


def release_plan_lock(student_id, token):
    """CAS 释放：仅本人 token 可删；非本人返回 False（**不抛**、绝不误删他人锁）。"""
    conn = get_redis_connection("default")
    return bool(conn.eval(_RELEASE_LUA, 1, lock_key(student_id), token))


@contextlib.contextmanager
def plan_lock(student_id, *, ttl=None):
    """上下文管理器：抢占→yield token→finally CAS 释放。"""
    token = acquire_plan_lock(student_id, ttl=ttl)
    try:
        yield token
    finally:
        release_plan_lock(student_id, token)