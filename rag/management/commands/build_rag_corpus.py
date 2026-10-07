import csv
import json
import re
import time
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core_data.models import AdmissionData, University

NATURE_MAP = dict(University.SCHOOL_NATURE_CHOICES)
LEVEL_MAP = dict(University.EDUCATION_LEVEL_CHOICES)

RE_WS = re.compile(r'\s+')
RE_PHONE = re.compile(r'1[3-9]\d{9}')
RE_IDCARD = re.compile(r'\d{15,18}[0-9Xx]')
RE_URL = re.compile(r'https?://\S+')
RE_NONNUM = re.compile(r'[^\d.]')


def clean_remarks(raw, limit=100):
    # remarks 清洗（M2-1 §四定稿）：URL/手机号/证件号脱敏，空白折叠，超长截断
    if not raw:
        return ""
    t = RE_URL.sub('[链接已脱敏]', str(raw))
    t = RE_PHONE.sub('[号码已脱敏]', t)
    t = RE_IDCARD.sub('[证件已脱敏]', t)
    t = RE_WS.sub(' ', t).strip()
    if len(t) > limit:
        t = t[:limit] + '…'
    return t


def to_num(raw, integer=False):
    # 字符串 -> 数值（失败 None，绝不编造）；原件另存，数值仅供 calc_gradient 取数
    if raw is None:
        return None
    s = RE_NONNUM.sub('', str(raw))
    if not s or s == '.':
        return None
    try:
        f = float(s)
    except ValueError:
        return None
    if integer and f.is_integer():
        return int(f)
    return round(f, 2)


class Command(BaseCommand):
    help = '生成 RAG 语料：逐条 AdmissionData -> 合成文本 + metadata 的 JSONL（只读库，只写文件）'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=None, help='仅处理前 N 条（按 id 升序）')
        parser.add_argument('--since-id', type=int, default=0, help='增量：仅处理 admission_data_id > 该值的行')
        parser.add_argument('--outdir', type=str, default=None, help='输出目录（默认 <BASE_DIR>/rag_corpus）')

    def handle(self, *args, **opts):
        t0 = time.time()
        limit = opts['limit']
        since = opts['since_id']
        base = Path(opts['outdir']) if opts['outdir'] else Path(settings.BASE_DIR) / 'rag_corpus'
        base.mkdir(parents=True, exist_ok=True)
        stamp = date.today().strftime('%Y%m%d')
        suffix = f'_since{since}' if since else ''
        out_path = base / f'admission_corpus_{stamp}{suffix}.jsonl'
        missing_path = base / f'missing_major_catalog_{stamp}{suffix}.csv'

        qs = (AdmissionData.objects
              .select_related('admission_major__admission_code__university', 'admission_major__major')
              .filter(id__gt=since)
              .order_by('id'))
        if limit:
            qs = qs[:limit]

        scanned = written = 0
        skips = {}
        slot_missing = {'rank': 0, 'all_scores': 0, 'planned': 0, 'tuition': 0}
        dist_year, dist_exam, dist_ct = {}, {}, {}
        seen_ids = set()
        missing_rows = []
        previews = []

        first = not out_path.exists()
        fh = open(out_path, 'w' if first else 'a', encoding='utf-8', newline='\n')
        if not first:
            fh.close()
            fh = open(out_path, 'w', encoding='utf-8', newline='\n')  # 同日期整文件重写，保证重跑幂等

        for d in qs.iterator():
            scanned += 1
            am = d.admission_major
            code = am.admission_code if am else None
            uni = code.university if code else None
            if am is None:
                skips['admission_major缺失'] = skips.get('admission_major缺失', 0) + 1
                continue
            if code is None or uni is None:
                skips['招生代码或院校缺失'] = skips.get('招生代码或院校缺失', 0) + 1
                continue
            if am.major_id is None:
                skips['专业目录挂空'] = skips.get('专业目录挂空', 0) + 1
                missing_rows.append([am.id, d.id, code.project_name, code.admission_year,
                                     code.exam_type, am.candidate_type, am.major_code])
                continue

            cat_display = am.get_candidate_type_display()
            major_name = am.major.major_name
            direction = (am.major_direction or '').strip()
            planned = (d.planned_enrollment or '').strip()
            highest = (d.highest_score or '').strip()
            lowest = (d.lowest_score or '').strip()
            average = (d.average_score or '').strip()
            rank = (d.admission_rank or '').strip()
            tuition = (d.tuition_fee or '').strip()
            remarks = clean_remarks(d.remarks)

            if not planned:
                slot_missing['planned'] += 1
            if not rank:
                slot_missing['rank'] += 1
            if not (highest or lowest or average):
                slot_missing['all_scores'] += 1
            if not tuition:
                slot_missing['tuition'] += 1

            head = (f"{uni.name}({NATURE_MAP.get(uni.school_nature, uni.school_nature)}"
                    f"·{LEVEL_MAP.get(uni.education_level, uni.education_level)}"
                    f"·{uni.region}{uni.city})")
            cat_phrase = cat_display if cat_display.startswith('面向') else f'面向{cat_display}'
            enroll = f"{code.admission_year}年 {code.project_name} {cat_phrase}考生"
            major_part = f"招收【{major_name}{'（' + direction + '）' if direction else ''}】"
            major_part += f"{planned}人" if planned else "专业"

            score_items = []
            trio = '/'.join(x for x in [f"最高{highest}" if highest else '',
                                         f"平均{average}" if average else '',
                                         f"最低{lowest}" if lowest else ''] if x)
            if trio:
                score_items.append(trio + '分')
            if rank:
                score_items.append(f"投档位次{rank}")
            if tuition:
                score_items.append(f"学费{tuition}")
            year_part = ("当年：" + '，'.join(score_items) + '。') if score_items else ''
            remark_part = f"备注：{remarks}" if remarks else ''

            text = ' '.join(x for x in [head, enroll, major_part, year_part, remark_part] if x)

            meta = {
                'admission_data_id': d.id,
                'admission_major_id': am.id,
                'university_id': uni.id,
                'admission_year': code.admission_year,
                'exam_type': code.exam_type,
                'candidate_type': am.candidate_type,
                'target_region': am.target_region or None,
                'admission_major_code': am.major_code,
                'planned_enrollment': planned,
                'highest_score': highest,
                'lowest_score': lowest,
                'average_score': average,
                'admission_rank': rank,
                'tuition_fee': tuition,
                'planned_enrollment_num': to_num(planned, integer=True),
                'highest_score_num': to_num(highest),
                'lowest_score_num': to_num(lowest),
                'average_score_num': to_num(average),
                'admission_rank_num': to_num(rank, integer=True),
                'tuition_fee_num': to_num(tuition),
                'university_name': uni.name,
                'major_name': major_name,
                'major_direction': direction or None,
                'candidate_type_display': cat_display,
                'project_name': code.project_name,
            }

            if d.id in seen_ids:
                continue  # 幂等防御：同一 admission_data_id 只产出一条
            seen_ids.add(d.id)
            fh.write(json.dumps({'admission_data_id': d.id, 'text': text, 'metadata': meta},
                                ensure_ascii=False) + '\n')
            written += 1

            dist_year[code.admission_year] = dist_year.get(code.admission_year, 0) + 1
            dist_exam[code.exam_type] = dist_exam.get(code.exam_type, 0) + 1
            dist_ct[am.candidate_type] = dist_ct.get(am.candidate_type, 0) + 1
            if len(previews) < 3:
                previews.append((d.id, text))

        fh.close()

        if missing_rows:
            with open(missing_path, 'w', encoding='utf-8-sig', newline='') as f:
                w = csv.writer(f)
                w.writerow(['admission_major_id', 'admission_data_id', 'project_name',
                            'admission_year', 'exam_type', 'candidate_type', 'major_code'])
                w.writerows(missing_rows)

        if scanned == 0:
            raise CommandError('无数据可处理（检查 --since-id / 数据库状态）')

        dur = time.time() - t0
        size = out_path.stat().st_size if out_path.exists() else 0
        self.stdout.write('====== build_rag_corpus 产出统计 ======')
        self.stdout.write(f'扫描行数: {scanned} | 写出记录: {written} | 去重id数: {len(seen_ids)}'
                          f' | 跳过: {skips if skips else "无"}')
        self.stdout.write(f'槽位缺失计数: {slot_missing}')
        self.stdout.write(f'按年份: {dict(sorted(dist_year.items()))}')
        self.stdout.write(f'按考试类型: {dist_exam}')
        self.stdout.write(f'考生类别Top10: {sorted(dist_ct.items(), key=lambda x: -x[1])[:10]}')
        self.stdout.write(f'耗时: {dur:.2f}s')
        self.stdout.write(f'输出: {out_path} ({size:,} bytes)')
        if missing_rows:
            self.stdout.write(f'专业目录挂空清单: {missing_path} ({len(missing_rows)} 行)')
        self.stdout.write('------ 前3条样例 ------')
        for rid, t in previews:
            self.stdout.write(f'[{rid}] ' + (t if len(t) <= 200 else t[:200] + '…'))
