"""Layout metadata and text recovery shared by the native parsers."""
from collections import defaultdict
from dataclasses import dataclass
from html.parser import HTMLParser
from statistics import mean
import io
import os
import warnings


def row_layout(values,columns,headers=()):
    """Cell offsets point at the exact serialized row, with its separators preserved."""
    values=list(values); cells=[]; offset=0
    for value,column in zip(values,columns):
        if value.strip():
            cells.append({'column':column,'start':offset,'end':offset+len(value),
                          'header':headers[column-1] if 0<column<=len(headers) else ''})
        offset+=len(value)+3
    return ' | '.join(values),cells


class VisibleEmail(HTMLParser):
    LINE={'p','div','li','br','h1','h2','h3','h4','blockquote','tr','hr','section','table'}
    HIDDEN={'script','style','head','noscript','template','iframe','svg'}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden=[]; self.parts=[]

    def handle_starttag(self,tag,attrs):
        if tag in self.HIDDEN: self.hidden.append(tag)
        if self.hidden: return
        if tag in self.LINE: self.parts.append('\n')
        if tag=='li': self.parts.append('• ')
        if tag in {'td','th'} and self.parts and self.parts[-1]!='\n': self.parts.append(' | ')

    def handle_endtag(self,tag):
        if self.hidden:
            if self.hidden[-1]==tag: self.hidden.pop()
        elif tag in self.LINE: self.parts.append('\n')

    def handle_data(self,data):
        if not self.hidden: self.parts.append(data)

    def paragraphs(self):
        return [' '.join(line.split()) for line in ''.join(self.parts).splitlines() if line.strip()]


@dataclass(frozen=True)
class OCRRegion:
    text: str
    bounds: tuple[int,int,int,int]
    confidence: float


def recognizer(image,lang,psm):
    import pytesseract
    data=pytesseract.image_to_data(image,lang=lang,config=f'--psm {psm}',output_type=pytesseract.Output.DICT,timeout=45)
    groups=defaultdict(list)
    for i,word in enumerate(data['text']):
        conf=float(data['conf'][i])
        if not word.strip() or conf<0: continue
        key=tuple(data[k][i] for k in ('block_num','par_num'))
        groups[key].append((str(word).strip(),conf,data['line_num'][i],data['left'][i],data['top'][i],data['width'][i],data['height'][i]))
    result=[]
    for words in groups.values():
        lines=defaultdict(list)
        for word,_,line,*_ in words: lines[line].append(word)
        text='\n'.join(' '.join(line) for line in lines.values())
        bounds=(min(w[3] for w in words),min(w[4] for w in words),max(w[3]+w[5] for w in words),max(w[4]+w[6] for w in words))
        result.append(OCRRegion(text,bounds,round(mean(w[1] for w in words),1)))
    return result


def ocr_regions(data,lang,max_pixels):
    from PIL import Image, ImageOps
    import pytesseract
    if os.getenv('TESSERACT_CMD'): pytesseract.pytesseract.tesseract_cmd=os.environ['TESSERACT_CMD']
    with warnings.catch_warnings():
        warnings.simplefilter('error',Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(data)) as im:
            frames=getattr(im,'n_frames',1)
            if frames>100: raise ValueError('Image frame limit')
            for n in range(frames):
                im.seek(n)
                if im.width*im.height>max_pixels: raise ValueError('Image pixel limit')
                frame=ImageOps.exif_transpose(im).convert('RGB')
                regions=recognizer(frame,lang,3)
                if not regions or mean(r.confidence for r in regions)<62:
                    trial=recognizer(ImageOps.autocontrast(ImageOps.grayscale(frame)),lang,11)
                    quality=lambda rows: sum(len(r.text)*max(0,r.confidence-35) for r in rows)
                    if quality(trial)>quality(regions): regions=trial
                yield frame.size,regions
