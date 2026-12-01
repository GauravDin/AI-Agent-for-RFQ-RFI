"""Reproducible procurement fixtures, with expectations authored before model runs."""
from pathlib import Path


WAKEFIT = [
    ('text queries', ['conversational queries', 'text-based'], False),
    ('recommendation inputs', ['recommendations', 'customer inputs'], False),
    ('refine suggestions', ['refine', 'suggestions|results'], False),
    ('session context', ['multi-turn|previous query', 'context'], False),
    ('free-form requests', ['free-form', 'requests'], False),
    ('product attributes', ['attributes', 'seating capacity'], False),
    ('product filters', ['filters', 'best sellers'], False),
    ('conditional personalization', ['history', 'if available'], False),
    ('friendly tone', ['friendly tone', 'shopping assistant'], False),
    ('helpful suggestions', ['helpful suggestions'], False),
    ('clarifying questions', ['clarifying questions'], False),
    ('feedback loop', ['feedback loop'], False),
]

ESCALATION = [
    ('defined inbox',['defined inbox'],False),('classify and map issues',['problem classification','team mapping'],False),
    ('ticket system',['ticket creation','tracking system'],False),('chasers and alerts',['email chasers','escalation alerts'],False),
    ('trends dashboard',['reporting dashboard','grievance trends'],False),('entity extraction',['order id','delivery date'],False),
    ('problem type',['problem type','wrong item'],False),('severity',['severity','urgency'],False),
    ('responsible team',['responsible team','extracted details'],False),('assign tickets',['creates and assigns tickets'],False),
    ('team notification',['notification','mapped team'],False),('unique ticket',['unique ticket'],False),
    ('sync status',['status updates','synced periodically'],False),('SLA reminders',['reminder emails','no progress within sla'],False),
    ('persistent delays',['escalation triggered','if delays persist'],False),('daily digest',['daily email digest','stakeholders'],False),
    ('urgent channel alerts',['slack/email','urgent cases'],False),('open threads',['highlight unresolved','open threads'],False),
    ('clustering',['clusters similar grievances','multiple orders'],False),('impact',['quantifies total impact'],False),
    ('route escalation',['escalation ticket','routes to cet'],False),('scale',['10,000+','emails/month'],False),
    ('PII masking',['mask pii'],False),('role access',['role-based access'],False),('quality',['90%','classification and routing'],False),
    ('response SLA',['responses within agreed sla'],False),('integration',['gmail/outlook','jira/servicenow'],False),
]

REAL_FORMAT_PROBES = {
    'D&A RFPs/Charger Installation Process_Vendor Document.pptx': [
        ('dealer survey alert',['site survey not completed','notify dealer'],False),
        ('installation time',['installation team','within three days of charger delivery'],False),
    ],
    'D&A RFPs/KCC Requirements/Centralized Work Queue Requirements v1.docx': [
        ('queue visibility',['centralized queue','assigned tasks'],False),
        ('status in requirements',['requirements should include','status'],False),
    ],
    'D&A RFPs/Crompton Mobile App Requirement/Scope of Native Mobile App_ Crompton120825.xlsx': [
        ('splash screen',['splash screen','application is launching'],False),
        ('verification',['mobile number','otp authentication'],False),
    ],
}


def fixtures(folder):
    from docx import Document
    from openpyxl import Workbook
    from PIL import Image, ImageDraw, ImageFont
    from pptx import Presentation
    from pptx.util import Inches
    import pymupdf

    folder = Path(folder); folder.mkdir(parents=True, exist_ok=True)
    specs = {}

    pdf=folder/'technical.pdf'
    with pymupdf.open() as doc:
        page=doc.new_page()
        page.insert_text((60,72),'Functional and operational requirements',fontsize=14)
        page.insert_text((60,110),'The supplier shall encrypt backups using AES-256.')
        page.insert_text((60,145),'The service must retain audit logs for at least 90 days.')
        page.insert_text((60,175),'Do not copy customer records outside the approved region.')
        page.insert_text((60,215),'Objective: improve the onboarding experience.')
        if not pdf.exists(): doc.save(pdf)
    specs[pdf]=[('encryption',['encrypt backups','aes-256'],True),('retention',['audit logs','at least 90 days'],True),('copy prohibition',['do not copy','approved region'],False)]

    word=folder/'schedule.docx'
    doc=Document(); doc.add_heading('Submission and support',1)
    doc.add_paragraph('The bidder shall submit the signed pricing sheet by 16:00 on 30 April 2027.')
    doc.add_paragraph('If the integration is enabled, the bidder must provide a support contact.')
    tab=doc.add_table(rows=2,cols=2)
    tab.rows[0].cells[0].text='Deliverable'; tab.rows[0].cells[1].text='Acceptance'
    tab.rows[1].cells[0].text='Training guide'; tab.rows[1].cells[1].text='Required before launch'
    if not word.exists(): doc.save(word)
    specs[word]=[('submission',['signed pricing sheet','16:00','30 april 2027'],True),('conditional contact',['if the integration is enabled','support contact'],True),('training',['training guide','before launch'],True)]

    excel=folder/'capacity.xlsx'
    book=Workbook(); sheet=book.active; sheet.title='Capacity'
    sheet.merge_cells('A1:C1'); sheet['A1']='Technical specifications'
    sheet.append(['Control','Requirement','Priority'])
    sheet.append(['Throughput','The system shall support 1,200 requests per minute','Mandatory'])
    sheet.append(['Archive','The archive must retain 5 TB for 12 months','Mandatory'])
    sheet.append(['UI','A dark theme is optional','Optional'])
    if not excel.exists(): book.save(excel)
    specs[excel]=[('throughput',['1,200 requests per minute'],True),('archive',['5 tb','12 months'],True),('theme',['dark theme'],False)]

    slides=folder/'delivery.pptx'
    presentation=Presentation(); slide=presentation.slides.add_slide(presentation.slide_layouts[6])
    for y, text in [(1,'Delivery requirements'),(2,'The supplier shall deliver the migration plan within 15 days.'),(3,'Legacy data cleansing is excluded from scope.')]:
        slide.shapes.add_textbox(Inches(1),Inches(y),Inches(8),Inches(.6)).text=text
    slide.notes_slide.notes_text_frame.text='The bidder must demonstrate recovery within 45 minutes.'
    if not slides.exists(): presentation.save(slides)
    specs[slides]=[('migration plan',['migration plan','within 15 days'],True),('exclusion',['data cleansing','excluded'],False),('recovery',['demonstrate recovery','45 minutes'],True)]

    scan=folder/'scanned.pdf'
    image=Image.new('RGB',(1400,550),'white'); drawing=ImageDraw.Draw(image); font=ImageFont.load_default(size=45)
    drawing.multiline_text((55,60),'SLA requirements\n\nThe supplier shall acknowledge alerts within 15 minutes.\n\nDo not disable monitoring during maintenance.',font=font,fill='black')
    with pymupdf.open() as doc:
        from io import BytesIO
        raw=BytesIO(); image.save(raw,format='PNG'); page=doc.new_page(width=840,height=330); page.insert_image(page.rect,stream=raw.getvalue())
        if not scan.exists(): doc.save(scan)
    specs[scan]=[('alert acknowledgment',['acknowledge alerts','within 15 minutes'],True),('monitoring',['do not disable monitoring','maintenance'],False)]

    holdout=folder/'holdout.txt'
    if not holdout.exists():
        holdout.write_text('Vendor response checklist\nSend a current liability insurance certificate.\nExport functionality is desirable.\nExclusion: Existing customer invoices are out of scope.\nUnless waived in writing, the supplier shall indemnify the customer for third-party IP claims.\nStatement of intent: We aim to simplify service operations.\n',encoding='utf-8')
    specs[holdout]=[('insurance',['liability insurance certificate'],False),('preference',['export functionality','desirable'],False),('exclusion',['invoices','out of scope'],False),('indemnity',['unless waived in writing','indemnify','third-party ip'],True)]
    return specs
