# -*- coding: utf-8 -*-
"""按行号精确修补 分析包.py 的四处提取/裁剪缺陷。每处替换前断言原内容，防错位。"""
import io, re, sys

P = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航\分析包.py'
src = io.open(P, encoding='utf-8').read()
lines = src.split('\n')


def chk(n, must):
    if must not in lines[n - 1]:
        raise SystemExit('MISMATCH line %d: %r  (expected to contain %r)' % (n, lines[n - 1], must))


# ---- 1) viewport 截图也裁掉底部空白（行 300-305）
for n in range(300, 306):
    chk(n, '')
chk(301, 'p_vp, 1440, 900')
new_vp = [
    '    try:',
    '        if screenshot(exe, target, p_vp, 1440, 900):',
    '            try:',
    '                vo, vn = _trim_bottom_blank(p_vp)',
    '                if vo and vn and vn < vo:',
    '                    shot_meta["shot-viewport_trimmed"] = "%d -> %d px" % (vo, vn)',
    '            except Exception:',
    '                pass',
    '            shots.append("shot-viewport.png")',
    '        elif "shot-full.png" in shots and _crop_top(p_full, p_vp, 900):',
    '            shots.append("shot-viewport.png")',
    '            notes.append("shot-viewport.png 直接截图失败，已从长图顶部裁出（内容等同首屏）")',
]
lines[299:305] = new_vp
delta = len(new_vp) - 6
print('[1] viewport trim  OK  (lines %+d)' % delta)

# 行号整体后移，之后用偏移量修正
def L(n):
    return n + delta


# ---- 2) 导航：<a> 与 <button> 都抽（原 379-392 → 偏移后）
a, b = L(379), L(392)
chk(a, 'navs = []')
chk(b, 'break')
chk(a + 2, 'm2.group(1)')
new_nav = [
    '    navs = []',
    '    for _pat in (r"""(?is)<a\\b[^>]*>(.*?)</a>""",',
    '                 r"""(?is)<button\\b[^>]*>(.*?)</button>"""):',
    '        for m2 in re.finditer(_pat, dom):',
    '            t = _html.unescape(RE_ANY_TAG.sub("", m2.group(1))).strip()',
    '            t = re.sub(r"\\s+", " ", t)',
    '            if t and len(t) <= 30 and t not in navs:',
    '                navs.append(t)',
    '            if len(navs) >= 80:',
    '                break',
    '        if len(navs) >= 80:',
    '            break',
]
old_nav_len = b - a + 1
lines[a - 1:b] = new_nav
delta2 = len(new_nav) - old_nav_len
print('[2] nav a+button OK  (%d -> %d lines, %+d)' % (old_nav_len, len(new_nav), delta2))


def M(n):
    return n + delta + delta2


# ---- 3) README 双反引号（原 425）
n = M(425)
chk(n, '这是把 %s`%s`%s 这个系统')
lines[n - 1] = '    readme.append("这是把 `%s` 这个系统**当场抓下来的一份离线快照**。\\n" % title)'
print('[3] double-quote fix OK (line %d)' % n)

# ---- 4) README 截图说明：支持两张都裁（原 435-437）
n1, n3 = M(435), M(437)
chk(n1, 'readme.append("6. 截图')
chk(n3, 'shot-full_trimmed')
lines[n1 - 1:n3] = [
    '        _trimmed = [v for k, v in shot_meta.items() if k.endswith("_trimmed")]',
    '        readme.append("6. 截图（**先看图，最省 token**）：%s%s。" % (',
    '            "、".join("`%s`" % s for s in shots),',
    '            "（底部空白已自动裁掉：%s）" % "；".join(_trimmed) if _trimmed else ""))',
]
print('[4] README shot note OK (lines %d-%d)' % (n1, n3))

# ---- 5) 最后插入 _norm_api 辅助函数（放在 RE_BLANK 之后）
anchor = 'RE_BLANK = re.compile(r"\\n{3,}")'
if anchor not in '\n'.join(lines):
    raise SystemExit('anchor RE_BLANK not found')
helper = '''

def _norm_api(u):
    """归一化接口路径：保留查询参数名、清空具体值。
    避免 x.split("?")[0] 把 /api/mat?q=&p= 这类"带搜索/分页"的证据静默丢掉。"""
    if not u:
        return u
    base, sep, qs = u.partition("?")
    if not sep:
        return u
    keys = []
    for kv in qs.split("&"):
        k = kv.split("=")[0].strip()
        if k and k not in keys:
            keys.append(k)
    return base + ("?" + "&".join(k + "=" for k in keys) if keys else "")
'''
out = '\n'.join(lines).replace(anchor, anchor + helper, 1)

# ---- 6) 两处 split("?")[0] -> _norm_api(x)
cnt = out.count('apis.add(x.split("?")[0])')
if cnt != 2:
    raise SystemExit('expected 2 occurrences of split("?")[0], got %d' % cnt)
out = out.replace('apis.add(x.split("?")[0])', 'apis.add(_norm_api(x))')
print('[5] _norm_api inserted + %d call sites rewired' % cnt)

io.open(P, 'w', encoding='utf-8', newline='\n').write(out)
print('\nWROTE %s  (%d bytes)' % (P, len(out.encode('utf-8'))))
