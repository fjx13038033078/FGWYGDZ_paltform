"""有方向及单位的乘号尺寸；不以土方体积、裸数字猜宽深高。"""
import re
from decimal import Decimal

N=r'\d+(?:\.\d+)?'
U=r'(?:毫米|厘米|mm|cm|米|m)(?![A-Za-z²³23^])'
AX=r'(?:长度|宽度|深度|高度|长|宽|深|高)'
X=r'[×xX＊*]'
SCALE={'毫米':Decimal('.001'),'mm':Decimal('.001'),'厘米':Decimal('.01'),'cm':Decimal('.01'),'米':Decimal(1),'m':Decimal(1)}


def parse(text,subject):
    s=re.sub(r'\s+','',text or '')
    if not re.search(subject,s):return []
    candidates=[]
    pattern=r'(?P<axes>'+AX+r'(?:'+X+AX+r'){1,2})[）)]?(?:为|[：:=＝（(])*(?P<values>'+N+r'(?:'+U+r')?(?:'+X+N+r'(?:'+U+r')?){1,2})'
    for m in re.finditer(pattern,s,re.I):
        if not re.search(subject,s[max(0,m.start()-70):m.start()]):continue
        entities=list(re.finditer(r'沟渠|排水沟|道路|公路|路面|护坡|桥梁|小桥|桥涵|管涵|涵管|圆管涵',s[max(0,m.start()-70):m.start()]))
        if entities and not re.fullmatch(subject,entities[-1][0]):continue
        axes=re.split(X,m['axes']);parts=re.split(X,m['values'])
        if len(axes)!=len(parts):continue
        values=[];units=[]
        for part in parts:
            value=re.fullmatch('('+N+')('+U+')?',part,re.I)
            if not value:break
            values.append(Decimal(value[1]));units.append(value[2])
        if len(values)!=len(parts):continue
        shared=units[-1] if units[-1] and not any(units[:-1]) else None
        if any(u is None and shared is None for u in units):continue
        dims={axis[0]:float(v*SCALE[(u or shared).lower()]) for axis,v,u in zip(axes,values,units)}
        if len(dims)!=len(axes):continue
        candidates.append(dict(values=dims,notation=m[0],interpretation='按原文方向顺序及单位换算：'+'、'.join(k+'='+str(v)+'米' for k,v in dims.items())))
    # 明确沟渠断面只有两个边长时，两边均须>=1米，调换宽深不影响该条结果。
    if not candidates and re.search(subject,s):
        m=re.search(r'(?:矩形)?(?:净)?断面(?:尺寸|规格)?[为：:=＝（(]*('+N+')'+X+'('+N+')('+U+')[）)]?',s,re.I)
        if m and re.search(r'沟渠|排水沟',s):
            a,b=[float(Decimal(m[i])*SCALE[m[3].lower()]) for i in (1,2)]
            candidates.append(dict(values={'宽':a,'深':b},notation=m[0],interpretation=f'明确沟渠断面两边为{a:g}米×{b:g}米；按两边均≥1米核对'))
    return candidates
