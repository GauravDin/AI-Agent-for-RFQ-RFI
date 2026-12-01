"""Evidence-first extraction. Short model responses select from complete source segments."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Literal

from pydantic import Field

from ai import Category, FactType, ModelError, PROMPT_VERSION, Strict, estimate_tokens, norm

PLAN_VERSION = 12
DUTY = r'(?:is|are|remains?|be)\s+(?:under\s+(?:an?\s+)?obligation|obligated)'
STRONG = re.compile(r'\b(?:must|shall|mandatory|required|is to be|are to be|'+DUTY+r')\b', re.I)
OPTIONAL = re.compile(r'\b(?:optional|may|nice to have|recommended|preferred|encouraged|desirable)\b', re.I)
MARKERS = re.compile(r'\b(?:should|need(?:s|ed)?|obligation|deliver|provide|submit|include|exclude|scope|assum\w+|deadline|support|allow|ensure|comply|retain|within|penalt\w+|warrant\w+|no later|at least|respond|confirm)\b|\?|\d\s*[%°₹$€]', re.I)
GUARD = re.compile(r"\b(?:not|never|no|without|unless|except|only|until|subject to|if|when|whenever|where available|provided that|at least|at most|during|before|after|upon|prior to|in the event of|in case of|from receipt)\b|\bpost(?=[- ]\w+[^,\n]{0,60},)|\b\w+n['’]t\b", re.I)
QUANTITY = re.compile(r'(?<!\w)(?:[₹$€£]\s*)?\d[\d,]*(?:\.\d+)?(?:\s?(?:[%°]|kg\b|ms\b|mm\b|cm\b|GB\b|TB\b|days?\b|hours?\b|minutes?\b|months?\b|years?\b|seconds?\b))?', re.I)
BOUNDARY = re.compile(r'\n\s*\n|\n(?=\s*(?:[●•○◦▪‣*]|[-–]\s|\(?\d{1,3}[.)]\s))|(?<=;)\s+|(?<=[!?])\s+(?=[A-Z])|(?<=[A-Za-z]{3}\.)\s+(?=[A-Z])|\s+(?=(?i:and\s+(?:must|shall|should|may)\b))')
BULLET = re.compile(r'^\s*(?:[●•○◦▪‣*]|[-–](?=\s)|\(?\d{1,3}[.)](?=\s))\s*')
NON_OBLIGATIONS = {'objective','assumption','document_metadata','clarification','evaluation','risk'}
EXAMPLE = re.compile(r'^\s*(?:[●•○◦▪‣*-]\s*\u200b?\s*)?[“"‘\']')
CONTEXT_TYPES = {'objectives':'objective','success metrics':'evaluation','evaluation criteria':'evaluation','assumptions':'assumption','exclusions':'exclusion'}
MANDATE = re.compile(r'\b(?:shall|must|is mandatory|are mandatory|is required|are required|mandatory|required (?:before|by|for|within)|is to be|are to be|'+DUTY+r')\b',re.I)
ACTION = r'send|supply|submit|provide|attach|maintain|include|retain|ensure|deliver|complete|use|support|enforce|confirm|prepare|offer|allow|implement|report|mask|encrypt|record|monitor|verify|test|track|install|schedule|notify'
IMPERATIVE = re.compile(r'^(?:do not|never|'+ACTION+r')\b',re.I)
COORDINATED = re.compile(r'(?<=,)\s+(?=(?:'+ACTION+r')\b)',re.I)
TABLE_DIRECTIVE = re.compile(r'\b(?:to\s+(?:'+ACTION+r')|notify\s+\w+|to be\s+(?:sent|completed|provided|delivered|submitted))\b',re.I)
TABLE_PREFIX = re.compile(r'^\s*(?:[A-Z]{1,4}[0-9]+|[0-9]+)=')
CELL_DIRECTIVE = re.compile(r'\b(?:shall|must|should|not allowed|is required|will be able to|is excluded|is optional|is prohibited)\b',re.I)
DEPENDENT = re.compile(r'^(?:and\b|or\b|or else\b|only\b|unless\b|except\b|for (?:each|all)\b|within\b|thereof\b|such as\b|including\b|previously\b|as (?:stated|specified)\b)',re.I)
CLAUSE = re.compile(r'\b(?:shall|must|should|may|cannot|will|(?:is|are|be)\s+(?:required|allowed|excluded|expected|optional)|'+DUTY+r')\b',re.I)
FUNCTIONAL_SECTION = re.compile(r'\b(?:functional|technical|system|service|performance)\s+requirements?\b',re.I)
CAPABILITY = r'detects|filters|reads|routes|assigns|creates|extracts|validates|remembers|understands|suggests|recommends|records|blocks|accepts|rejects|provides|enforces|displays|sends'
CAPABILITY_LEAD = re.compile(r'^(?:(?:'+ACTION+r'|\w+(?:ifies|izes|ates))\b|(?:[\w-]+\s+){0,5}(?:'+CAPABILITY+r')\b)',re.I)
TABLE_LABEL = re.compile(r'(?:id|no\.?|section|description|deliverables?|acceptance(?: criteria)?|criteria|requirements?|condition|priority|status|category|value|quantity|units?|notes?|comments?|response)',re.I)

INSTRUCTIONS = (
    'Classify atomic bid facts using numbered text rows. Return row i, type, and category if clear. '
    'Use quote only to select a smaller exact contiguous clause from its row; keep numbers, negation, conditions and units. '
    'Multiple clauses in one row can have different exact quotes. Use aux only for other numbered rows essential as evidence. '
    'Select valid primary row numbers only. Context rows only support primary facts. Skip headings, introductions, examples and fragments. '
    'Retain a capability with its own subject and action even when followed by a colon and illustrative examples. '
    'For table cells use the row or column context to resolve the actor, operation and units; do not emit labels as facts. '
    'Distinguish scope, objectives and measured targets from obligations. Preserve restrictions and negative requirements. '
    'Never mark objectives or examples mandatory. '
    'A named functional requirement, concrete in-scope capability or imperative can be an implicit obligation. '
    'Retain exclusions, assumptions, clarifications, deadlines, deliverables, acceptance criteria, commercial and legal terms. '
    'Do not add facts. Omit narrative and examples.'
)


class Selection(Strict):
    i: int = Field(ge=1)
    type: FactType
    category: Category = 'other'
    quote: str | None = Field(default=None,min_length=3,max_length=2200)
    aux: list[int] = Field(default_factory=list,max_length=3)


class Selections(Strict):
    items: list[Selection] = Field(max_length=48)


class Verdicts(Strict):
    unsupported: list[int] = Field(max_length=48)
    ambiguous: list[int] = Field(default_factory=list,max_length=48)


@dataclass(frozen=True)
class Segment:
    key: str
    block_id: str
    text: str
    context: str
    hint: str
    method: str
    locator: str
    kind: str = 'text'
    start: int = 0
    raw: str = ''
    cell: int | None = None
    siblings: str = ''
    confidence: float | None = None


def local_text(text):
    return TABLE_PREFIX.sub('',BULLET.sub('',text).strip('\u200b ')).strip()


def structural_hint(text,kind,meta):
    lead=local_text(text)
    if kind=='heading' or meta.get('table_header'): return 'heading'
    if kind=='metadata': return 'metadata'
    if kind=='table':
        labels=[local_text(cell) for cell in text.split(' | ') if cell.strip()]
        if len(labels)>=2 and all(TABLE_LABEL.fullmatch(label) for label in labels): return 'heading'
    if EXAMPLE.match(text): return 'example'
    if len(lead.split())<=5 and lead.endswith(':') and not CLAUSE.search(lead): return 'fragment'
    if not re.search(r'[^\W\d_]',lead): return 'fragment'
    if STRONG.search(text): return 'strong'
    if MARKERS.search(text) or OPTIONAL.search(text) or IMPERATIVE.match(lead) or BULLET.match(text) or kind=='table': return 'candidate'
    return 'contextual'


def bound(text,raw):
    pattern=r'\s+'.join(re.escape(word) for word in text.split())
    return re.search(pattern,raw) if pattern else None


def cell_slices(text,cells):
    """Split multi-action rows while accounting for label and qualifier cells as context."""
    if len(cells)<2: return []
    strong=[i for i,c in enumerate(cells) if CELL_DIRECTIVE.search(local_text(text[c['start']:c['end']]))
            or TABLE_DIRECTIVE.search(local_text(text[c['start']:c['end']]))]
    if len(strong)<2: return []
    return [(c, i in strong) for i,c in enumerate(cells)]


def atomic_clauses(text):
    lead=BULLET.sub('',text).lstrip('\u200b ')
    lead=re.sub(r'^[\w /-]{2,30}:\s*','',lead)
    if IMPERATIVE.match(lead) and not GUARD.search(lead):
        return COORDINATED.split(text)
    return [text]


def segments(blocks):
    result=[]
    for b in blocks:
        raw=b['text']; kind=b.get('kind','text'); meta=b.get('meta',{}); context=b.get('context','')
        cells=cell_slices(raw,meta.get('cells',[])) if kind=='table' and not meta.get('table_header') else []
        sections=[(raw[c['start']:c['end']],c,candidate) for c,candidate in cells] if cells else [
            (part,None,True) for part in ([raw] if kind in ('table','heading','metadata') else [clause for region in BOUNDARY.split(raw) for clause in atomic_clauses(region)])]
        row_labels=' | '.join(local_text(raw[c['start']:c['end']]) for c,candidate in cells if not candidate)
        cursor=0
        for part,cell,candidate in sections:
            if not part.strip(): continue
            at=cell['start'] if cell else raw.find(part,cursor)
            if at<0: at=raw.find(part)
            cursor=max(cursor,at+len(part))
            while part:
                stop=len(part) if len(part)<=840 else part.rfind(' ',550,840)
                if stop<=0: stop=840
                original=part[:stop]; text=norm(original)
                if text:
                    hint=structural_hint(text,kind,meta) if candidate else 'table_context'
                    section=' / '.join(x for x in (context,str(cell.get('header','')).strip() if cell else '') if x)
                    result.append(Segment(str(len(result)),b['id'],text,section,hint,b.get('method','native'),b['locator'],kind,
                                          max(0,at),original,cell.get('column') if cell else None,row_labels,meta.get('ocr_confidence')))
                if stop==len(part): break
                cut=part.rfind(' ',max(0,stop-100),stop)
                take=cut+1 if cut>=0 else stop
                part=part[take:]; at+=take
    return result


def plan(parts,context,output):
    budget=min(1050,max(420,context-output-1280))
    groups=[]; current=[]; cost=0; previous=''; root=''
    for p in parts:
        size=estimate_tokens(p.text)+24
        if p.context!=previous: size+=estimate_tokens(p.context[-160:])
        if p.siblings: size+=estimate_tokens(p.siblings[:140])
        section=p.context.split(' / ',1)[0] if p.context else root
        if current and (cost+size>budget or len(current)>=11 or (root and section!=root and len(current)>=5)):
            groups.append(current); current=[]; cost=0
        current.append(p.key); cost+=size; previous=p.context; root=section
    if current: groups.append(current)
    return groups


def surrounding(parts,keys):
    current={int(key) for key in keys}; selected=[]
    for n in sorted(current):
        for i in (n-1,n+1):
            if 0<=i<len(parts) and i not in current and i not in selected: selected.append(i)
    start=min(current)
    for i in range(start-1,max(-1,start-11),-1):
        if parts[i].hint=='heading' and i not in selected:
            selected.append(i); break
    return [parts[i] for i in selected[:4]]


def payload(primary,auxiliary):
    rows=[]; lookup={}; previous=None
    for p,aux in [*((p,False) for p in primary),*((p,True) for p in auxiliary)]:
        i=len(lookup)+1; lookup[i]=(p,aux)
        row={'i':i,'text':p.text}
        if aux: row['context_only']=True
        if p.context and p.context!=previous: row['section']=p.context[-180:]
        if p.siblings: row['row_context']=p.siblings[:150]
        if p.hint in ('strong','heading'): row['hint']=p.hint
        rows.append(row); previous=p.context
    return rows,lookup


def compare_tags(text,regex):
    return tuple(sorted(re.sub(r'[\s,]+','',x.casefold()) for x in regex.findall(text)))


def explicit_mandate(text):
    # Conditional language such as "if required" alone does not establish a mandate.
    clean=re.sub(r'\b(?:if|where|as|when)\s+(?:expressly\s+)?(?:required|mandatory)\b','',text,flags=re.I)
    clean=re.sub(r'\b(?:not\s+(?:required|mandatory|obligated|under (?:an? )?obligation)|may\s+be\s+(?:required|obligated|under (?:an? )?obligation))\b','',clean,flags=re.I)
    return bool(MANDATE.search(clean) or re.search(r'\|\s*(?:[A-Z]+\d+=)?(?:mandatory|required)\s*$',clean,re.I))


def classification(p,text,proposed):
    last=re.sub(r'^\s*\d+(?:\.\d+)*[.)]?\s*','',p.context.split(' / ')[-1]).casefold().strip(': ')
    lead=BULLET.sub('',text).lstrip('\u200b ')
    raw=BULLET.sub('',p.text).lstrip('\u200b ')
    if raw.casefold().startswith(('risk:','risks:')): return 'risk'
    if raw.casefold().startswith(('objective:','goals:','statement of intent:')): return 'objective'
    if last in CONTEXT_TYPES: return CONTEXT_TYPES[last]
    if re.match(r'^mitigation:',raw,re.I) and proposed in NON_OBLIGATIONS: return 'requirement'
    if re.search(r'\b(?:excluded from scope|out of scope)\b',lead,re.I): return 'exclusion'
    if proposed in {'requirement','scope','objective','specification'} and re.search(r'\b(?:is prohibited|are prohibited|must not|shall not|do not|(?:'+DUTY+r')\s+(?:not to|to not))\b',lead,re.I): return 'constraint'
    if proposed in NON_OBLIGATIONS and p.kind=='table' and TABLE_DIRECTIVE.search(lead) and not re.search(r'\b(?:objective|aim|goal|metric)\b',raw,re.I):
        return 'requirement'
    if proposed in NON_OBLIGATIONS-{'risk','document_metadata','assumption','clarification'} and FUNCTIONAL_SECTION.search(p.context):
        if CAPABILITY_LEAD.match(lead) or (CLAUSE.search(lead) and not EXAMPLE.match(text)):
            return 'requirement'
    if proposed in NON_OBLIGATIONS and re.search(r'\brequirements?\b',last) and re.match(r'^[\w /-]{2,35}:\s*\S',raw) and (QUANTITY.search(lead) or GUARD.search(lead) or re.search(r'\bwithin\b',lead,re.I)):
        return 'specification'
    if proposed in NON_OBLIGATIONS and (explicit_mandate(text) or IMPERATIVE.match(lead) or OPTIONAL.search(lead)):
        if re.search(r'\b(?:submit|submission)\b',text,re.I): return 'submission'
        if re.search(r'\b(?:deliver|delivery|deliverable|handover)\b',text,re.I): return 'deliverable'
        return 'requirement'
    return proposed


CONTEXT_ONLY={'heading','example','fragment','table_context'}


def evidence_for(part,quote):
    evidence={'block_id':part.block_id,'quote':quote,'document_id':'','locator':part.locator,'method':part.method}
    exact=bound(quote,part.raw) if part.raw else None
    if exact: evidence.update(start=part.start+exact.start(),end=part.start+exact.end())
    if part.cell is not None: evidence['column']=part.cell
    return evidence


def loses_fidelity(quote,source):
    if any(compare_tags(quote,rule)!=compare_tags(source,rule) for rule in (QUANTITY,GUARD)):
        return True
    # A quote can retain the conditional marker and still drop its qualifier.
    last_guard=list(GUARD.finditer(source))
    return bool(last_guard and source[last_guard[-1].start():].rstrip(' .;:') not in quote)


def make_item(choice,lookup,model):
    if choice.i not in lookup: return None,'out_of_scope_row'
    if lookup[choice.i][1]: return None,None  # Context rows are processed in their own primary batch.
    p=lookup[choice.i][0]
    if p.hint in CONTEXT_ONLY: return None,None
    if any(i not in lookup for i in choice.aux): return None,'invalid_context_reference'
    quote=norm(choice.quote or p.text)
    if quote not in p.text or len(quote)<3: return None,'invalid_citation'
    all_parts=[p]+[lookup[i][0] for i in dict.fromkeys(choice.aux) if i!=choice.i]
    if p.siblings:
        row_context=[x for x,_ in lookup.values() if x.block_id==p.block_id and x.hint=='table_context' and x not in all_parts]
        all_parts.extend(row_context[:max(0,4-len(all_parts))])
    used=quote
    flags=[]
    # Recover the original clause when a narrower quote drops quantities or conditions.
    if quote!=p.text and loses_fidelity(quote,p.text):
        flags.append('short_quote_loses_quantity_or_condition'); used=p.text
    if explicit_mandate(p.text) and not explicit_mandate(used):
        flags.append('short_quote_loses_mandate'); used=p.text
    if used!=p.text and len(local_text(used).split())<=5 and CLAUSE.search(p.text) and not CLAUSE.search(used):
        flags.append('fragment_expanded_to_source'); used=p.text
    if DEPENDENT.match(local_text(used)) and not CLAUSE.search(used):
        anchors=[x for x,_ in lookup.values() if x.key.isdigit() and p.key.isdigit() and int(x.key)==int(p.key)-1
                 and x.hint not in CONTEXT_ONLY|{'metadata'} and (not p.context or not x.context or x.context==p.context)]
        if anchors and anchors[0] not in all_parts: all_parts.append(anchors[0])
        if len(all_parts)==1: return None,'unresolved_context_fragment'
        flags.append('dependent_clause_review')
    if p.method=='ocr': flags.append('ocr_source')
    if p.confidence is not None and p.confidence<62: flags.append('low_confidence_ocr')
    if all_parts[1:]: flags.append('context_resolution')
    kind='document_metadata' if p.hint=='metadata' else classification(p,used,choice.type)
    if kind!=choice.type: flags.append('classification_adjusted_from_source')
    if re.search(r'\b(?:not required|not mandatory|optional|nice to have|desirable|preferred)\b',used,re.I) and not explicit_mandate(used):
        mandatory='no'
    elif kind not in NON_OBLIGATIONS and explicit_mandate(used): mandatory='yes'
    else: mandatory='unknown'
    # Keep the extracted statement literal. Supplementary evidence has its own citation.
    statement=local_text(used) or used
    evidence=[evidence_for(x,used if x is p else x.text) for x in all_parts]
    return dict(type=kind,category=choice.category,statement=statement,mandatory=mandatory,priority='unknown',
                evidence=evidence,ambiguity='',review='pending',disposition='pending_review',owner='',response='',rationale='',
                uncertainty='review_required' if flags else 'unverified',verification_flags=flags,
                evidence_verification='source_exact',source_segment=p.key,source_context=p.context,
                model=model,prompt_version=PROMPT_VERSION),None


def extract_selection(model,primary,auxiliary=(),*,recall=False,reason=False,prior=None):
    eligible=[p for p in primary if p.hint not in CONTEXT_ONLY]
    if not eligible: return [],[]
    rows,index=payload(eligible,[*auxiliary,*[p for p in primary if p.hint in CONTEXT_ONLY]])
    task=INSTRUCTIONS
    data={'rows':rows}
    if recall:
        task=('Independently check every primary row for missed bid facts. Look for implicit constraints, quantities, exceptions, dates, '
              'condition-dependent duties and separate actions in cells. Skip examples and bare labels. '+INSTRUCTIONS)
    predicted=min(model.output, max(320, 130+85*len(primary))+(200 if reason else 0))
    result=model.generate(Selections,task,data,think=reason,output=predicted)
    items=[]; rejected=[]
    for choice in result.items:
        corrected=False
        quote=norm(choice.quote or '')
        if len(quote)>=12 and (choice.i not in index or (not index[choice.i][1] and quote not in index[choice.i][0].text)):
            exact=[i for i,(part,aux) in index.items() if not aux and quote in part.text]
            if len(exact)==1:
                choice=choice.model_copy(update={'i':exact[0]}); corrected=True
        item,error=make_item(choice,index,model.model)
        if error:
            p=index.get(choice.i,(None,False))[0]
            rejected.append({'reason':error,'statement':choice.quote or '', 'segment':p.key if p else None})
        elif item:
            if corrected:
                item['verification_flags'].append('row_reference_corrected_by_exact_quote'); item['uncertainty']='review_required'
            items.append(item)
    return items,rejected


def recall_targets(parts,items,rejected):
    covered=defaultdict(list)
    for item in items: covered[item['source_segment']].append(item['statement'])
    supported={item['source_segment'] for item in items if item['type'] not in NON_OBLIGATIONS}
    rejected_ids={item.get('segment') for item in rejected}
    targets=[]
    for p in parts:
        if p.hint in CONTEXT_ONLY: continue
        weak_coverage=(p.hint=='strong' and len(p.text)>160 and not any(norm(s) in p.text and len(s)>len(p.text)*.7 for s in covered[p.key]))
        implicit=not covered[p.key] and (p.kind=='note' or DEPENDENT.match(local_text(p.text)) or re.search(r'\b(?:will be|to be|avoided|restricted|subject to|provided that)\b',p.text,re.I))
        functional=FUNCTIONAL_SECTION.search(p.context) and classification(p,p.text,'objective')=='requirement'
        if p.key in rejected_ids or implicit or (functional and p.key not in supported) or (p.hint in ('strong','candidate') and (not covered[p.key] or weak_coverage)):
            targets.append(p)
    return targets


def needs_human_coverage(part):
    lead=BULLET.sub('',part.text).lstrip('\u200b ')
    functional=FUNCTIONAL_SECTION.search(part.context) and classification(part,part.text,'objective')=='requirement'
    return (part.hint not in CONTEXT_ONLY and (part.hint=='strong' or IMPERATIVE.match(lead) or functional)
            and classification(part,part.text,'requirement') not in NON_OBLIGATIONS)


def verify_semantics(model,items,parts):
    # No additional inference is needed for a literal standalone clause without ambiguity signals.
    by_key={p.key:p for p in parts}
    selected=[item for item in items if set(item['verification_flags']) & {'context_resolution','row_reference_corrected_by_exact_quote','dependent_clause_review'}]
    for start in range(0,len(selected),4):
        sample=selected[start:start+4]
        data=[{'i':i,'type':item['type'],'mandatory':item['mandatory'],'statement':item['statement'],
               'evidence':[e['quote'][:420] for e in item['evidence']],
               'source':by_key[item['source_segment']].text[:600], 'section':item['source_context'][-150:]} for i,item in enumerate(sample,1)]
        verdicts=model.generate(Verdicts,'Check whether the cited source entails each numbered fact and its classification. Return unsupported row numbers and ambiguous row numbers. Flag examples, missing actors or conditions, incompatible units, and strengthened obligations.',data,output=210)
        invalid=set(verdicts.unsupported)
        unclear=set(verdicts.ambiguous)
        if not (invalid|unclear)<=set(range(1,len(sample)+1)): raise ModelError('Semantic verifier returned unknown row numbers','schema_error')
        for i,item in enumerate(sample,1):
            item['evidence_verification']='semantic_review_required' if i in invalid|unclear else 'model_supported'
            if i in invalid|unclear:
                item['verification_flags'].append('semantic_verifier_flagged' if i in invalid else 'semantic_context_ambiguous'); item['uncertainty']='review_required'


def canonical(text):
    return re.sub(r'[^\w%₹$€£]+',' ',text.casefold()).strip()


def modal_canonical(text):
    return canonical(re.sub(r'\b(?:must|shall|is required to|are required to)\b','shall',local_text(text),flags=re.I))


def scope_key(item):
    return canonical(item.get('source_context',''))


def same_source_scope(a,b,item,old):
    # A native PDF line and a detected table row can describe the same passage on the same page.
    if canonical(local_text(a['quote']))==canonical(local_text(b['quote'])):
        plain,table=(a['locator'],b['locator']) if '; table ' in b['locator'] else (b['locator'],a['locator'])
        if re.fullmatch(r'Page \d+',plain) and table.startswith(plain+'; table '): return True
    if scope_key(item)!=scope_key(old) and scope_key(item) and scope_key(old): return False
    if a['block_id']==b['block_id']:
        return a.get('column')==b.get('column') or 'column' not in a or 'column' not in b
    if a['locator']==b['locator']:
        return a.get('column')==b.get('column')
    if (a.get('column') is not None or b.get('column') is not None or
        re.search(r'\b(?:row|cell|slide|section|block)\s+\d+',a['locator']+' '+b['locator'],re.I)):
        return False
    return bool(scope_key(item) and scope_key(item)==scope_key(old))


def duplicate_of(item,existing):
    text=canonical(local_text(item['statement'])); modal=modal_canonical(item['statement'])
    for old in existing:
        other=canonical(local_text(old['statement']))
        if not old.get('evidence'): continue
        if any(compare_tags(item['statement'],r)!=compare_tags(old['statement'],r) for r in (QUANTITY,GUARD)): continue
        a=item['evidence'][0]; b=old['evidence'][0]
        if not same_source_scope(a,b,item,old): continue
        same_parts=len(item['evidence'])==len(old['evidence']) and all(canonical(x['quote'])==canonical(y['quote']) for x,y in zip(item['evidence'][1:],old['evidence'][1:]))
        if not same_parts: continue
        if text==other and (a['block_id']==b['block_id'] or canonical(local_text(a['quote']))==canonical(local_text(b['quote']))):
            return old,'exact'
        if item['type']!=old['type'] or item['mandatory']!=old['mandatory']: continue
        if len(text)>25 and modal==modal_canonical(old['statement']): return old,'semantic'
        if len(text)>35 and SequenceMatcher(None,text,other,autojunk=False).ratio()>=.90:
            return old,'possible'
    return None,None


def historical_duplicate_flags(records):
    groups=defaultdict(list)
    for row in records:
        if not row.get('active',True) or row.get('review')=='rejected' or not row.get('evidence'): continue
        first=row['evidence'][0]
        key=(row.get('document_id'),canonical(local_text(first['quote'])),canonical(local_text(row['statement'])))
        groups[key].append(row)
    duplicate_ids={}
    for group in groups.values():
        if len(group)<2: continue
        ordered=sorted(group,key=lambda row:row.get('review')!='accepted')
        seen=[]
        for row in ordered:
            earlier,kind=duplicate_of(row,seen)
            if kind=='exact': duplicate_ids[row['id']]=earlier['id']
            else: seen.append(row)
    return [{**row,'possible_duplicate_of':duplicate_ids[row['id']],
             'verification_flags':list(dict.fromkeys([*row.get('verification_flags',[]),'historical_duplicate']))}
            if row['id'] in duplicate_ids else row for row in records]


def possible_conflict(item,existing):
    text=item['statement']
    def pattern(value): return canonical(GUARD.sub('',QUANTITY.sub(' # ',value)))
    key=pattern(text)
    if len(key)<30: return None
    for old in existing:
        previous=old['statement']
        if old['type'] in NON_OBLIGATIONS or old.get('review')=='rejected': continue
        if key==pattern(previous) and (compare_tags(text,QUANTITY)!=compare_tags(previous,QUANTITY) or compare_tags(text,GUARD)!=compare_tags(previous,GUARD)):
            return old['id']
    return None
