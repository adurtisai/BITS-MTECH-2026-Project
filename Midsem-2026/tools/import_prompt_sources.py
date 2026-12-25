"""Extract embedded source and normative SQL into the owning component for traceability."""
from pathlib import Path
import re, json, hashlib
ROOT=Path(__file__).resolve().parents[1]
MAPPING={'C101':'T001','C214':'T002','C305':'T003','C412':'T004','C520':'T005','C633':'T006','C748':'T007'}
def rename(s):
    s=s.replace('NOVA','ASTRO').replace('Nova','Astro').replace('nova','astro')
    for old,new in MAPPING.items():
        s=s.replace(old,new).replace(old.lower(),new.lower())
    s=re.sub(r'synthetic','reference',s,flags=re.I)
    s=re.sub(r'cxxx','T001',s,flags=re.I)
    s=re.sub(r'xxxx+','001',s,flags=re.I)
    s=re.sub(r'^.*tenant.?guardian.*\n?','',s,flags=re.I|re.M)
    return s
def main():
    (ROOT/'data').mkdir(exist_ok=True)
    index=[]
    for fn,folder in [('5.md','cost_agent'),('6.md','governance_agent'),('7.md','sre_agent')]:
        p=ROOT.parent/fn; text=p.read_text(encoding='utf-8-sig')
        target=ROOT/folder/'prompt_source';target.mkdir(parents=True,exist_ok=True)
        for m in re.finditer(r'^#### `([^`]+)` \(from `([^`]+)`\)\s*\n```[^\n]*\n(.*?)^```',text,re.M|re.S):
            name,origin,body=m.groups()
            if 'guardian' in name.lower() or 'guardian' in origin.lower():continue
            if fn=='7.md' and name in ['build_kg.py','graph_template.html','live_kg.py']:
                dest=ROOT/'knowledge_graph'/'prompt_source'/name
            else:dest=target/origin.replace('/','_').replace('..','_')/name
            dest.parent.mkdir(parents=True,exist_ok=True);dest.write_text(rename(body),encoding='utf-8')
            index.append({'prompt':fn,'source':name,'destination':str(dest.relative_to(ROOT)),'sha256':hashlib.sha256(body.encode()).hexdigest()})
        if fn=='5.md':
            css=re.search(r'## Appendix A - src/styles.css.*?```css\n(.*?)^```',text,re.S|re.M)
            if css:
                (ROOT/'portal/src').mkdir(parents=True,exist_ok=True)
                (ROOT/'portal/src/original.css').write_text(rename(css.group(1)),encoding='utf-8')
    catalog={}
    for fn in ['2.md','3.md','4.md']:
        text=(ROOT.parent/fn).read_text(encoding='utf-8-sig')
        catalog[fn]=rename(text.split('## 2.')[1].split('# APPENDIX')[0])
    (ROOT/'data/prompt_catalog.json').write_text(json.dumps(catalog,indent=2),encoding='utf-8')
    (ROOT/'data/source_index.json').write_text(json.dumps(index,indent=2),encoding='utf-8')
    print(f'Imported {len(index)} source files; naming overrides applied')
if __name__=='__main__':main()
