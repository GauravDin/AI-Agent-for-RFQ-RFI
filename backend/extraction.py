"""Extract, normalize and verify facts against a document-wide index of exact spans."""
from __future__ import annotations

import re
from hashlib import sha256
from collections import defaultdict
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from typing import Literal

from pydantic import ConfigDict, Field, create_model

from ai import Category, FactType, ModelError, PROMPT_VERSION, Strict, estimate_tokens, norm

PLAN_VERSION = 18
DUTY = r'(?:is|are|remains?|be)\s+(?:under\s+(?:an?\s+)?obligation|obligated)'
STRONG = re.compile(r'\b(?:must|shall|mandatory|required|is to be|are to be|'+DUTY+r')\b', re.I)
OPTIONAL = re.compile(r'\b(?:optional|may|nice to have|recommended|preferred|encouraged|desirable)\b', re.I)
MARKERS = re.compile(r'\b(?:should|need(?:s|ed)?|obligation|deliver|provide|submit|include|exclude|scope|assum\w+|deadline|support|allow|ensure|comply|retain|within|penalt\w+|warrant\w+|no later|at least|respond|confirm)\b|\?|\d\s*[%°₹$€]', re.I)
GUARD = re.compile(r"\b(?:not|never|no(?![ .]\s*\d)|without|unless|except|only|until|subject to|if|when|whenever|where available|provided that|at least|at most|during|before|after|upon|prior to|in the event of|in case of|from receipt|no later than|up to|more than|less than|between)\b|\bpost(?=[- ]\w+[^,\n]{0,60},)|\b\w+n['’]t\b", re.I)
QUANTITY = re.compile(r'(?<!\w)(?:[<>≤≥]\s*)?(?:[₹$€£]\s*)?\d(?:[\d,]*\d)?(?:\.\d+)?(?:[:/]\d+(?::\d+)?)?(?:\s?(?:[%°]|kg\b|ms\b|mm\b|cm\b|kWh\b|Mbps\b|GB\b|TB\b|days?\b|hours?\b|minutes?\b|months?\b|years?\b|seconds?\b))?', re.I)
BOUNDARY = re.compile(r'\n\s*\n|\n(?=\s*(?:[●•○◦▪‣*]|[-–]\s|\(?\d{1,3}[.)]\s))|(?<=[!?])\s+(?=[A-Z])|(?<=[A-Za-z]{3}\.)\s+(?=[A-Z])')
BULLET = re.compile(r'^\s*(?:[●•○◦▪‣*]|[-–](?=\s)|\(?\d{1,3}[.)](?=\s))\s*')
NON_OBLIGATIONS = {'objective','assumption','document_metadata','clarification','evaluation','risk'}
EXAMPLE = re.compile(r'^\s*(?:[●•○◦▪‣*-]\s*\u200b?\s*)?[“"‘\']')
CONTEXT_TYPES = {'objectives':'objective','success metrics':'evaluation','evaluation criteria':'evaluation','assumptions':'assumption','exclusions':'exclusion','risks':'risk'}
MANDATE = re.compile(r'\b(?:shall|must|is mandatory|are mandatory|is required|are required|mandatory|required (?:before|by|for|within)|is to be|are to be|'+DUTY+r')\b',re.I)
ACTION = r'send|supply|submit|provide|attach|maintain|include|retain|ensure|deliver|complete|use|support|enforce|confirm|prepare|offer|allow|implement|report|mask|encrypt|record|monitor|verify|test|track|install|schedule|notify|receive|take|insert|abbreviate|expand|check|recommend|fetch|correct|apply|collect'
IMPERATIVE = re.compile(r'^(?:do not|never|'+ACTION+r')\b',re.I)
COORDINATED = re.compile(r'(?<=,)\s+(?=(?:'+ACTION+r')\b)',re.I)
TABLE_DIRECTIVE = re.compile(r'\b(?:to\s+(?:'+ACTION+r')|notify\s+\w+|alert raised if|to be\s+(?:sent|completed|provided|delivered|submitted))\b',re.I)
TABLE_PREFIX = re.compile(r'^\s*(?:[A-Z]{1,4}[0-9]+|[0-9]+)=')
CELL_DIRECTIVE = re.compile(r'\b(?:shall|must|should|not allowed|is required|will be able to|is excluded|is optional|is prohibited)\b',re.I)
DEPENDENT = re.compile(r'^(?:and\b|or\b|or else\b|only\b|unless\b|except\b|for (?:each|all)\b|within\b|thereof\b|such as\b|including\b|previously\b|as (?:stated|specified)\b)',re.I)
CLAUSE = re.compile(r'\b(?:shall|must|should|may|cannot|will|(?:is|are|be)\s+(?:required|allowed|excluded|expected|optional)|'+DUTY+r')\b',re.I)
FUNCTIONAL_SECTION = re.compile(r'\b(?:functional|technical|system|service|performance)\s+requirements?\b',re.I)
CAPABILITY = r'detects|filters|reads|routes|assigns|creates|extracts|validates|remembers|understands|suggests|recommends|records|blocks|accepts|rejects|provides|enforces|displays|sends'
CAPABILITY_LEAD = re.compile(r'^(?:(?:'+ACTION+r'|\w+(?:ifies|izes|ates))\b|(?:[\w-]+\s+){0,5}(?:'+CAPABILITY+r')\b)',re.I)
TABLE_LABEL = re.compile(r'(?:id|no\.?|ref(?:erence)?\.?|section|description|deliverables?|acceptance(?: criteria)?|criteria|requirements?|condition|priority|status|category|value|quantity|units?|notes?|comments?|response)',re.I)
LIST_CONTINUATION = re.compile(r'(?:[:/]|\b(?:for|such as|including|based on|the following))\s*$',re.I)
LINK = re.compile(r'\b(?:section|clause|article|subsection)\s+(\d+(?:\.\d+)*)(?!\d|\.\d)',re.I)
SECTION_ID = re.compile(r'^\s*(\d+(?:\.\d+)*)(?:[.)])?\s+(?=\D)')
CLAUSE_COORDINATION = re.compile(r';|\b(?:and|or)\s+(?:must|shall|should|may)\b',re.I)
EXAMPLE_LEAD = re.compile(r'^(?:for example\b|e\.g\.,?|illustration\s*:|illustrative example\s*:)',re.I)
ALTERNATIVE = re.compile(r'\bor\b|(?<=\w)/(?=[a-z])',re.I)
SCOPE_SECTION = re.compile(r'(?:in[- ]scope|scope of (?:work|services))',re.I)
EXAMPLE_ASIDE = re.compile(r'\(\s*(?:e\.g\.,?|for example\b|examples?\s*[:.])[^()]*\)',re.I)
QUOTED_ASIDE = re.compile(r'\(\s*(?:“[^”]+”|"[^"]+")(?:\s*,\s*(?:“[^”]+”|"[^"]+"))+\s*\)')
DIALOGUE = re.compile(r'(?:“|")\s*(?:I (?:want|need|am looking)\b|(?:show|give|find|tell|recommend|suggest) me\b|(?:can|could|would) you\b)',re.I)
PRESENTATION_FLAGS = frozenset({
    'normalization_changes_source_details', 'short_quote_loses_quantity_or_condition',
    'short_quote_loses_mandate', 'fragment_expanded_to_source', 'semantic_rewrite_reverted',
})
VERIFICATION_FLAGS = frozenset({'context_resolution','classification_adjusted_from_source','ocr_source'})

INSTRUCTIONS = (
    'Identify facts in every primary row by i and type. Context rows supply evidence only. '
    'For each actionable fact, write one short, standalone sentence in normalized, in the source language. '
    'Explain what someone needs to do, deliver, verify or avoid in professional, everyday wording. '
    'Synthesize the meaning of the clause and its context using your own words. Exclude quoted passages, row labels and column separators. '
    'Keep exact names, technical terms, dates, units, thresholds, conditions and exceptions where material. '
    'Name the responsible party if the source identifies one. Use a direct verb and leave unspecified details unspecified. '
    'Use must or shall only when that strength is explicit in the source. Omit examples from the statement, not the evidence. '
    'Split duties and separately testable objects into separate items, repeating shared qualifiers in each. '
    'Keep alternatives, one joint deliverable and the parameters of one acceptance check together. '
    'normalized is your wording, separate from the exact evidence. Omit quote unless using a smaller verbatim span. '
    'Multiple atomic facts may cite the same row. Use aux for essential supporting row IDs only. '
    'Do not upgrade preference, capability, forecast, example or goal into a duty. Keep contextual types distinct. '
    'A deliverable is a handover artifact. A submission is an instruction for submitting a response. '
    'Skip standalone headings, boilerplate narrative and examples. '
    'For tables use the linked headers or neighboring cells to ground meaning. '
    'Use interpretation for one short, grounded sentence when context explains how to apply a condition, '
    'what a party must verify, or what the source leaves unclear. Avoid repeating normalized or adding advice or a compliance verdict. '
    'Use the row ID with no quote for a complete row; the server resolves its exact original evidence. '
    'Never emit headings or fragments as standalone obligations. Preserve the governing verb and cite its row in aux. '
    'An evaluation KPI is not a submission instruction. Use category other for contextual KPIs. '
    'Only mark a row contextual when it has no actionable fact; uncertain rows must remain for review.'
)


class Selection(Strict):
    model_config=ConfigDict(json_schema_extra={'required':['i','type','normalized']})
    i: int = Field(ge=1)
    type: FactType
    category: Category = 'other'
    quote: str | None = Field(default=None,min_length=3,max_length=2200)
    aux: list[int] = Field(default_factory=list,max_length=3)
    normalized: str | None = Field(default=None,min_length=3,max_length=450)
    interpretation: str | None = Field(default=None,min_length=3,max_length=250)


class Selections(Strict):
    items: list[Selection] = Field(max_length=48)
    contextual: list[int] = Field(default_factory=list,max_length=24)


class Verdicts(Strict):
    unsupported: list[int] = Field(max_length=48)
    ambiguous: list[int] = Field(default_factory=list,max_length=48)

class ComplianceExplanation(Strict):
    text: str = Field(min_length=3,max_length=450)
    note: str | None = Field(default=None,max_length=250)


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
    span_id: str = ''
    governors: tuple[Segment, ...] = ()
    acceptance: bool = False
    response_column: str = ''
    actor: str = ''
    unresolved_refs: tuple[str, ...] = ()


def local_text(text):
    return TABLE_PREFIX.sub('',BULLET.sub('',text).strip('\u200b ')).strip()


def structural_hint(text,kind,meta):
    lead=local_text(text)
    if kind=='heading' or meta.get('table_header'): return 'heading'
    if kind=='metadata': return 'metadata'
    if kind=='table':
        labels=[local_text(cell) for cell in text.split(' | ') if cell.strip()]
        if len(labels)>=2 and all(TABLE_LABEL.fullmatch(label) for label in labels): return 'heading'
    if EXAMPLE.match(text) or EXAMPLE_LEAD.match(lead): return 'example'
    if len(lead.split())<=5 and lead.endswith(':') and not CLAUSE.search(lead) and not IMPERATIVE.match(lead): return 'fragment'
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
    values=[local_text(text[cell['start']:cell['end']]) for cell in cells]
    strong={i for i,value in enumerate(values) if CELL_DIRECTIVE.search(value) or TABLE_DIRECTIVE.search(value)}
    if len(strong)<2: return []
    return [(cell,i in strong or not (
        not re.search(r'[^\W\d_]',value) or
        re.fullmatch(r'yes|no|n/?a|mandatory|optional|required|high|medium|low',value,re.I) or
        i==0 and len(value.split())<=5 and not (IMPERATIVE.match(value) or GUARD.search(value) or CAPABILITY_LEAD.match(value))
    )) for i,(cell,value) in enumerate(zip(cells,values))]


def atomic_clauses(text):
    lead=local_text(text)
    lead=re.sub(r'^[\w /-]{2,30}:\s*','',lead)
    if IMPERATIVE.match(lead) and not GUARD.search(lead):
        return COORDINATED.split(text)
    return [text]


def segments(blocks):
    result=[]
    locators={}; headings={}; note_links={}; numbered=defaultdict(list)
    for b in blocks:
        begin=len(result)
        raw=b['text']; kind=b.get('kind','text'); meta=b.get('meta',{}); context=b.get('context','')
        if meta.get('note_locators'): note_links[b['id']]=meta['note_locators']
        cells=cell_slices(raw,meta.get('cells',[])) if kind=='table' and not meta.get('table_header') else []
        matrix=meta.get('stakeholder_matrix') and kind=='table' and not meta.get('table_header')
        if matrix:
            cells=[(c,c['column']!=1) for c in meta.get('cells',[])]
        actor=next((local_text(raw[c['start']:c['end']]) for c,_ in cells if c['column']==1),'') if matrix else ''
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
                    acceptance=bool(meta.get('acceptance_list'))
                    response=' / '.join(meta.get('blank_response_columns',[])) if kind=='table' else ''
                    if (acceptance or response) and hint=='contextual': hint='candidate'
                    section=' / '.join(x for x in (context,str(cell.get('header','')).strip() if cell else '') if x)
                    governors=[locators[x] for x in meta.get('governing_locators',[]) if x in locators]
                    if kind!='heading' and hint not in ('heading','example','fragment','table_context') and context in headings and not governors:
                        governors.extend(headings[context])
                    if actor and candidate:
                        label=next((p for p in result[begin:] if p.cell==1),None)
                        if label: governors.append(label)
                    stable=sha256(repr((b['locator'],meta.get('bbox'),at,text,cell.get('column') if cell else None)).encode()).hexdigest()[:24]
                    result.append(Segment(str(len(result)),b['id'],text,section,hint,b.get('method','native'),b['locator'],kind,
                                          max(0,at),original,cell.get('column') if cell else None,row_labels,meta.get('ocr_confidence'),
                                          stable,tuple(dict.fromkeys(governors)),acceptance,response,actor))
                if stop==len(part): break
                cut=part.rfind(' ',max(0,stop-100),stop)
                take=cut+1 if cut>=0 else stop
                part=part[take:]; at+=take
        if len(result)>begin:
            locators[b['locator']]=result[begin]
            if result[begin].hint=='heading' and kind=='heading':
                headings[context]=[result[begin]] if context else []
            if marker:=SECTION_ID.match(result[begin].text):
                numbered[marker[1]].append(result[begin])
    children=defaultdict(list)
    for part in result:
        for governor in part.governors:
            if governor.acceptance and LIST_CONTINUATION.search(governor.text):
                children[governor.key].append(part)
    grouped={child.key for linked in children.values() if len(linked)<=4 for child in linked}
    structured=[]
    lead=None
    for i,part in enumerate(result):
        notes=[locators[loc] for loc in note_links.get(part.block_id,()) if loc in locators]
        if notes: part=replace(part,governors=tuple(dict.fromkeys((*notes,*part.governors))))
        refs=tuple(dict.fromkeys(LINK.findall(part.text)))
        if refs and part.hint not in CONTEXT_ONLY:
            resolved=[numbered[ref][0] for ref in refs if len(numbered[ref])==1 and numbered[ref][0].key!=part.key]
            if resolved or any(len(numbered[ref])!=1 for ref in refs):
                part=replace(part,governors=tuple(dict.fromkeys((*resolved[:3],*part.governors))),
                             unresolved_refs=tuple(ref for ref in refs if len(numbered[ref])!=1))
        if i and part.kind in ('text','page') and GUARD.match(local_text(part.text)):
            previous=result[i-1]
            if (part.context==previous.context and previous.hint not in CONTEXT_ONLY and
                    part.locator!=previous.locator and not re.search(r'[.!?]\s*$',previous.text)):
                part=replace(part,governors=tuple(dict.fromkeys((previous,*part.governors))))
        if lead and part.context!=lead.context: lead=None
        if lead and re.match(r'^\s*[○◦]\s*',part.text) and part.hint!='example':
            part=replace(part,governors=tuple(dict.fromkeys((*part.governors,lead))),hint='candidate')
        elif re.match(r'^\s*[●•]\s*',part.text):
            lead=part if LIST_CONTINUATION.search(part.text.strip('\u200b ')) else None
        if part.hint=='fragment' and part.text.strip(' \u200b') and (IMPERATIVE.match(local_text(part.text)) or (part.governors and re.search(r'\w',local_text(part.text)))):
            part=replace(part,hint='candidate')
        if part.key in grouped: part=replace(part,hint='table_context')
        elif 0<len(children.get(part.key,()))<=4:
            part=replace(part,hint='candidate',governors=tuple(children[part.key]))
        elif (part.acceptance and i+1<len(result) and result[i+1].governors==part.governors
              and canonical(part.text) in {'references','notes','definitions','examples'}
              and re.search(r'\b'+re.escape(canonical(part.text))+r'\b',result[i+1].text,re.I)):
            part=replace(part,hint='heading')
        structured.append(part)
    return structured


def plan(parts,context,output):
    budget=min(1050,max(420,context-output-1280))
    groups=[]; current=[]; cost=0; previous=''; root=''; linked=set()
    for p in parts:
        size=estimate_tokens(p.text)+24
        if p.context!=previous: size+=estimate_tokens(p.context[-160:])
        if p.siblings: size+=estimate_tokens(p.siblings[:140])
        size+=sum(estimate_tokens(g.text)+16 for g in p.governors if g.key not in linked)
        section=p.context.split(' / ',1)[0] if p.context else root
        if current and (cost+size>budget or len(current)>=9 or (root and section!=root and len(current)>=5)):
            groups.append(current); current=[]; cost=0; linked=set()
        current.append(p.key); cost+=size; previous=p.context; root=section
        linked.update(g.key for g in p.governors)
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
    primary_keys={p.key for p in primary}
    governing={p.key:p for part in primary for p in part.governors}
    for p,aux in [*((p,False) for p in primary),
                  *((p,True) for p in {p.key:p for p in (*governing.values(),*auxiliary)}.values() if p.key not in primary_keys)]:
        i=len(lookup)+1; lookup[i]=(p,aux)
        row={'i':i,'text':p.text}
        if aux: row['context_only']=True
        if p.context and p.context!=previous: row['section']=p.context[-180:]
        if p.siblings: row['row_context']=p.siblings[:150]
        if p.response_column: row['blank_response_column']=p.response_column
        if p.acceptance: row['acceptance_criterion']=True
        if p.actor: row['stakeholder']=p.actor
        if p.unresolved_refs: row['unresolved_refs']=p.unresolved_refs
        if p.hint in ('strong','heading'): row['hint']=p.hint
        rows.append(row); previous=p.context
    row_ids={p.key:i for i,(p,_) in lookup.items()}
    for row,(p,aux) in zip(rows,lookup.values()):
        if not aux and p.governors: row['governed_by']=[row_ids[g.key] for g in p.governors if g.key in row_ids]
    return rows,lookup


def compare_tags(text,regex):
    return tuple(sorted(re.sub(r'[\s,]+','',x.casefold()) for x in regex.findall(text)))


def explicit_mandate(text):
    # Conditional language such as "if required" alone does not establish a mandate.
    clean=re.sub(r'\b(?:if|where|as|when)\s+(?:expressly\s+)?(?:required|mandatory)\b','',text,flags=re.I)
    clean=re.sub(r'\b(?:not\s+(?:required|mandatory|obligated|under (?:an? )?obligation)|may\s+be\s+(?:required|obligated|under (?:an? )?obligation))\b','',clean,flags=re.I)
    return bool(MANDATE.search(clean) or re.search(r'\|\s*(?:[A-Z]+\d+=)?(?:mandatory|required)\s*$',clean,re.I))


def section_name(part):
    return re.sub(r'^\s*\d+(?:\.\d+)*[.)]?\s*','',part.context.split(' / ')[-1]).casefold().strip(': ')


def explicit_contextual_type(p):
    raw=local_text(p.text)
    if raw.casefold().startswith(('risk:','risks:')): return 'risk'
    if raw.casefold().startswith(('objective:','goal:','goals:','statement of intent:')): return 'objective'
    for prefix,kind in (('assumption','assumption'),('success metric','evaluation'),('exclusion','exclusion')):
        if re.match(prefix+r's?\s*:',raw,re.I): return kind
    return CONTEXT_TYPES.get(section_name(p))


def classification(p,text,proposed):
    last=section_name(p)
    lead=local_text(text)
    raw=local_text(p.text)
    if contextual:=explicit_contextual_type(p): return contextual
    if SCOPE_SECTION.fullmatch(last) and proposed in NON_OBLIGATIONS:
        return 'scope'
    if p.response_column: return 'pricing'
    if p.acceptance and proposed not in {'constraint','deadline','specification'}: return 'requirement'
    if re.match(r'^as an? .+?,\s*i (?:need|want|must)\b',lead,re.I):
        return 'requirement'
    if re.search(r'\b(?:is prohibited|are prohibited|must not|shall not|do not|(?:'+DUTY+r')\s+(?:not to|to not))\b',lead,re.I):
        return 'constraint'
    if proposed=='deliverable' and (CLAUSE.search(lead) or FUNCTIONAL_SECTION.search(p.context) and IMPERATIVE.match(lead)) and not re.search(
            r'\b(?:deliver|handover|hand over|transmit|submit|provide|furnish|send|upload)\b',lead,re.I):
        return 'requirement'
    if proposed in NON_OBLIGATIONS and FUNCTIONAL_SECTION.search(p.context) and re.match(r'^\s*[○◦]',p.text):
        if any(CAPABILITY_LEAD.match(local_text(g.text)) for g in p.governors): return 'specification'
    if re.match(r'^mitigation:',raw,re.I) and proposed in NON_OBLIGATIONS: return 'requirement'
    if re.search(r'\b(?:excluded from scope|out of scope)\b',lead,re.I): return 'exclusion'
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
    if proposed=='document_metadata' and CLAUSE.search(lead):
        return 'requirement'
    return proposed


CONTEXT_ONLY={'heading','example','fragment','table_context'}


def evidence_for(part,quote):
    evidence={'block_id':part.block_id,'quote':quote,'document_id':'','locator':part.locator,'method':part.method}
    exact=bound(quote,part.raw) if part.raw else None
    if exact:
        evidence.update(start=part.start+exact.start(),end=part.start+exact.end())
        if exact[0]!=quote: evidence['original_quote']=exact[0]
    if part.cell is not None: evidence['column']=part.cell
    return evidence


def checklist_status(item):
    if item.get('review')=='rejected' or item['type'] in NON_OBLIGATIONS:
        return 'contextual'
    if item.get('review')!='accepted' and (item.get('uncertainty')=='review_required' or item.get('possible_duplicate_of')):
        return 'needs_review'
    return 'actionable'


def loses_fidelity(quote,source):
    if any(compare_tags(quote,rule)!=compare_tags(source,rule) for rule in (QUANTITY,GUARD)):
        return True
    # A quote can retain the conditional marker and still drop its qualifier.
    last_guard=list(GUARD.finditer(source))
    return bool(last_guard and source[last_guard[-1].start():].rstrip(' .;:') not in quote)


def material_tags(text,rule):
    return {tag for cell in text.split(' | ') for tag in compare_tags(LINK.sub('',local_text(cell)),rule)}


DIALOGUE_ASIDE = re.compile(r'\(\s*(?:“([^”]+)”|"([^"]+)")\s*\)')


def without_examples(text):
    # Explicit examples and parenthetical lists of sample quotations are not binding limits.
    def illustrative_dialogue(match):
        lead=text[:match.start()]
        content=match.group(1) or match.group(2)
        # A literal mandated phrase or threshold must not be mistaken for an example.
        context=bool(re.search(r'\b(?:queries|requests|questions|feedback|suggestions|conversations|examples)\b',lead,re.I))
        literal=bool(re.search(r'\b(?:verbatim|exact(?:ly)?|literal|wording|must (?:say|display|return)|shall (?:say|display|return))\b',lead,re.I))
        dialogue=bool(DIALOGUE.search(match[0]) or '?' in content or '→' in content or re.search(r'\b(?:I|me|my|you|your)\b',content,re.I))
        return ' ' if context and dialogue and not literal else match[0]
    return QUOTED_ASIDE.sub(lambda match: ' ' if len(DIALOGUE.findall(match[0]))>=2 else match[0],
                           DIALOGUE_ASIDE.sub(illustrative_dialogue,EXAMPLE_ASIDE.sub(' ',text)))


def candidate_preserves_facts(candidate,primary,evidence,mandatory,*,decomposed=False):
    if not candidate or len(candidate)>800:
        return False
    if mandatory!='yes' and explicit_mandate(candidate):
        return False
    primary=without_examples(primary)
    if bool(ALTERNATIVE.search(primary))!=bool(ALTERNATIVE.search(candidate)):
        return False
    for rule in (QUANTITY,GUARD):
        actual=material_tags(candidate,rule)
        supported=set().union(*(material_tags(without_examples(e['quote']),rule) for e in evidence))
        required=material_tags(primary,rule)
        if rule is GUARD:
            actual,supported,required=({'before' if tag=='priorto' else tag for tag in tags}
                                       for tags in (actual,supported,required))
        if not actual<=supported or (rule is GUARD or not decomposed) and not required<=actual:
            return False
    return True


def source_modality(text,kind):
    if kind in NON_OBLIGATIONS:
        return 'unknown'
    # Remove quoted examples and naked requirement words in conditional phrases.
    outside=re.sub(r'“[^”]*”|"[^"]*"', '', text)
    outside=re.sub(r'^\s*(?:if|unless|when|provided that)\b[^,]+,\s*','',outside,flags=re.I)
    outside=re.split(r'\b(?:only if|unless|provided that|except when|subject to)\b',outside,maxsplit=1,flags=re.I)[0]
    if explicit_mandate(outside):
        return 'yes'
    return 'no' if re.search(
        r'\b(?:not required|not mandatory|optional|nice to have|desirable|preferred|may\s+(?:request|elect|choose|submit|provide|offer|use|decline|participate|include))\b',
        outside,re.I) else 'unknown'


def candidate_modality(source,normalized,kind):
    if not normalized: return source_modality(source,kind)
    primary=source_modality(source,kind)
    proposed=source_modality(normalized,kind)
    # When a compound row contains conflicting cues, require an exact narrower quote
    # before assigning a modal status to a normalized sub-obligation.
    if proposed!='unknown' and primary!=proposed:
        return 'unknown'
    return primary


def requirement_needs_review(item):
    flags=set(item.get('verification_flags',()))-PRESENTATION_FLAGS
    if item.get('evidence_verification')=='model_supported':
        flags-=VERIFICATION_FLAGS
    return bool(flags or item.get('evidence_verification')=='semantic_review_required')


def evident_actions(part):
    """Decompose licensed list forms without guessing the scope of a shared qualifier."""
    text=local_text(part.text)
    repeated=re.fullmatch(
        r'(?P<prefix>(?P<actor>[^,;.!?]+?)\s+(?:shall|must)\s+(?:retain|archive|record|encrypt|protect|inspect|verify|test|monitor)\s+)'
        r'(?P<first>(?:the|each)\s+[^,;.!?]{2,70}?)\s+and\s+'
        r'(?P<second>(?:the|each)\s+[^,;.!?]{2,70}?)\s+'
        r'(?P<qualifiers>for\s+(?:at least\s+|at most\s+)?\d[^;]*|after\s+[^;]+|before\s+[^;]+)',
        text,re.I)
    if (not repeated or CLAUSE.search(repeated['actor']) or GUARD.search(repeated['actor']+' '+repeated['first']+' '+repeated['second'])
            or CLAUSE_COORDINATION.search(repeated['qualifiers'])):
        return []
    return [repeated['prefix']+repeated[key]+' '+repeated['qualifiers'] for key in ('first','second')]


def table_windows(part):
    if part.kind!='table' or '|' not in part.raw:
        return []
    # A two-column specification can contain separately measurable named windows.
    values=[local_text(cell.strip()) for cell in part.raw.split(' | ')]
    if len(values)!=2:
        return []
    lines=[line.strip() for line in values[1].splitlines() if line.strip()]
    windows=[line for line in lines if re.fullmatch(r'[^:]{3,80}:\s*\d{1,2}/\d{1,2}[.]?',line)]
    exceptions=[line for line in lines if re.match(r'except\b',line,re.I)]
    if len(windows)<2 or len(windows)+len(exceptions)!=len(lines):
        return []
    return windows,exceptions


def structural_selections(i,part):
    text=local_text(part.text)
    if part.hint=='metadata':
        return [Selection(i=i,type='document_metadata')]
    if (kind:=explicit_contextual_type(part)) in NON_OBLIGATIONS:
        return [Selection(i=i,type=kind,category='other')]
    if re.match(r'^(?:objective|goal|risk|assumption|success metric)s?\s*:',text,re.I):
        return [Selection(i=i,type=classification(part,text,'objective'))]
    if (part.acceptance and len(text.split())<=4 and re.fullmatch(r'[\w –-]+/[\w –-]+',text) and
            not re.match(r'^(?:'+ACTION+r'|accept|reject)\b',text,re.I)):
        return [Selection(i=i,type='requirement',normalized=f'Check {text}.')]
    actions=evident_actions(part)
    if actions:
        return [Selection(i=i,type='requirement',normalized=action) for action in actions]
    windows=table_windows(part)
    if windows:
        measures,exceptions=windows
        return [Selection(i=i,type='specification',category='service',quote=measure,normalized=measure) for measure in measures]+[
            Selection(i=i,type='exclusion',category='service',quote=exception,normalized=exception) for exception in exceptions]
    if part.kind=='table' and SCOPE_SECTION.fullmatch(part.context.split(' / ')[-1]):
        cells=[local_text(cell.strip()) for cell in part.text.split(' | ')]
        if len(cells)==2 and len(cells[0].split())<=8 and not CLAUSE.search(cells[0]):
            label,value=cells
            value=re.sub(r'^'+re.escape(label)+r'\s+', '', value, flags=re.I)
            if value and len(label)+len(value)<445:
                return [Selection(i=i,type='scope',normalized=f'{label}: {value}')]
    return []


def make_item(choice,lookup,model,*,decomposed=False,structural=False):
    if choice.i not in lookup: return None,'out_of_scope_row'
    if lookup[choice.i][1]: return None,None  # Context rows are processed in their own primary batch.
    p=lookup[choice.i][0]
    if p.hint in CONTEXT_ONLY: return None,None
    if any(i not in lookup for i in choice.aux): return None,'invalid_context_reference'
    quote=norm(choice.quote or p.text)
    if quote not in p.text or len(quote)<3:
        # Recover the original full span when punctuation alone changed. Numeric and condition
        # differences that punctuation normalization could hide are still rejected.
        if not (canonical(quote)==canonical(p.text) and all(compare_tags(quote,r)==compare_tags(p.text,r)
                                                           for r in (QUANTITY,GUARD))):
            return None,'invalid_citation'
        quote=p.text
    all_parts=list(dict.fromkeys([p,*p.governors,*(lookup[i][0] for i in choice.aux if i!=choice.i)]))[:5]
    if p.siblings:
        row_context=[x for x,_ in lookup.values() if x.block_id==p.block_id and x.hint=='table_context' and x not in all_parts]
        all_parts.extend(row_context[:max(0,4-len(all_parts))])
    used=quote
    flags=[]
    # Recover the original clause when a narrower quote drops quantities or conditions.
    if not structural and quote!=p.text and loses_fidelity(quote,p.text):
        flags.append('short_quote_loses_quantity_or_condition'); used=p.text
    if not structural and explicit_mandate(p.text) and not explicit_mandate(used):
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
    if p.unresolved_refs: flags.append('unresolved_source_reference')
    if choice.aux or (p.governors and (p.acceptance or p.actor or p.response_column or
                     any(g.kind=='note' for g in p.governors) or re.match(r'^\s*[○◦]',p.text))):
        flags.append('context_resolution')
    kind='document_metadata' if p.hint=='metadata' else classification(p,used,choice.type)
    if kind!=choice.type: flags.append('classification_adjusted_from_source')
    mandatory=candidate_modality(used,choice.normalized,kind)
    statement=local_text(used) or used
    evidence=[evidence_for(x,used if x is p else x.text) for x in all_parts]
    if structural and used!=p.text:
        evidence.insert(1,evidence_for(p,p.text))
    checklist=norm(choice.normalized or '')
    structural_text=''
    if structural and checklist:
        structural_text=checklist
        windows=table_windows(p)
        if windows:
            if choice.type=='exclusion':
                structural_text=f'Service-window exception · {checklist}'
                flags.append('exception_scope_requires_review')
    elif p.response_column and p.governors:
        subject=' | '.join(s for cell in p.text.split(' | ') if (s:=local_text(cell)) and not s.isdecimal())
        structural_text=(subject if re.search(r'\bprovide\b.*\bcost\b',subject,re.I)
                         else f'Provide {p.response_column.casefold()} for {subject}').rstrip('. ')+'.'
    elif p.acceptance and p.governors and LIST_CONTINUATION.search(statement):
        labels=[local_text(g.text).strip('. ') for g in p.governors if g.acceptance]
        if labels: structural_text=f'{statement} {", ".join(labels)}.'
    if checklist and not structural_text and not candidate_preserves_facts(checklist,used,evidence,mandatory,decomposed=decomposed):
        flags.append('normalization_changes_source_details')
        checklist=''
        mandatory=source_modality(used,kind)
    if structural_text:
        checklist=''
        flags=[flag for flag in flags if flag!='context_resolution']
    elif kind not in NON_OBLIGATIONS and p.governors:
        parent_action=any(CAPABILITY_LEAD.match(local_text(g.text)) or CLAUSE.search(g.text) or g.acceptance
                          for g in p.governors if g.kind!='heading')
        raw_fragment=bool(DEPENDENT.match(statement) or statement.rstrip().endswith(':') or
                          (parent_action and re.match(r'^[\w /-]{2,35}:\s*\S',statement) and not CAPABILITY_LEAD.match(statement)))
        if raw_fragment and (not checklist or canonical(checklist)==canonical(statement) or
                             DEPENDENT.match(checklist) or checklist.rstrip().endswith(':')):
            checklist=''
            flags.append('normalization_required')
    if kind in NON_OBLIGATIONS and explicit_contextual_type(p)==kind:
        # The source labels this contextual text. Preserve its wording and heading instead
        # of asking the verifier to judge a potentially different rewrite.
        checklist=''
        flags=[flag for flag in flags if flag not in ('classification_adjusted_from_source','context_resolution')]
    interpretation={'section':p.context,'stakeholder':p.actor,
                    'linked_source_spans':[g.span_id for g in all_parts[1:] if g.span_id],
                    'unresolved_references':list(p.unresolved_refs)}
    if structural and (windows:=table_windows(p)) and windows[1]:
        interpretation['note']='The source lists an exception after multiple windows. Confirm which windows it governs.'
    category=choice.category
    if kind in NON_OBLIGATIONS and category=='submission':
        category='other'
    item=dict(type=kind,category=category,statement=statement,mandatory=mandatory,priority='unknown',
                evidence=evidence,ambiguity='',review='pending',disposition='pending_review',owner='',response='',rationale='',
                verification_flags=flags,
                evidence_verification='source_exact',source_segment=p.key,source_context=p.context,
                model=model,prompt_version=PROMPT_VERSION,source_span_id=p.span_id,source_actor=p.actor,
                semantic_version=1,contextual_interpretation=interpretation,
                **({'interpretation_candidate':norm(choice.interpretation)} if checklist and choice.interpretation else {}),
                **({'checklist_candidate':checklist} if checklist else {}),
                **({'checklist_text':structural_text,'normalized_requirement':structural_text} if structural_text else {}))
    item['uncertainty']='review_required' if requirement_needs_review(item) else 'unverified'
    return item,None


def extract_selection(model,primary,auxiliary=(),*,recall=False,reason=False,prior=None,contextual=None):
    eligible=[p for p in primary if p.hint not in CONTEXT_ONLY]
    if not eligible: return [],[]
    rows,index=payload(eligible,[*auxiliary,*[p for p in primary if p.hint in CONTEXT_ONLY]])
    preset={}
    for i,(part,aux) in index.items():
        if aux: continue
        forced=structural_selections(i,part)
        if not forced and part.response_column:
            forced=[Selection(i=i,type='pricing',category='financial')]
        if forced: preset[i]=forced
    for row in rows:
        if row['i'] in preset: row['context_only']=True
    task=INSTRUCTIONS
    data={'rows':rows}
    if recall:
        task=('Independently check primary rows for omitted atomic facts. Only return facts that are still missing. '+INSTRUCTIONS)
        existing=defaultdict(list)
        for item in prior or ():
            existing[item['source_segment']].append(item.get('checklist_candidate') or item['statement'])
        for row,(part,aux) in zip(rows,index.values()):
            if not aux and existing[part.key]:
                row['found']=[text[:180] for text in existing[part.key]][:4]
    else:
        task+=' You may list clearly non-actionable primary row IDs in contextual.'
    predicted=min(model.output, max(420, 180+140*len(eligible))+(150 if reason else 0))
    result=model.generate(Selections,task,data,think=reason,output=predicted) if len(preset)<len(eligible) else Selections(items=[])
    items=[]; rejected=[]
    choices=[c for c in result.items if c.i not in preset]
    choices.extend(choice for forced in preset.values() for choice in forced)
    structural_rows=set(preset)
    for i,(p,aux) in index.items():
        if aux: continue
        if i in preset: continue
        if p.acceptance and any(g.acceptance for g in p.governors):
            choices=[choice for choice in choices if choice.i!=i]
            choices.append(Selection(i=i,type='requirement'))
        elif (not aux and p.acceptance and
              not any(choice.i==i and (not choice.quote or norm(choice.quote) in p.text) for choice in choices)):
            lead=local_text(p.text)
            if IMPERATIVE.match(lead):
                choices.append(Selection(i=i,type='requirement'))
            elif len(lead.split())<=14 and re.search(r'\busing\s+[\w-]',lead,re.I) and not (CLAUSE.search(lead) or GUARD.search(lead)):
                normalized=f'Check {lead.rstrip(". ")}.'
                choices.append(Selection(i=i,type='requirement',normalized=normalized))
                structural_rows.add(i)
        elif not aux and p.actor and TABLE_DIRECTIVE.search(local_text(p.text)) and not any(choice.i==i for choice in choices):
            choices.append(Selection(i=i,type='requirement'))
    by_row=defaultdict(list)
    for choice in choices: by_row[choice.i].append(choice)
    if contextual is not None:
        contextual.update(index[i][0].key for i in result.contextual if i in index and not index[i][1] and i not in by_row
                          and not needs_human_coverage(index[i][0]))
    for choice in choices:
        corrected=False
        quote=norm(choice.quote or '')
        if len(quote)>=12 and (choice.i not in index or (not index[choice.i][1] and quote not in index[choice.i][0].text)):
            exact=[i for i,(part,aux) in index.items() if not aux and quote in part.text]
            if len(exact)==1:
                choice=choice.model_copy(update={'i':exact[0]}); corrected=True
        proposals=by_row[choice.i]
        p=index.get(choice.i,(None,False))[0]
        decomposed=(p is not None and len({c.normalized for c in proposals if c.normalized})>1 and
                    material_tags(p.text,QUANTITY)<=set().union(*(material_tags(c.normalized or '',QUANTITY) for c in proposals)))
        item,error=make_item(choice,index,model.model,decomposed=decomposed,
                             structural=choice.i in structural_rows and p is not None and not p.response_column)
        if error:
            p=index.get(choice.i,(None,False))[0]
            rejected.append({'reason':error,'statement':choice.quote or '', 'segment':p.key if p else None})
        elif item:
            if corrected:
                item['verification_flags'].append('row_reference_corrected_by_exact_quote'); item['uncertainty']='review_required'
            item['proposal_id']=sha256(repr((item['source_segment'],item['statement'],item['type'],
                                            item.get('checklist_candidate',item.get('checklist_text')))).encode()).hexdigest()[:24]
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
        weak_coverage=(len(covered[p.key])<=1 and (CLAUSE_COORDINATION.search(p.text) or
            p.hint=='strong' and len(p.text)>160 and not any(norm(s) in p.text and len(s)>len(p.text)*.7 for s in covered[p.key])))
        implicit=not covered[p.key] and (p.kind in ('note','table') or DEPENDENT.match(local_text(p.text)) or
            re.search(r'\b(?:will|would|to be|avoided|restricted|subject to|provided that|expected to)\b',p.text,re.I))
        contextual_missing=not covered[p.key] and explicit_contextual_type(p) is not None
        if p.key in rejected_ids or implicit or contextual_missing or (needs_human_coverage(p) and p.key not in supported) or (p.hint in ('strong','candidate') and (not covered[p.key] or weak_coverage)):
            targets.append(p)
    return targets


def needs_human_coverage(part):
    if part.hint in CONTEXT_ONLY or explicit_contextual_type(part) in NON_OBLIGATIONS: return False
    lead=local_text(part.text)
    functional=bool(FUNCTIONAL_SECTION.search(part.context) or SCOPE_SECTION.search(part.context))
    # Do not infer that a missing candidate is non-actionable merely because it lacks an English modal.
    # Acceptance rows, table cells and scope statements require a decision, not silent exclusion.
    return bool(part.hint=='strong' or IMPERATIVE.match(lead) or functional or part.acceptance or
                part.response_column or part.kind=='table' or (part.actor and TABLE_DIRECTIVE.search(lead)) or
                CLAUSE.search(lead) or DEPENDENT.match(lead))


class Rewrite(Strict):
    normalized: str | None = Field(default=None,max_length=450)


def repair_fragments(model,items,by_key,on_metrics):
    for item in items:
        if 'normalization_required' not in item['verification_flags'] or item.get('checklist_candidate'):
            continue
        part=by_key.get(item['source_segment'])
        if not part: continue
        data={'source':item['statement'],'type':item['type'],'mandatory':item['mandatory'],
              'section':part.context,'actor':part.actor,'evidence':[e['quote'] for e in item['evidence']]}
        try:
            result=model.generate(Rewrite,
                'Rewrite this dependent clause as one concise independently understandable action. '
                'Use only the cited governing evidence. Preserve actor, exact objects, conditions, alternatives, '
                'numbers and obligation strength. Return normalized null if no complete action is supported.',data,think=False,output=220)
            on_metrics()
        except ModelError:
            on_metrics()
            continue  # Keep the first pass and explicit review flag.
        candidate=norm(result.normalized or '')
        if (candidate and canonical(candidate)!=canonical(item['statement']) and not DEPENDENT.match(candidate)
                and not candidate.rstrip().endswith(':') and candidate_preserves_facts(candidate,part.text,item['evidence'],item['mandatory'])):
            item['checklist_candidate']=candidate
            # The repair remains provisional until semantic verification succeeds.


def verify_semantics(model,items,parts,on_metrics=lambda:None):
    by_key={p.key:p for p in parts}
    repair_fragments(model,items,by_key,on_metrics)
    selected=[item for item in items if item['evidence_verification']=='source_exact' and item['type']!='document_metadata' and (
        item.get('interpretation_candidate') or item.get('checklist_candidate') and item['checklist_candidate']!=item['statement'] or set(item['verification_flags']) & {
            'context_resolution','row_reference_corrected_by_exact_quote','dependent_clause_review','classification_adjusted_from_source','normalization_required'})]
    groups=[]; sample=[]; size=0
    for item in selected:
        cost=sum(estimate_tokens(e['quote']) for e in item['evidence'])+estimate_tokens(item.get('checklist_candidate') or item['statement'])+100
        if sample and (len(sample)>=6 or size+cost>min(2200,model.context-850)):
            groups.append(sample); sample=[]; size=0
        sample.append(item); size+=cost
    if sample: groups.append(sample)
    for sample in groups:
        verdicts=evidence_verdicts(model,sample,by_key,on_metrics)
        fallback=[i for i,(item,result) in enumerate(zip(sample,verdicts)) if result and
                  (item.get('checklist_candidate',item['statement'])!=item['statement'] or item.get('interpretation_candidate'))]
        if fallback:
            # Rejecting a paraphrase does not establish that the cited original is unsupported.
            original_verdicts=evidence_verdicts(model,[sample[i] for i in fallback],by_key,on_metrics,original=True)
            for i,result in zip(fallback,original_verdicts):
                verdicts[i]=result
                if not result:
                    item=sample[i]
                    item.pop('checklist_candidate',None)
                    item.pop('interpretation_candidate',None)
                    item['verification_flags'].append('semantic_rewrite_reverted')
        for item,flag in zip(sample,verdicts):
            item['evidence_verification']='semantic_review_required' if flag else 'model_supported'
            if flag:
                if flag not in item['verification_flags']: item['verification_flags'].append(flag)
                item['uncertainty']='review_required'
            elif item.get('checklist_candidate'):
                item['normalized_requirement']=item['checklist_text']=item['checklist_candidate']
                if 'normalization_required' in item['verification_flags']:
                    item['verification_flags'].remove('normalization_required')
                if item.get('interpretation_candidate'):
                    item['contextual_interpretation']['note']=item['interpretation_candidate']
    for item in items:
        if item['evidence_verification']!='semantic_review_required' and item.get('checklist_candidate')==item['statement']:
            item['normalized_requirement']=item['statement']


def evidence_verdicts(model,sample,by_key,on_metrics,*,original=False):
    data=[]
    for i,item in enumerate(sample,1):
        statement=item['statement'] if original else item.get('checklist_candidate',item['statement'])
        row={'i':i,'type':item['type'],'category':item.get('category','other'),'mandatory':item['mandatory'],'statement':statement,
             'evidence':[local_text(e['quote']) for e in item['evidence']],
             'section':by_key[item['source_segment']].context[-140:]}
        if not original and item.get('interpretation_candidate'): row['context']=item['interpretation_candidate']
        data.append(row)
    verdicts=semantic_verdicts(model,data)
    on_metrics()
    return verdicts


def semantic_verdicts(model,data):
    row_ids=tuple(range(1,len(data)+1))
    schema=create_model('Verdicts',__base__=Verdicts,
                        unsupported=(list[Literal[row_ids]],Field(max_length=len(data))),
                        ambiguous=(list[Literal[row_ids]],Field(default_factory=list,max_length=len(data))))
    verdicts=model.generate(schema,
        'Identify actual discrepancies between each statement and its evidence. Paraphrases are valid. '
        'Check type, category, actor, obligation strength, negation, alternatives, quantity, unit and essential context, including table headers and acceptance criteria. '
        'If original_requirement is given, confirm the rewrite preserves its scope. Check any context note for unsupported statements. '
        'A separately testable action can be supported by compound evidence. Leave both arrays empty when supported. Return row IDs only.',
        data,output=210)
    invalid=set(verdicts.unsupported)
    unclear=set(verdicts.ambiguous)
    if not (invalid|unclear)<=set(row_ids):
        raise ModelError('Semantic verifier returned unknown row numbers','schema_error')
    return ['semantic_verifier_flagged' if i in invalid else 'semantic_context_ambiguous' if i in unclear else None for i in row_ids]


EXPLAIN = (
    'Explain the requirement in one short, standalone sentence in the source language. Use a direct verb and your own '
    'professional wording. State what must be done, provided or verified, or describe contextual information as such. '
    'Resolve a fragment using the cited context only when the relationship is clear. Preserve the responsible party, '
    'obligation strength, dates, units, thresholds, conditions and exceptions. Keep exact item identifiers and technical terms. '
    'Express table rows as ordinary sentences without spreadsheet coordinates or column separators. '
    'Add a second short sentence only if it clarifies how to apply the requirement or what remains unclear. '
    'Avoid repetition, quotations, advice and judgments about whether the bidder complies.'
)
TABLE_EXPLAIN = (
    ' If a row begins with an item or requirement ID, start the sentence with For item [ID], using the exact ID. '
    'For example, R-20 | C5=The service provider shall furnish a signed report within 5 days becomes '
    'For item R-20, the service provider must send a signed report within 5 days. '
    'Include a note only if it adds a source-backed qualifier or points out a specific unresolved detail.'
)


def explanation_source(requirement):
    baseline=requirement.get('normalized_requirement') or requirement.get('checklist_text') or requirement['statement']
    return {'original_requirement':baseline,'type':requirement['type'],'category':requirement['category'],
            'mandatory':requirement['mandatory'],'section':requirement.get('source_context',''),
            'actor':requirement.get('source_actor',''),'evidence':[e['quote'] for e in requirement['evidence']]}


def explanation_candidate(model,requirement,data,text,note):
    text,note=norm(text or ''),norm(note or '')
    sources={canonical(requirement['statement']),*(canonical(quote) for quote in data['evidence'])}
    if canonical(note) in (canonical(text),'') or canonical(note) in sources: note=''
    if (' | ' in text or not candidate_preserves_facts(text,data['original_requirement'],requirement['evidence'],requirement['mandatory']) or
            (canonical(text) in sources and not note)):
        return None
    return {'text':text,'note':note,'model':model.model,'prompt_version':PROMPT_VERSION}


def explanation_check(i,data,explanation):
    row={**data,'i':i,'statement':explanation['text']}
    if explanation['note']: row['context']=explanation['note']
    return row


def explain_requirement(model,requirement):
    data=explanation_source(requirement)
    task=EXPLAIN+(TABLE_EXPLAIN if ' | ' in data['original_requirement'] else '')
    result=model.generate(ComplianceExplanation,task+' Use text for the sentence and note for the optional clarification.',data,output=350)
    explanation=explanation_candidate(model,requirement,data,result.text,result.note)
    if not explanation:
        raise ModelError('The model did not produce a usable plain-language explanation. Review the original requirement and try again.','explanation_unverified')
    if semantic_verdicts(model,[explanation_check(1,data,explanation)])[0]:
        raise ModelError('The model could not verify the explanation against the source. The saved requirement is still available for review.','explanation_unverified')
    return explanation


def complete_explanations(model,items,on_metrics,*,on_start=lambda:None):
    """Give prose or table rows a focused rewrite pass when selection left raw wording."""
    groups=[]
    sample=[]
    size=0
    budget=min(2100,model.context-1000)
    for item in items:
        if (item['type'] in NON_OBLIGATIONS or item['evidence_verification']=='semantic_review_required' or
                'semantic_rewrite_reverted' in item['verification_flags']):
            continue
        text=item.get('normalized_requirement') or item['statement']
        table=' | ' in text
        raw=canonical(text)==canonical(item['statement'])
        if not (table or raw and (len(text)>145 or len(text.split())>=9 and STRONG.search(text))):
            continue
        source=explanation_source(item)
        cost=estimate_tokens(str(source))+120
        if cost>budget: continue
        if sample and (len(sample)==5 or size+cost>budget):
            groups.append(sample)
            sample=[]
            size=0
        sample.append((item,source))
        size+=cost
    if sample: groups.append(sample)
    if groups: on_start()
    for sample in groups:
        rows=[{'i':i,'text':data['original_requirement'],**data} for i,(_,data) in enumerate(sample,1)]
        task=EXPLAIN+(TABLE_EXPLAIN if any(' | ' in row['text'] for row in rows) else '')
        try:
            result=model.generate(Selections,task+' For each row return i, its original type, normalized and optional interpretation.',
                                  {'rows':rows},output=min(900,170*len(rows)+110))
            on_metrics()
            proposals={choice.i:choice for choice in result.items}
            candidates=[]
            for i,(item,data) in enumerate(sample,1):
                choice=proposals.get(i)
                if choice and (explanation:=explanation_candidate(model,item,data,choice.normalized,choice.interpretation)):
                    candidates.append((item,data,explanation))
            if not candidates: continue
            verdicts=semantic_verdicts(model,[explanation_check(i,data,value) for i,(_,data,value) in enumerate(candidates,1)])
            on_metrics()
            for (item,_,explanation),verdict in zip(candidates,verdicts):
                if not verdict: item['compliance_explanation']=explanation
        except ModelError:
            on_metrics()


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
        if (item.get('semantic_version') and old.get('semantic_version') and
                item.get('proposal_id')!=old.get('proposal_id')):
            # Reruns may assign a new proposal ID even for an already verified source span.
            # Never collapse different atomic proposals merely because they share a quotation.
            candidate=item.get('checklist_candidate') or item.get('normalized_requirement')
            previous=old.get('normalized_requirement')
            same_verified=(candidate and previous and norm(candidate).casefold()==norm(previous).casefold()
                           and item.get('source_span_id') and item['source_span_id']==old.get('source_span_id')
                           and item.get('type')==old.get('type') and item.get('mandatory')==old.get('mandatory')
                           and old.get('evidence_verification')=='model_supported' and old.get('review')!='rejected'
                           and not requirement_needs_review(old))
            if not same_verified: continue
        if item.get('source_actor') and old.get('source_actor') and canonical(item['source_actor'])!=canonical(old['source_actor']): continue
        if any(compare_tags(item['statement'],r)!=compare_tags(old['statement'],r) for r in (QUANTITY,GUARD)): continue
        a=item['evidence'][0]; b=old['evidence'][0]
        if (item.get('source_span_id') and item['source_span_id']==old.get('source_span_id')
            and text==other and item['type']==old['type'] and item['mandatory']==old['mandatory']):
            return old,'exact'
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


def consolidation_key(item):
    """Use equivalent normalized meaning only when actor, obligation and qualifiers agree."""
    if (not item.get('semantic_version') or item['type'] in NON_OBLIGATIONS or
            item.get('review')=='rejected' or item.get('uncertainty')=='review_required'):
        return None
    text=item.get('normalized_requirement')
    if not text: return None
    # Keep decimal points, unit separators, polarity and actors in the identity.
    normalized=norm(re.sub(r'\b(?:must|shall|is required to|are required to)\b','',text,flags=re.I)).casefold().rstrip('.')
    normalized=re.sub(r'^(?:the|a|an)\s+','',normalized)
    if len(normalized.split())<4 and not item.get('source_actor'): return None
    section=scope_key(item)
    # A heading can supply a scope absent from the standalone text.
    if section in {'requirements','technical requirements','functional requirements','in scope','scope','specifications'}:
        section=''
    return (item['type'],item['mandatory'],canonical(item.get('source_actor','')),section,
            normalized,compare_tags(text,QUANTITY),compare_tags(text,GUARD))


class Equivalences(Strict):
    equivalent: list[int] = Field(max_length=6)


def equivalence_compatible(a,b,key,other):
    if not key or not other or key[:3]!=other[:3] or key[5:]!=other[5:]: return False
    if key[3]==other[3]: return True
    # Cross-section comparison is allowed only within an explicitly identified source document.
    # Require the verifier to see both scopes; table rows with different headings can encode distinct actors.
    return bool(a.get('document_id') and a['document_id']==b.get('document_id') and
                not any(e.get('column') is not None for row in (a,b) for e in row.get('evidence',[])))


def check_equivalence(model,items,existing,on_metrics=lambda:None):
    pairs=[]
    indexed=[(row,key) for row in existing if row.get('id') and (key:=consolidation_key(row))]
    for item in items:
        key=consolidation_key(item)
        if not key: continue
        words=set(re.findall(r'\w+',key[4]))
        if len(words)<4: continue
        best=None; best_overlap=.42
        for old,other in indexed:
            if item.get('id')==old['id'] or key==other or not equivalence_compatible(item,old,key,other): continue
            other_words=set(re.findall(r'\w+',other[4]))
            overlap=len(words&other_words)/max(1,len(words|other_words))
            # A shorter paraphrase can be a candidate, never an automatic merge.
            containment=len(words&other_words)/max(1,min(len(words),len(other_words)))
            score=max(overlap,containment*.75)
            if score>best_overlap:
                best=old; best_overlap=score
        if best: pairs.append((item,best))
        if item.get('id'): indexed.append((item,key))
    if not pairs: return False
    for start in range(0,len(pairs),4):
        group=pairs[start:start+4]
        data=[{'i':i,'a':a['normalized_requirement'],'b':b['normalized_requirement'],
               'section':a.get('source_context',''),'other_section':b.get('source_context',''),
               'a_evidence':[e['quote'] for e in a.get('evidence',[])[:3]],
               'b_evidence':[e['quote'] for e in b.get('evidence',[])[:3]]} for i,(a,b) in enumerate(group,1)]
        result=model.generate(Equivalences,
            'Return only IDs of identical actionable facts. Both directions must entail the same actor, action, objects, '
            'scope, quantities, thresholds, trigger, exceptions and obligation strength. Check both sections and evidence. '
            'Similar or overlapping facts, different recipients and complementary details are distinct.',data,output=160)
        on_metrics()
        if not set(result.equivalent)<=set(range(1,len(group)+1)):
            raise ModelError('Equivalence verifier returned unknown row numbers','schema_error')
        for i,(item,previous) in enumerate(group,1):
            if i in result.equivalent: item['equivalent_to']=previous['id']
    return True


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
