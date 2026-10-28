# -*- coding: utf-8 -*-
"""M4-B5：修复存量 RP 报告的 highlights（确定性剥离，不调 LLM）。

默认 dry-run：只统计与打印，不写库。
--apply      ：真正落库。
--flush-cache：顺带清 ai_analysis 模块缓存（否则旧报告命中缓存看不到新结果）。
"""

from django.core.management.base import BaseCommand

from ai_analysis.models import AnalysisRequest
from common.utils.CacheManager import CacheManager


def _norm(text):
    return ''.join((text or '').split())


class Command(BaseCommand):
    help = '修复存量 RP 报告中「亮点是正文子串」的问题（确定性剥离，不调用 LLM）'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='真正落库（默认 dry-run）')
        parser.add_argument('--flush-cache', action='store_true', help='落库后清 ai_analysis 缓存')

    def handle(self, *args, **options):
        apply_ = options['apply']
        qs = AnalysisRequest.objects.filter(request_type='RP').order_by('id')
        total = qs.count()
        dirty = 0
        removed_total = 0
        touched_ids = []

        for req in qs.iterator():
            data = req.result_data or {}
            content = data.get('content') or ''
            highlights = data.get('highlights') or []
            if not isinstance(highlights, list) or not highlights:
                continue
            content_norm = _norm(content)
            kept = [h for h in highlights if not (_norm(h) and _norm(h) in content_norm)]
            drop = len(highlights) - len(kept)
            if drop <= 0:
                continue
            dirty += 1
            removed_total += drop
            touched_ids.append(req.id)
            self.stdout.write(
                '  [%s] id=%s plan_id=%s type=%s  highlights %d -> %d'
                % ('APPLY' if apply_ else 'DRY', req.id,
                   (data.get('plan_id')), data.get('report_type'),
                   len(highlights), len(kept))
            )
            if apply_:
                data['highlights'] = kept
                req.result_data = data
                req.save(update_fields=['result_data'])

        self.stdout.write('')
        self.stdout.write('RP 总数 %d｜待修 %d 条｜共剔除 %d 条亮点｜模式=%s'
                          % (total, dirty, removed_total, 'APPLY' if apply_ else 'DRY-RUN'))
        if touched_ids:
            self.stdout.write('涉及 id: %s' % (', '.join(str(i) for i in touched_ids),))

        if apply_ and options['flush_cache']:
            CacheManager.clear_module('ai_analysis')
            self.stdout.write('已清 ai_analysis 模块缓存。')
        elif not apply_:
            self.stdout.write('（未落库。确认无误后加 --apply --flush-cache 执行）')
