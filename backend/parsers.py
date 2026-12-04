"""Native, provenance-preserving parsers. Never execute document macros or formulas."""
from __future__ import annotations
import csv, io, os, re, shutil, subprocess, tempfile, zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from email import policy
from email.parser import BytesParser
from statistics import median
from xml.etree import ElementTree as ET
from document_layout import VisibleEmail, ocr_regions, row_layout

PARSER_VERSION='layout-v6'
PRICE_HEADER=re.compile(r'\b(?:unit price|total cost|total price|unit cost|daily rate|hourly rate|price per unit|cost per unit)\b', re.I)
ACCEPTANCE_HEADING=re.compile(r'\bacceptance criteria\b.*:\s*$', re.I)
USER_STORY_HEADING=re.compile(r'^user stor(?:y|ies)\s+(?:\d+|[A-Z]+-\d+)\s*[:.\-]',re.I)
SHEET_DOCUMENT_HEADING=re.compile(r'^(?:appendix|annex|attachment)\b|\b(?:rfp|rfq|rfi|tender|bid)\s*(?:no\b|number\b|reference\b|id\b)',re.I)
MAX_FILE = 40 * 1024**2
MAX_EXPANDED = 300 * 1024**2
MAX_MEMBERS = 4000
MAX_BLOCKS = 60000
MAX_PIXELS = 40_000_000
OFFICE = {'.docx','.xlsx','.xlsm','.pptx'}
IMAGES = {'.png','.jpg','.jpeg','.tiff','.tif','.bmp','.webp'}
SUPPORTED = OFFICE | IMAGES | {'.pdf','.doc','.xls','.ppt','.txt','.md','.csv','.tsv','.eml'}

@dataclass
class Block:
    locator: str
    text: str
    kind: str = 'text'
    method: str = 'native'
    context: str = ''
    meta: dict = field(default_factory=dict)

@dataclass
class Parsed:
    blocks: list[Block] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    def add(self, loc, text, kind='text', method='native', context='', **meta):
        raw=str(text); text=raw.strip(); leading=len(raw)-len(raw.lstrip())
        if text:
            # Non-silent, overlapping subdivision of very large paragraphs/cells.
            for start in range(0, len(text), 5800):
                if len(self.blocks)>=MAX_BLOCKS: raise ValueError('Block limit exceeded')
                low,high=max(0,start-200),min(len(text),start+5800)
                offset=low+leading
                props=meta.copy()
                if 'cells' in props:
                    props['cells']=[{**c,'start':max(0,c['start']-offset),'end':min(high-low,c['end']-offset)}
                                    for c in props['cells'] if c['start']<high+leading and c['end']>offset]
                if low or high<len(text): props['source_char_start']=offset
                self.blocks.append(Block(loc if len(text)<=5800 else f'{loc}; chars {low+1}-{high}',text[low:high],kind,method,context,props))

    def table(self,loc,values,columns=None,headers=(),context='',**meta):
        values=[str(x if x is not None else '') for x in values]
        text,cells=row_layout(values,columns or range(1,len(values)+1),headers)
        if cells: self.add(loc,text,'table',context=context,cells=cells,**meta)
    def warn(self, msg):
        if msg not in self.warnings: self.warnings.append(msg)


def safe_zip(data):
    z = zipfile.ZipFile(io.BytesIO(data))
    try:
        items = z.infolist()
        if len(items)>MAX_MEMBERS or sum(i.file_size for i in items)>MAX_EXPANDED: raise ValueError('Archive expansion limit exceeded')
        seen=set()
        for i in items:
            name=i.filename.replace('\\','/'); p=PurePosixPath(name)
            if p.is_absolute() or '..' in p.parts or re.match(r'^[A-Za-z]:',name) or (i.external_attr>>16)&0o170000==0o120000 or i.flag_bits&1: raise ValueError('Unsafe or encrypted archive member')
            if name.casefold() in seen: raise ValueError('Duplicate archive paths')
            seen.add(name.casefold())
        return z
    except Exception:
        z.close(); raise


def unpack(name, data):
    """One ZIP level, no filesystem extraction, unsupported members explicitly returned."""
    if Path(name).suffix.lower() != '.zip': return [(name,data)]
    with safe_zip(data) as z:
        files=[i for i in z.infolist() if not i.is_dir()]
        if len(files)>250: raise ValueError('Maximum 250 files per ZIP')
        return [(i.filename, z.read(i) if i.file_size<=MAX_FILE else None) for i in files]


def decode(data):
    if data.startswith((b'\xff\xfe',b'\xfe\xff')): return data.decode('utf-16')
    if b'\x00' in data: raise ValueError('Binary content is not plain text')
    try: return data.decode('utf-8-sig')
    except UnicodeDecodeError: return data.decode('cp1252')


def section_level(text):
    match=re.match(r'^(\d+(?:\.\d+)*)(?:[.)])?\s+\D',text)
    if match and len(text)<=105: return min(6,match[1].count('.')+1)
    return None


def push_heading(headings,level,text):
    for old in list(headings):
        if old>=level: del headings[old]
    headings[level]=' '.join(text.split())


def pdf_layout(page):
    from pymupdf import TEXTFLAGS_DICT, TEXT_PRESERVE_IMAGES
    native=[]; sizes=[]
    for block in page.get_text('dict',flags=TEXTFLAGS_DICT & ~TEXT_PRESERVE_IMAGES)['blocks']:
        if block['type']!=0: continue
        lines=[]; spans=[]
        for line in block['lines']:
            items=line['spans']; lines.append(''.join(s['text'] for s in items)); spans.extend(items)
        text='\n'.join(lines).strip()
        if not text: continue
        sizes.extend(s['size'] for s in spans if len(s['text'].strip())>=8)
        native.append((block['bbox'],text,spans))
    if not native: return [],False
    typical=median(sizes) if sizes else 10
    left=[]; right=[]; spanning=[]; split=page.rect.x0+page.rect.width/2
    for row in native:
        x0,_,x1,_=row[0]
        (left if x1<split+page.rect.width*.045 and x0<split-page.rect.width*.18 else
         right if x0>split-page.rect.width*.035 else spanning).append(row)
    columns=len(left)>=3 and len(right)>=3 and any(len(x[1])>=80 for x in left) and any(len(x[1])>=80 for x in right)
    order=lambda row:(round(row[0][1]/4),row[0][0])
    if columns:
        ordered=[]; remaining=left+right
        for separator in sorted(spanning,key=order):
            before=[row for row in remaining if row[0][1]<separator[0][1]]
            ordered.extend(sorted(before,key=lambda row:(row in right,order(row))))
            ordered.append(separator); remaining=[row for row in remaining if row not in before]
        ordered.extend(sorted(remaining,key=lambda row:(row in right,order(row))))
    else: ordered=sorted(native,key=order)
    output=[]
    for bbox,text,spans in ordered:
        numbered=section_level(text)
        styled=spans and max(s['size'] for s in spans)>=typical*1.12 and len(text)<=105 and '\n' not in text
        bold=spans and all(s.get('flags',0)&16 for s in spans if s['text'].strip()) and len(text.split())<=9 and '\n' not in text
        level=numbered if numbered and (styled or bold) else 1 if (styled or bold) and not re.search(r'[:.!?]$',text) else None
        output.append((bbox,text,level))
    # PDF engines sometimes split one wrapped sentence into adjacent physical blocks.
    # Join only unfinished text with nearby, non-heading, non-list continuation text.
    joined=[]
    for bbox,text,level in output:
        if joined and not level:
            old_bbox,old_text,old_level=joined[-1]
            tail=old_text.rstrip(' \u200b\n')
            head=text.lstrip(' \u200b\n')
            unfinished=(tail.count('(')>tail.count(')') or tail.count('“')>tail.count('”'))
            starts_list=bool(re.match(r'(?:[●•○◦▪‣*]|[-–]\s|\d+[.)]\s)',head))
            gap=bbox[1]-old_bbox[3]
            near=-3<=gap<=max(5,typical*.75) and abs(bbox[0]-old_bbox[0])<=40
            if not old_level and head and near and not starts_list and (unfinished or (
                    head[0].islower() and not re.search(r'[.!?:;]$',tail))):
                union=(min(old_bbox[0],bbox[0]),min(old_bbox[1],bbox[1]),max(old_bbox[2],bbox[2]),max(old_bbox[3],bbox[3]))
                joined[-1]=(union,old_text+'\n'+text,None)
                continue
        joined.append((bbox,text,level))
    return joined,columns


def excel_merges(data):
    from openpyxl.utils.cell import range_boundaries
    found={}
    with safe_zip(data) as z:
        for filename in z.namelist():
            if not re.fullmatch(r'xl/worksheets/sheet\d+\.xml',filename): continue
            with z.open(filename) as raw:
                ranges=[]
                for _,el in ET.iterparse(raw,events=('end',)):
                    if el.tag.endswith('}mergeCell'): ranges.append((el.attrib['ref'],range_boundaries(el.attrib['ref'])))
                    el.clear()
            if ranges: found[filename]=ranges
    return found


def docx_rows(table):
    for row in table.rows:
        cells=[]; seen=set()
        for col,cell in enumerate(row.cells,1):
            if cell._tc in seen: continue
            seen.add(cell._tc); cells.append((col,cell))
        header=bool(row._tr.xpath('./w:trPr/w:tblHeader'))
        yield cells,header


def parse(name: str, data: bytes, *, ocr=True, tables=True, lang=None, embedded_ocr=True) -> Parsed:
    ext=Path(name).suffix.lower(); lang=lang or os.getenv('OCR_LANG','eng'); p=Parsed()
    if ext not in SUPPORTED: raise ValueError(f'Unsupported format {ext or "(none)"}')
    if not data or len(data)>MAX_FILE: raise ValueError('Empty file or size limit exceeded')
    if ext in OFFICE:
        with safe_zip(data): pass
    def image(data,loc,embedded=True):
        if not ocr or (embedded and not embedded_ocr): p.warn(f'{loc}: image not OCR processed'); return
        try:
            for frame,((width,height),regions) in enumerate(ocr_regions(data,lang,MAX_PIXELS),1):
                for j,region in enumerate(regions,1):
                    p.add(f'{loc}; frame {frame}; region {j}',region.text,'image','ocr',bbox=list(region.bounds),
                          image_size=[width,height],frame=frame,ocr_confidence=region.confidence)
                if not regions: p.warn(f'{loc}; frame {frame}: OCR returned no text')
                elif any(r.confidence<62 for r in regions): p.warn(f'{loc}; frame {frame}: low-confidence OCR regions need review')
            p.warn(f'{loc}: visual layout/diagram semantics require manual review')
        except Exception as e: p.warn(f'{loc}: image OCR failed ({type(e).__name__})')
    if ext == '.pdf':
        import pymupdf as fitz
        with fitz.open(stream=data,filetype='pdf') as doc:
            if doc.needs_pass: raise ValueError('Password-protected PDF')
            if len(doc)>1500: raise ValueError('PDF page limit exceeded')
            if doc.embfile_count(): p.warn('PDF contains embedded attachments; upload separately')
            headings={}; last_table=[]
            for i,page in enumerate(doc,1):
                loc=f'Page {i}'; layout,columns=pdf_layout(page); text='\n'.join(line for _,line,_ in layout)
                first_block=len(p.blocks)
                try: raster_areas=[fitz.Rect(info['bbox']) & page.rect for info in page.get_image_info()]
                except (ValueError,RuntimeError): raster_areas=[]
                large=[rect for rect in raster_areas if rect.get_area()>page.rect.get_area()*.16]
                weak=len(text.strip())<50 or text.count('\ufffd')>max(2,len(text)*.02)
                clips=[page.rect] if weak else sorted(large,key=lambda rect:-rect.get_area())[:3]
                for bbox,body,level in layout:
                    if level: push_heading(headings,level,body)
                    p.add(loc,body,'heading' if level else 'text',context=' / '.join(headings.values()),bbox=[round(v,2) for v in bbox],page=i,
                          reading_order='columns' if columns else 'position',section_level=level)
                if large: p.warn(f'{loc}: raster/diagram content requires visual review')
                if len(large)>3 and not weak: p.warn(f'{loc}: additional image regions need manual review')
                if clips and not ocr: p.warn(f'{loc}: OCR candidate not processed')
                if ocr:
                    native=re.sub(r'\s+',' ',text).casefold()
                    for clip in clips:
                        try:
                            dpi=min(220,int(72*(MAX_PIXELS/max(1,clip.get_area()))**.5))
                            pix=page.get_pixmap(dpi=dpi,alpha=False,clip=clip)
                            (_, _),regions=next(ocr_regions(pix.tobytes('png'),lang,MAX_PIXELS))
                            if not regions and weak: p.warn(f'{loc}: OCR returned no text')
                            for region in regions:
                                if ' '.join(region.text.split()).casefold() in native: continue
                                bounds=[round(((pix.x if j%2==0 else pix.y)+v)*72/dpi,2) for j,v in enumerate(region.bounds)]
                                p.add(loc,region.text,'page','ocr',context=' / '.join(headings.values()),page=i,bbox=bounds,ocr_confidence=region.confidence)
                                if region.confidence<62: p.warn(f'{loc}: low-confidence OCR regions need review')
                        except Exception as e: p.warn(f'{loc}: OCR failed ({type(e).__name__})')
                if len(p.blocks)==first_block: p.warn(f'{loc}: no readable text')
                if tables and text.strip():
                    try:
                        page_tables=[]
                        for ti,t in enumerate(page.find_tables().tables,1):
                            rows=t.extract(); names=list(t.header.names or [])
                            previous=next((names_ for width,names_ in last_table if width==t.col_count),[])
                            header=' | '.join(str(x or '') for x in names)
                            context=' / '.join(x for x in (' / '.join(headings.values()),header) if x)
                            header_locator=f'{loc}; table {ti}; row 1' if rows and not t.header.external and [' '.join(str(x or '').split()) for x in rows[0]]==[' '.join(str(x or '').split()) for x in names] else ''
                            for ri,row in enumerate(rows,1):
                                geometry=t.rows[ri-1].cells
                                header_row=ri==1 and not t.header.external and [' '.join(str(x or '').split()) for x in row]==[' '.join(str(x or '').split()) for x in names]
                                p.table(f'{loc}; table {ti}; row {ri}',row,headers=names,context=context,table_header=header_row,
                                      bbox=list(t.rows[ri-1].bbox),page=i,header_names=names,header_external=t.header.external,
                                      governing_locators=[header_locator] if header_locator and not header_row else [],
                                      possible_previous_page_header=previous if not t.header.external else [],
                                      merged_or_blank_columns=[k+1 for k,cell in enumerate(geometry) if cell is None])
                            page_tables.append((t.col_count,names))
                        last_table=page_tables
                    except Exception as e: p.warn(f'{loc}: table detection failed ({type(e).__name__})')
                else: last_table=[]
    elif ext=='.docx':
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph
        doc=Document(io.BytesIO(data))
        def walk(parent, prefix, headings):
            list_parent=''
            list_stack={}
            last_list_id=None
            last_list_loc=''
            last_list_intro=False
            nested_parent=''
            enclosing_id=None
            for n,el in enumerate(parent,1):
                loc=f'{prefix}; block {n}'
                if el.tag.endswith('}p'):
                    par=Paragraph(el,doc)
                    style=par.style.name if par.style else ''
                    level=re.fullmatch(r'Heading (\d+)',style)
                    numbering=el.pPr.numPr if el.pPr is not None else None
                    list_id=numbering.numId.val if numbering is not None and numbering.numId is not None else None
                    list_level=numbering.ilvl.val if numbering is not None and numbering.ilvl is not None else 0
                    is_list=list_id is not None or style.startswith('List')
                    if not par.text.strip(): continue
                    if not is_list:
                        list_stack={}
                        last_list_id=None
                        last_list_intro=False
                        nested_parent=''
                        list_parent=loc if ACCEPTANCE_HEADING.search(par.text) else ''
                    if is_list and nested_parent and list_id==enclosing_id: nested_parent=''
                    if is_list and list_id!=last_list_id and last_list_intro:
                        nested_parent=last_list_loc; enclosing_id=last_list_id
                    parent_loc=next((list_stack[k] for k in sorted(list_stack,reverse=True) if k<list_level),None)
                    links=[x for x in (list_parent,parent_loc or nested_parent) if x]
                    notes=[f"word/{tag}notes.xml; id {ref.get('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}id')}"
                           for tag in ('foot','end') for ref in el.xpath(f'.//w:{tag}noteReference')]
                    if level or style=='Title': push_heading(headings,int(level[1]) if level else 0,par.text)
                    p.add(loc,par.text,'heading' if level or style=='Title' or loc==list_parent or USER_STORY_HEADING.match(par.text) else 'text',
                          context=' / '.join(headings.values()),
                          **({'note_locators':notes} if notes else {}),
                          **({'governing_locators':links,'acceptance_list':bool(list_parent),'list_level':list_level} if is_list else {}))
                    if is_list:
                        list_stack={k:v for k,v in list_stack.items() if k<list_level}
                        list_stack[list_level]=loc
                        last_list_id=list_id; last_list_loc=loc
                        last_list_intro=bool(re.search(r'(?:[:/]|\b(?:for|such as|including|the following))\s*$',par.text,re.I))
                elif el.tag.endswith('}tbl'):
                    list_parent=''; list_stack={}; last_list_id=None; last_list_intro=False; nested_parent=''
                    tab=Table(el,doc)
                    header=[]; header_locator=''
                    for r,(cells,is_header) in enumerate(docx_rows(tab),1):
                        row_text=' | '.join(cell.text for _,cell in cells)
                        inferred_header=r==1 and len(cells)>1 and sum(bool(re.fullmatch(
                            r'id|description|deliverable|acceptance|acceptance criteria|requirements?|priority|response|units?',
                            cell.text.strip(),re.I)) for _,cell in cells)>=2
                        p.table(f'{loc}; table row {r}',[cell.text for _,cell in cells],[col for col,_ in cells],
                                headers=header[-1].split(' | ') if header else [],context=' / '.join([*headings.values(),*header]),
                                column_positions=[col for col,_ in cells],explicit_header=is_header,table_header=is_header or inferred_header,
                                governing_locators=[header_locator] if header_locator and not (is_header or inferred_header) else [])
                        if is_header or inferred_header:
                            header.append(row_text); header_locator=f'{loc}; table row {r}'
                        for col,cell in cells:
                            nested=[part for part in cell._tc if part.tag.endswith('}tbl')]
                            if nested: walk(nested,f'{loc}; row {r}; cell {col}',headings.copy())
        walk(doc.element.body,'Body',{})
        for n,s in enumerate(doc.sections,1):
            for label,obj in [('header',s.header),('footer',s.footer),('first header',s.first_page_header),('first footer',s.first_page_footer),('even header',s.even_page_header),('even footer',s.even_page_footer)]:
                if not obj.is_linked_to_previous: walk(obj._element,f'Section {n}; {label}',{})
        with safe_zip(data) as z:
            for f in z.namelist():
                if f.startswith('word/media/') and Path(f).suffix.lower() in IMAGES: image(z.read(f),f)
                elif f.startswith('word/embeddings/'): p.warn('Embedded Office objects require separate upload')
                elif f in ('word/footnotes.xml','word/endnotes.xml','word/comments.xml'):
                    root=ET.fromstring(z.read(f))
                    for k,node in enumerate(root,1):
                        note_id=node.get('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}id',str(k))
                        p.add(f'{f}; id {note_id}',' '.join(t.text or '' for t in node.iter() if t.tag.endswith('}t')),'note')
            xml=z.read('word/document.xml')
            if b'w:txbxContent' in xml or b'<w:ins ' in xml or b'<w:del ' in xml: p.warn('Text boxes/tracked revisions may require manual review')
    elif ext in ('.xlsx','.xlsm'):
        from openpyxl import load_workbook
        from openpyxl.utils import get_column_letter
        w=load_workbook(io.BytesIO(data),read_only=True,data_only=False,keep_links=False)
        v=load_workbook(io.BytesIO(data),read_only=True,data_only=True,keep_links=False)
        merges_by_sheet=excel_merges(data)
        try:
            if ext=='.xlsm': p.warn('Macros not executed; cached values may be stale')
            for s in w:
                if s.max_row and s.max_column and s.max_row*s.max_column>2_000_000: raise ValueError(f'Sheet {s.title} exceeds cell limit')
                if s.sheet_state!='visible': p.warn(f'Sheet {s.title} is hidden; included for review')
                headers=[]; column_headers={}; price_columns={}; header_locator=''; cells=0; gap=True
                merges=merges_by_sheet.get(s._worksheet_path.lstrip('/'),[])
                merge_starts={}
                for name,(c0,r0,c1,r1) in merges: merge_starts.setdefault(r0,[]).append((name,c0,r1,c1))
                live_merges=[]
                for r,(row,cache) in enumerate(zip(s.iter_rows(),v[s.title].iter_rows()),1):
                    cells+=len(row)
                    if cells>2_000_000: raise ValueError('Worksheet cell limit')
                    values=[]; cell_labels={}
                    for j,c in enumerate(row,1):
                        if c.value is None: continue
                        val=str(c.value)
                        cell_labels[j]=val
                        if c.data_type=='f':
                            cached=cache[j-1].value if j<=len(cache) else None
                            val=f'{val} [cached: {cached if cached is not None else "UNAVAILABLE"}]'
                            if cached is None: p.warn(f'Sheet {s.title}: formulas without cached values')
                        if getattr(c,'number_format','General')!='General': val+=f' [format: {c.number_format}]'
                        values.append(f'{get_column_letter(j)}{r}={val}')
                    live_merges=[entry for entry in live_merges if entry[2]>=r]
                    live_merges.extend((name,col,end,cell_labels.get(col,'')) for name,col,end,_ in merge_starts.get(r,[]))
                    if values:
                        txt=' | '.join(values)
                        header_like=(gap or len(headers)<2) and all(len(x.split())<=5 for x in cell_labels.values()) and not any(re.search(r'\b(?:shall|must|required)\b',x,re.I) for x in cell_labels.values())
                        if gap: headers=[]; column_headers={}; price_columns={}; header_locator=''
                        named_header=header_like and sum(bool(re.fullmatch(r'(?:id|control|requirement|requirement description|description|priority|status|comments?|response|criteria|category|value|units?)',v,re.I)) for v in cell_labels.values())>=2
                        pricing_header={j:val for j,val in cell_labels.items() if PRICE_HEADER.fullmatch(val.strip())}
                        named_header=named_header or bool(header_like and pricing_header and len(cell_labels)>=2)
                        context=' / '.join([s.title,*headers[-2:],*(entry[3] for entry in live_merges if entry[3] and entry[1] not in cell_labels)])
                        locator=f'Sheet {s.title}; row {r}'
                        empty_price_columns=[label for col,label in price_columns.items() if col not in cell_labels]
                        row_meta={'sheet_state':s.sheet_state,'merged_ranges':[entry[0] for entry in live_merges],
                                  'blank_response_columns':empty_price_columns,
                                  'governing_locators':[header_locator] if header_locator else []}
                        merged_title=len(cell_labels)==1 and any(c1>c0 for _,c0,_,c1 in merge_starts.get(r,[]))
                        document_title=r<=3 and len(cell_labels)==1 and any(
                            SHEET_DOCUMENT_HEADING.search(label) and not re.search(r'\b(?:shall|must|required)\b',label,re.I)
                            for label in cell_labels.values())
                        if document_title:
                            p.add(locator,txt,'heading',context=context,**row_meta)
                        elif header_like and (merged_title or named_header):
                            p.add(f'Sheet {s.title}; row {r}',txt,'heading',context=context,**row_meta)
                            headers.append(txt[:1200])
                            if named_header:
                                column_headers=cell_labels.copy(); price_columns=pricing_header; header_locator=locator
                        else:
                            names=[column_headers.get(j,'') for j in range(1,max(column_headers,default=0)+1)]
                            p.table(f'Sheet {s.title}; row {r}',values,list(cell_labels),headers=names,context=context,**row_meta)
                        gap=False
                    else: gap=True
        finally: w.close(); v.close()
        with safe_zip(data) as z:
            for f in z.namelist():
                if f.startswith('xl/media/') and Path(f).suffix.lower() in IMAGES: image(z.read(f),f)
                if f.startswith('xl/embeddings/'): p.warn('Embedded spreadsheet objects require separate upload')
            if any(f.startswith('xl/charts/') for f in z.namelist()): p.warn('Chart semantics require manual review')
            if merges_by_sheet: p.warn('Merged cell ranges present; verify header associations')
    elif ext=='.pptx':
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE_TYPE
        d=Presentation(io.BytesIO(data))
        def shapes(items,loc,title,heading):
            indexed=sorted(enumerate(items,1),key=lambda pair:(pair[1].top,pair[1].left))
            for n,s in indexed:
                l=f'{loc}; shape {n}'
                if s.shape_type==MSO_SHAPE_TYPE.GROUP: shapes(s.shapes,l,title,heading)
                if s.has_text_frame: p.add(l,s.text,'heading' if s.shape_id==heading else 'text',context=title,position=[s.left,s.top,s.width,s.height])
                if s.has_table:
                    header=''
                    header_locator=''
                    for r,row in enumerate(s.table.rows,1):
                        cells=[(j,c.text) for j,c in enumerate(row.cells,1) if not c.is_spanned]
                        header_row=(r==1 and s.table.first_row and sum(bool(text.strip()) for _,text in cells)>=2
                                    or any(re.search(r'\bstakeholders?\b\s*[↓:]',text,re.I) for _,text in cells))
                        if header_row:
                            header=' | '.join(c.text for c in row.cells)
                            header_locator=f'{l}; row {r}'
                        p.table(f'{l}; row {r}',[text for _,text in cells],[j for j,_ in cells],headers=header.split(' | ') if header else [],
                                context=title,governing_locators=[header_locator] if header_locator and not header_row else [],
                                merged_columns=[j for j,c in enumerate(row.cells,1) if c.is_merge_origin or c.is_spanned],
                                table_header=header_row or sum(bool(text.strip()) for _,text in cells)==1 and r==1,
                                stakeholder_matrix=bool(re.search(r'\bstakeholders?\b',header,re.I)))
                if s.shape_type==MSO_SHAPE_TYPE.PICTURE: image(s.image.blob,l)
                if s.has_chart: p.warn(f'{l}: chart requires manual review')
        for n,s in enumerate(d.slides,1):
            title=s.shapes.title
            title_text=title.text if title else ''
            shapes(s.shapes,f'Slide {n}',title_text,title.shape_id if title else None)
            if s.has_notes_slide and s.notes_slide.notes_text_frame: p.add(f'Slide {n}; speaker notes',s.notes_slide.notes_text_frame.text,'note',context=title_text)
    elif ext in IMAGES:
        image(data,'Image',embedded=False)
    elif ext in ('.csv','.tsv'):
        t=decode(data); reader=csv.reader(io.StringIO(t),delimiter='\t' if ext=='.tsv' else ','); header=[]
        for n,row in enumerate(reader,1):
            values=[f'{i}={v}' for i,v in enumerate(row,1)]
            p.table(f'Row {n}',values,headers=header,context=' | '.join(header))
            if n==1 and all(0<len(v.split())<=4 and all(c.isalpha() or c.isspace() for c in v) for v in row): header=row
    elif ext in ('.txt','.md'):
        headings={}
        for n,line in enumerate(decode(data).splitlines(),1):
            heading=re.match(r'^\s*(#{1,6})\s+(.+)',line) if ext=='.md' else None
            if heading: push_heading(headings,len(heading[1]),heading[2])
            p.add(f'Line {n}',line,'heading' if heading else 'text',context=' / '.join(headings.values()))
    elif ext=='.eml':
        m=BytesParser(policy=policy.default).parsebytes(data)
        for k in ('Subject','From','To','Cc','Date','Message-ID'): p.add(f'Email {k}',m.get(k,''),'metadata')
        body=m.get_body(preferencelist=('plain','html'))
        if body:
            ctx=str(m.get('Subject',''))
            if body.get_content_type()=='text/html':
                html=VisibleEmail(); html.feed(body.get_content()); html.close()
                for n,text in enumerate(html.paragraphs(),1): p.add(f'Email HTML; text line {n}',text,method='html_text',context=ctx)
                p.warn('Email HTML was read as visible text; verify tables and quoted threads against the original')
            else: p.add('Email body',body.get_content(),context=ctx)
        else: p.warn('No readable email body')
        if list(m.iter_attachments()): p.warn('Email attachments must be uploaded separately')
    elif ext=='.xls':
        import xlrd
        w=xlrd.open_workbook(file_contents=data,on_demand=True)
        try:
            for s in w.sheets():
                if s.nrows*s.ncols>2_000_000: raise ValueError('Legacy sheet cell limit')
                for r in range(s.nrows): p.add(f'Sheet {s.name}; row {r+1}',' | '.join(f'{j+1}={v}' for j,v in enumerate(s.row_values(r)) if v!=''),'table')
            p.warn('Legacy XLS values only; formulas and formatting require manual review')
        finally: w.release_resources()
    elif ext in ('.doc','.ppt'):
        # Explicit opt-in for a legacy converter: use only trusted files or an isolated worker.
        if os.getenv('ENABLE_LEGACY_CONVERSION')!='1': raise ValueError('Legacy conversion disabled; enable only in isolated/trusted environment')
        exe=os.getenv('SOFFICE_PATH') or shutil.which('soffice')
        if not exe: raise ValueError('LibreOffice unavailable')
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); src=root/('input'+ext); src.write_bytes(data); target='.docx' if ext=='.doc' else '.pptx'
            subprocess.run([exe,f'-env:UserInstallation={(root/"profile").as_uri()}','--headless','--convert-to',target[1:],'--outdir',td,str(src)],check=True,timeout=120,capture_output=True)
            out=root/('input'+target)
            p=parse(out.name,out.read_bytes(),ocr=ocr,tables=tables,lang=lang,embedded_ocr=embedded_ocr)
            p.warn('Legacy conversion: locators refer to converted representation; verify fidelity')
    if not p.blocks: p.warn('No readable content extracted')
    return p
