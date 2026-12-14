"""Pure alignment helpers adapted from CARD_Full; no database or file access."""

import re

from array import array

CODON = {
 'TTT':'F','TTC':'F','TTA':'L','TTG':'L','CTT':'L','CTC':'L','CTA':'L','CTG':'L',
 'ATT':'I','ATC':'I','ATA':'I','ATG':'M','GTT':'V','GTC':'V','GTA':'V','GTG':'V',
 'TCT':'S','TCC':'S','TCA':'S','TCG':'S','CCT':'P','CCC':'P','CCA':'P','CCG':'P',
 'ACT':'T','ACC':'T','ACA':'T','ACG':'T','GCT':'A','GCC':'A','GCA':'A','GCG':'A',
 'TAT':'Y','TAC':'Y','TAA':'*','TAG':'*','CAT':'H','CAC':'H','CAA':'Q','CAG':'Q',
 'AAT':'N','AAC':'N','AAA':'K','AAG':'K','GAT':'D','GAC':'D','GAA':'E','GAG':'E',
 'TGT':'C','TGC':'C','TGA':'*','TGG':'W','CGT':'R','CGC':'R','CGA':'R','CGG':'R',
 'AGT':'S','AGC':'S','AGA':'R','AGG':'R','GGT':'G','GGC':'G','GGA':'G','GGG':'G'}

COMP = str.maketrans('ACGTN', 'TGCAN')

def is_dna(s):
    s = s.upper().replace('U', 'T')
    return bool(s) and (set(s) <= set('ACGTN'))

def translate(nt):
    nt = nt.upper().replace('U', 'T')
    return ''.join(CODON.get(nt[i:i + 3], 'X') for i in range(0, len(nt) - 2, 3))

def six_frames(nt):
    nt = nt.upper().replace('U', 'T')
    rc = nt.translate(COMP)[::-1]
    out = []
    for s in (nt, rc):
        for f in range(3):
            out.append(translate(s[f:]))
    return out

def kmers(s, k):
    return {s[i:i + k] for i in range(len(s) - k + 1)} if len(s) >= k else set()

def align_map(ref, q, match=2, mis=-1, gap=-2):
    """半全局对齐（首/尾空位自由），返回 (mapping, ident_rate, alen)。
    mapping: 参考序列 1-based 位置 -> 查询序列 1-based 位置（仅对齐上的列）。"""
    n, m = len(q), len(ref)
    if n == 0 or m == 0:
        return {}, 0.0, 0
    scores = [array('i', [0]) * (m + 1) for _ in range(n + 1)]
    ptr = [bytearray(m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        qi = q[i - 1]; row = scores[i]; prow = scores[i - 1]; pr = ptr[i]
        for j in range(1, m + 1):
            d = prow[j - 1] + (match if qi == ref[j - 1] else mis)
            u = prow[j] + gap
            l = row[j - 1] + gap
            if d >= u and d >= l:
                row[j] = d; pr[j] = 0
            elif u >= l:
                row[j] = u; pr[j] = 1
            else:
                row[j] = l; pr[j] = 2
    best, bi, bj = -1, 0, 0
    last = scores[n]
    for j in range(1, m + 1):
        if last[j] > best:
            best, bi, bj = last[j], n, j
    for i in range(1, n + 1):
        v = scores[i][m]
        if v > best:
            best, bi, bj = v, i, m
    i, j, mapping, ident, alen = bi, bj, {}, 0, 0
    while i > 0 and j > 0:
        d = ptr[i][j]
        if d == 0:
            if q[i - 1] == ref[j - 1]:
                ident += 1
            mapping[j] = i
            alen += 1; i -= 1; j -= 1
        elif d == 1:
            i -= 1
        else:
            j -= 1
    return mapping, (ident / alen if alen else 0.0), alen

SINGLE = re.compile(r'([A-Za-z*])(\d+)(Ter|\*|[A-Za-z])')

FS = re.compile(r'([A-Za-z])(\d+)fs')

def parse_tokens(raw):
    """把 CARD 的位点字符串拆成 [(kind,pos,ref,mut)]。
    kind: single | nonsense | frameshift。忽略 co-dependent 里的序列号。"""
    out = []
    for p in re.split(r'[+,]', raw or ''):
        p = p.strip()
        if not p:
            continue
        m = SINGLE.fullmatch(p)
        if m:
            ref = m.group(1).upper(); pos = int(m.group(2)); mut = m.group(3)
            mut = '*' if mut.lower() == 'ter' else mut.upper()
            out.append(('nonsense' if mut == '*' else 'single', pos, ref, mut))
            continue
        m = FS.fullmatch(p)
        if m:
            out.append(('frameshift', int(m.group(2)), m.group(1).upper(), None))
    return out

def _classify(rec, q, mapping):
    """对单个参考基因的策展位点逐一判读。返回 (variants, warn)。"""
    variants, n_ref_ok, n_checked = [], 0, 0
    for raw, pt in rec['mutations']:
        for kind, pos, ref, mut in parse_tokens(raw):
            ent = {'record': raw, 'parameter_type': pt, 'kind': kind,
                   'pos': pos, 'ref': ref, 'mut': mut, 'qres': None, 'call': None}
            if pos not in mapping:
                ent['call'] = 'no_align'
                variants.append(ent)
                continue
            qidx = mapping[pos] - 1
            qres = q[qidx] if 0 <= qidx < len(q) else None
            ent['qres'] = qres
            n_checked += 1
            if qres == ref:
                n_ref_ok += 1
            if kind == 'single':
                ent['call'] = 'mutant' if qres == mut else ('wildtype' if qres == ref else 'other')
            elif kind == 'nonsense':
                ent['call'] = 'mutant' if qres == '*' else ('wildtype' if qres == ref else 'other')
            else:
                ent['call'] = 'frameshift_manual'
            variants.append(ent)
    warn = None
    if n_checked >= 4 and n_ref_ok / n_checked < 0.5:
        warn = '位点编号与参考序列一致性低(%d/%d)，可能编号体系不同，请人工核对' % (n_ref_ok, n_checked)
    return variants, warn

def _diff(rec, q, mapping):
    """扫描对齐区内所有"与参考不同"的位置（候选变异），并标注是否为策展耐药位点。"""
    ref = rec['sequence']
    cur = {}
    for raw, pt in rec['mutations']:
        for kind, pos, r, m in parse_tokens(raw):
            cur.setdefault(pos, []).append(raw)
    diffs = []
    for rpos in sorted(mapping):
        qi = mapping[rpos] - 1
        if not (0 <= qi < len(q)):
            continue
        rr, qq = ref[rpos - 1], q[qi]
        if rr != qq:
            diffs.append({'pos': rpos, 'ref': rr, 'qres': qq,
                          'curated': rpos in cur, 'records': sorted(set(cur.get(rpos, [])))})
    return diffs

def sw_local(a, b, match=2, mis=-1, gap=-2):
    """返回 (score, identity, align_len, qcov)。小规模局部比对，带回溯。"""
    n, m = len(a), len(b)
    if n == 0 or m == 0:
        return 0, 0.0, 0, 0.0
    # 只保留分数与回溯方向，用两行无法回溯，简单用全矩阵
    import array
    score = [[0] * (m + 1) for _ in range(n + 1)]
    best = (0, 0, 0)
    for i in range(1, n + 1):
        ai = a[i - 1]
        row = score[i]; prow = score[i - 1]
        for j in range(1, m + 1):
            s = prow[j - 1] + (match if ai == b[j - 1] else mis)
            u = prow[j] + gap
            l = row[j - 1] + gap
            v = s if s >= u and s >= l else (u if u >= l else l)
            if v < 0:
                v = 0
            row[j] = v
            if v > best[0]:
                best = (v, i, j)
    # 从最佳点回溯
    sc, i, j = best
    if sc == 0:
        return 0, 0.0, 0, 0.0
    ident = alen = 0
    while i > 0 and j > 0 and score[i][j] > 0:
        cur = score[i][j]
        d = score[i - 1][j - 1]
        u = score[i - 1][j]
        l = score[i][j - 1]
        if cur == d + (match if a[i - 1] == b[j - 1] else mis):
            if a[i - 1] == b[j - 1]:
                ident += 1
            alen += 1; i -= 1; j -= 1
        elif cur == u + gap:
            i -= 1
        elif cur == l + gap:
            j -= 1
        else:
            break
    return sc, (ident / alen if alen else 0.0), alen, (alen / n if n else 0.0)
