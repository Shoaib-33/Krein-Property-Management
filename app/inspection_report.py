"""The structured inspection report: room by room checks, findings with photos and action points, meter readings,
installations, keys, a summary and the tenant's signature. Filled in on a phone during the inspection and saved as it
goes; finalizing turns it into a PDF (Dutch with English below) that is kept with the tenancy and shared with the tenant.

The report is stored as JSON in inspections.report. Every save is checked against TEMPLATE, so only known fields and
photos of this inspection are kept. Photos are documents of kind PHOTO_KIND, linked through documents.inspection_id;
they stay out of the document lists and are only shown inside the report."""
import base64
import io
import json
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from . import db
from .db import audit, connect, now, transaction
from .security import current_user, linked, record

router = APIRouter()

PHOTO_KIND = 'Inspection photo'
ROLES = ('inspector', 'property', 'finance', 'manager', 'landlord')
MAX_REPORT = 400_000          # characters of JSON
MAX_PHOTOS = 400
ANSWERS = ('yes', 'no', 'na')

# ---- the checklist -----------------------------------------------------------------------------------------------
C = {   # code: (Dutch, English)
    'walls_clean': ('Muren schoon en zonder gaten', 'Walls clean and free of holes'),
    'walls_white': ('Muren wit / neutraal', 'Walls white / neutral'),
    'no_wallpaper': ('Muren vrij van behang', 'Walls free of wallpaper'),
    'ceiling': ('Plafond in orde', 'Ceiling in order'),
    'floor': ('Vloer in orde', 'Floor in order'),
    'windows': ('Ramen, kozijnen en glas in orde', 'Windows, frames and glass in order'),
    'doors': ('Deuren, hang- en sluitwerk in orde', 'Doors, hinges and locks in order'),
    'sockets': ('Stopcontacten, schakelaars en verlichting werken', 'Sockets, switches and lights work'),
    'heating': ('Verwarming / radiator werkt', 'Heating / radiator works'),
    'no_damp': ('Geen vocht of schimmel', 'No damp or mould'),
    'clean': ('Ruimte schoon en leeg', 'Room clean and empty'),
    'stairs': ('Trap en leuning in orde', 'Stairs and handrail in order'),
    'front_door': ('Voordeur, bel en brievenbus in orde', 'Front door, doorbell and letterbox in order'),
    'worktop': ('Aanrecht en kastjes in orde', 'Worktop and cupboards in order'),
    'appliances': ('Apparatuur werkt (kookplaat, oven, afzuigkap)', 'Appliances work (hob, oven, extractor hood)'),
    'taps': ('Kranen en afvoer werken, niets lekt', 'Taps and drains work, nothing leaks'),
    'sanitary': ('Sanitair heel (wc, wastafel, douche of bad)', 'Sanitary ware intact (toilet, basin, shower or bath)'),
    'tiles': ('Tegels en kitranden in orde', 'Tiles and sealant in order'),
    'ventilation': ('Ventilatie werkt', 'Ventilation works'),
    'paving': ('Bestrating / vloer in orde', 'Paving / floor in order'),
    'fencing': ('Schutting, hekwerk of balustrade in orde', 'Fence, gate or railing in order'),
    'tidy': ('Opgeruimd en vrij van afval', 'Tidy and free of rubbish'),
}
INDOOR = ['walls_clean', 'walls_white', 'no_wallpaper', 'ceiling', 'floor', 'windows', 'doors', 'sockets', 'heating', 'no_damp', 'clean']
SPACE = ['floor', 'doors', 'sockets', 'no_damp', 'clean']
ROOMS = {   # type: (Dutch, English, checks)
    'hallway': ('Hal / entree', 'Hallway / entrance', ['front_door', 'stairs'] + INDOOR),
    'living': ('Woonkamer', 'Living room', INDOOR),
    'kitchen': ('Keuken', 'Kitchen', INDOOR + ['worktop', 'appliances', 'taps', 'ventilation']),
    'bathroom': ('Badkamer', 'Bathroom', INDOOR + ['sanitary', 'taps', 'tiles', 'ventilation']),
    'toilet': ('Toilet', 'Toilet', INDOOR + ['sanitary', 'taps', 'tiles', 'ventilation']),
    'bedroom': ('Slaapkamer', 'Bedroom', INDOOR),
    'office': ('Kantoor / bedrijfsruimte', 'Office / business space', INDOOR),
    'attic': ('Zolder', 'Attic', SPACE),
    'basement': ('Kelder', 'Basement', SPACE),
    'storage': ('Berging', 'Storage room', SPACE),
    'garage': ('Garage', 'Garage', SPACE),
    'balcony': ('Balkon', 'Balcony', ['paving', 'fencing', 'tidy']),
    'garden': ('Tuin', 'Garden', ['paving', 'fencing', 'tidy']),
    'other': ('Overige ruimte', 'Other space', INDOOR),
}
METERS = {   # code: (Dutch, English)
    'elec_low': ('Elektra (laag tarief)', 'Electricity (low tariff)'),
    'elec_high': ('Elektra (hoog tarief)', 'Electricity (high tariff)'),
    'feed_low': ('Teruglevering (laag tarief)', 'Feed-in (low tariff)'),
    'feed_high': ('Teruglevering (hoog tarief)', 'Feed-in (high tariff)'),
    'gas': ('Gas', 'Gas'),
    'water': ('Water', 'Water'),
    'heat': ('Warmte / stadsverwarming', 'Heat / district heating'),
}
INSTALL = {
    'fusebox': ('Meterkast / groepenkast in orde', 'Meter cupboard / fuse box in order'),
    'earth_leakage': ('Aardlekschakelaar aanwezig', 'Residual current device present'),
    'smoke': ('Rookmelders aanwezig en werkend', 'Smoke detectors present and working'),
    'co': ('CO-melder aanwezig (bij gas of open verbranding)', 'CO detector present (with gas or open combustion)'),
    'boiler': ('CV-ketel / warmtepomp werkt', 'Boiler / heat pump works'),
    'hot_water': ('Warm water werkt', 'Hot water works'),
    'mech_vent': ('Mechanische ventilatie werkt', 'Mechanical ventilation works'),
}
KEYS = {
    'front': ('Voordeur', 'Front door'), 'back': ('Achterdeur', 'Back door'), 'mailbox': ('Brievenbus', 'Letterbox'),
    'storage': ('Berging', 'Storage'), 'building': ('Portiek / centrale toegang', 'Building entrance'), 'other': ('Overig', 'Other'),
}
CONDITION = {'good': ('Goed', 'Good'), 'fair': ('Redelijk', 'Fair'), 'poor': ('Slecht', 'Poor')}
WHO = {'landlord': ('Verhuurder', 'Landlord'), 'tenant': ('Huurder', 'Tenant'), 'contractor': ('Aannemer / vakman', 'Contractor')}
KINDS_NL = {'Move-in': 'Ingangsinspectie', 'Move-out': 'Eindinspectie', 'Periodic': 'Periodieke inspectie', 'Repair': 'Inspectie na reparatie'}


def template():
    """The checklist for the editor, so the screens and the PDF use the same questions."""
    pair = lambda d: [{'code': k, 'nl': v[0], 'en': v[1]} for k, v in d.items()]
    return {'checks': {k: {'nl': v[0], 'en': v[1]} for k, v in C.items()},
            'rooms': [{'type': k, 'nl': v[0], 'en': v[1], 'checks': v[2]} for k, v in ROOMS.items()],
            'meters': pair(METERS), 'install': pair(INSTALL), 'keys': pair(KEYS), 'condition': pair(CONDITION), 'who': pair(WHO),
            'default_rooms': ['hallway', 'living', 'kitchen', 'bathroom', 'toilet', 'bedroom']}


# ---- checking what the editor sends ---------------------------------------------------------------------------------
def _s(v, n=2000):
    return str(v or '').strip()[:n] if isinstance(v, (str, int, float)) else ''


def _photos(v, allowed):
    out = []
    for x in v if isinstance(v, list) else []:
        try:
            x = int(x)
        except (TypeError, ValueError):
            continue
        if x in allowed and x not in out:
            out.append(x)
    return out


def _answer(v):
    return v if v in ANSWERS else ''


def clean(report, allowed):
    """Keeps only known fields; photos must be of this inspection."""
    if not isinstance(report, dict):
        raise HTTPException(422, 'The report is not valid.')
    rooms = []
    for i, r in enumerate(report.get('rooms') if isinstance(report.get('rooms'), list) else []):
        if not isinstance(r, dict) or r.get('type') not in ROOMS or i >= 40:
            continue
        checks = r.get('checks') if isinstance(r.get('checks'), dict) else {}
        findings = []
        for f in r.get('findings') if isinstance(r.get('findings'), list) else []:
            if isinstance(f, dict) and (_s(f.get('text')) or f.get('photos')):
                findings.append({'text': _s(f.get('text')), 'check': f.get('check') if f.get('check') in C else '', 'action': bool(f.get('action')), 'who': f.get('who') if f.get('who') in WHO else '',
                                 'photos': _photos(f.get('photos'), allowed), 'job_id': int(f['job_id']) if str(f.get('job_id') or '').isdigit() else None})
        rooms.append({'id': _s(r.get('id'), 40) or f'r{i}', 'type': r['type'], 'name': _s(r.get('name'), 80) or ROOMS[r['type']][0],
                      'checks': {k: _answer(checks.get(k)) for k in ROOMS[r['type']][2] if _answer(checks.get(k))},
                      'remarks': _s(r.get('remarks')), 'photos': _photos(r.get('photos'), allowed), 'findings': findings[:30]})
    m = report.get('meters') if isinstance(report.get('meters'), dict) else {}
    meters = {}
    for k in METERS:
        x = m.get(k) if isinstance(m.get(k), dict) else {}
        if _s(x.get('value'), 40) or x.get('photos'):
            meters[k] = {'value': _s(x.get('value'), 40), 'number': _s(x.get('number'), 40), 'photos': _photos(x.get('photos'), allowed)}
    meters['feed_in'] = _answer(m.get('feed_in'))
    meters['remarks'] = _s(m.get('remarks'))
    ins = report.get('install') if isinstance(report.get('install'), dict) else {}
    install = {k: _answer(ins.get(k)) for k in INSTALL if _answer(ins.get(k))}
    install.update({'boiler_service': _s(ins.get('boiler_service'), 40), 'remarks': _s(ins.get('remarks')), 'photos': _photos(ins.get('photos'), allowed)})
    ky = report.get('keys') if isinstance(report.get('keys'), dict) else {}
    keys = {}
    for k in KEYS:
        try:
            n = int(ky.get(k) or 0)
        except (TypeError, ValueError):
            n = 0
        if 0 < n < 100:
            keys[k] = n
    keys['remarks'] = _s(ky.get('remarks'))
    sm = report.get('summary') if isinstance(report.get('summary'), dict) else {}
    actions = [{'text': _s(a.get('text')), 'who': a.get('who') if a.get('who') in WHO else '', 'job_id': int(a['job_id']) if str(a.get('job_id') or '').isdigit() else None}
               for a in (sm.get('actions') if isinstance(sm.get('actions'), list) else []) if isinstance(a, dict) and _s(a.get('text'))][:40]
    summary = {'condition': sm.get('condition') if sm.get('condition') in CONDITION else '', 'impression': _s(sm.get('impression'), 4000),
               'next_steps': _s(sm.get('next_steps'), 4000), 'actions': actions, 'present': _s(sm.get('present'), 300)}
    return {'version': 1, 'rooms': rooms, 'meters': meters, 'install': install, 'keys': keys, 'summary': summary}


def missing(report):
    """What still has to be filled in before the report can be finalized."""
    out = []
    if not report or not report.get('rooms'):
        return ['Add at least one room.']
    for r in report['rooms']:
        open_ = [k for k in ROOMS[r['type']][2] if not r['checks'].get(k)]
        if open_:
            out.append(f"{r['name']}: {len(open_)} question(s) not answered.")
    if not any(report['meters'].get(k, {}).get('value') for k in METERS):
        out.append('Meter readings: fill in at least one reading.')
    if not report['summary'].get('condition'):
        out.append('Summary: choose the overall condition.')
    return out


def _photo_ids(conn, inspection_id):
    return {r['id'] for r in conn.execute('SELECT id FROM documents WHERE inspection_id=? AND kind=?', (inspection_id, PHOTO_KIND))}


def _draft(conn, inspection_id, user):
    row = record(conn, 'inspections', inspection_id, user, ROLES)
    if row['status'] != 'draft':
        raise HTTPException(409, 'This inspection is final and can no longer be changed.')
    return row


def load(row):
    try:
        return json.loads(row['report']) if row.get('report') else None
    except ValueError:
        return None


# ---- endpoints ------------------------------------------------------------------------------------------------------
@router.get('/api/inspections/template')
def get_template(user=Depends(current_user)):
    return template()


@router.post('/api/inspections/{inspection_id}/report')
def save_report(inspection_id: int, data: dict, user=Depends(current_user)):
    with transaction() as conn:
        row = _draft(conn, inspection_id, user)
        report = clean(data.get('report'), _photo_ids(conn, inspection_id))
        text = json.dumps(report, ensure_ascii=False, separators=(',', ':'))
        if len(text) > MAX_REPORT:
            raise HTTPException(422, 'The report is too long. Shorten the remarks.')
        conn.execute('UPDATE inspections SET report=? WHERE id=?', (text, inspection_id))
        if not row.get('report'):
            audit(conn, user['id'], row['company_id'], 'started_report', 'inspection', inspection_id, {})
    return {'ok': True, 'missing': missing(report)}


@router.post('/api/inspections/{inspection_id}/photos')
async def add_photo(inspection_id: int, file: UploadFile = File(...), user=Depends(current_user)):
    from .main import read_upload, save_document
    with connect() as conn:
        row = _draft(conn, inspection_id, user)
        if len(_photo_ids(conn, inspection_id)) >= MAX_PHOTOS:
            raise HTTPException(422, f'An inspection can hold at most {MAX_PHOTOS} photos.')
    upload = await read_upload(file)
    if not upload[1].startswith('image/'):
        raise HTTPException(422, 'Only photos (JPEG, PNG or WebP) can be added here.')
    with transaction() as conn:
        row = _draft(conn, inspection_id, user)
        doc_id = save_document(conn, row['company_id'], row['contract_id'], user['id'], PHOTO_KIND, upload)
        conn.execute('UPDATE documents SET inspection_id=? WHERE id=?', (inspection_id, doc_id))
    return {'id': doc_id}


@router.post('/api/inspections/{inspection_id}/photos/{document_id}/remove')
def remove_photo(inspection_id: int, document_id: int, user=Depends(current_user)):
    with transaction() as conn:
        row = _draft(conn, inspection_id, user)
        doc = conn.execute('SELECT * FROM documents WHERE id=? AND inspection_id=? AND kind=?', (document_id, inspection_id, PHOTO_KIND)).fetchone()
        if not doc:
            raise HTTPException(404, 'Photo not found.')
        conn.execute('DELETE FROM documents WHERE id=?', (document_id,))
        audit(conn, user['id'], row['company_id'], 'removed_photo', 'inspection', inspection_id, {'document_id': document_id})
    (db.DATA_DIR / 'uploads' / doc['file_key']).unlink(missing_ok=True)
    return {'removed': True}


def finalize_report(conn, row, user, data):
    """Called by the finalize endpoint for an inspection with a report: stores the tenant's signature, makes the PDF
    and attaches it as the inspection's report document. Returns the document id."""
    report = load(row)
    gaps = missing(report)
    if gaps:
        raise HTTPException(422, 'The report is not complete yet: ' + ' '.join(gaps))
    name = _s(data.get('tenant_name'), 200)
    image = data.get('tenant_signature')
    image = '' if image is None or image == '' else image
    if image != '':
        if not (isinstance(image, str) and image.startswith('data:image/png;base64,') and len(image) < 300_000):
            raise HTTPException(422, 'The signature could not be read. Sign again.')
        if not name:
            raise HTTPException(422, 'Fill in the name of the person who signed.')
    report['tenant_sign'] = {'name': name, 'image': image, 'at': now()} if image else {'name': '', 'image': '', 'absent': True}
    conn.execute('UPDATE inspections SET report=? WHERE id=?', (json.dumps(report, ensure_ascii=False, separators=(',', ':')), row['id']))
    row = {**row, 'report': json.dumps(report)}
    pdf = report_pdf(conn, row, _s(data.get('signature_name'), 200))
    from .main import save_document
    upload = (pdf, 'application/pdf', '.pdf', f"inspectierapport-{row['inspected_on']}-{row['id']}.pdf")
    doc_id = save_document(conn, row['company_id'], row['contract_id'], user['id'], 'Inspection report', upload)
    conn.execute('UPDATE inspections SET document_id=? WHERE id=?', (doc_id, row['id']))
    return doc_id


@router.get('/api/inspections/{inspection_id}/preview')
def preview(inspection_id: int, user=Depends(current_user)):
    """The PDF as it will look, before finalizing."""
    from fastapi.responses import Response
    with connect() as conn:
        row = record(conn, 'inspections', inspection_id, user, ROLES)
        if not load(row):
            raise HTTPException(404, 'This inspection has no report yet.')
        pdf = report_pdf(conn, row, row.get('signature_name') or '', draft=row['status'] == 'draft')
    return Response(pdf, media_type='application/pdf', headers={'Content-Disposition': f'inline; filename="inspectie-{inspection_id}.pdf"'})


# ---- the PDF --------------------------------------------------------------------------------------------------------
def report_pdf(conn, row, inspector, draft=False):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import HRFlowable, Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from .agreement_pdf import GREEN, INK, LINE, MUTED, PALE, NumberedCanvas
    from . import brand

    report = load(row) or {}
    contract = linked(conn, 'contracts', row['contract_id'], row['company_id'])
    prop = linked(conn, 'properties', contract['property_id'], row['company_id'])
    tenant = linked(conn, 'tenants', contract['tenant_id'], row['company_id'])
    company = dict(conn.execute('SELECT * FROM companies WHERE id=?', (row['company_id'],)).fetchone())
    files = {r['id']: r['file_key'] for r in conn.execute('SELECT id,file_key FROM documents WHERE inspection_id=?', (row['id'],))}

    stream = io.BytesIO()
    width = A4[0] - 44 * mm
    doc = SimpleDocTemplate(stream, pagesize=A4, leftMargin=22 * mm, rightMargin=22 * mm, topMargin=18 * mm, bottomMargin=24 * mm,
                            title=f"Inspectierapport {prop['address']}", author=brand.full())
    base = getSampleStyleSheet()
    body = ParagraphStyle('body', parent=base['Normal'], fontName='Helvetica', fontSize=9.4, leading=13, textColor=INK)
    S = {'body': body,
         'title': ParagraphStyle('t', parent=body, fontName='Helvetica-Bold', fontSize=20, leading=24),
         'sub': ParagraphStyle('s', parent=body, fontName='Helvetica-Oblique', fontSize=10.5, leading=14, textColor=MUTED),
         'h2': ParagraphStyle('h2', parent=body, fontName='Helvetica-Bold', fontSize=12, leading=15, textColor=GREEN, spaceBefore=12),
         'h2en': ParagraphStyle('h2en', parent=body, fontName='Helvetica-Oblique', fontSize=8.6, leading=11, textColor=MUTED, spaceAfter=4),
         'small': ParagraphStyle('sm', parent=body, fontSize=8.2, leading=11, textColor=MUTED),
         'cell': ParagraphStyle('c', parent=body, fontSize=8.8, leading=11.5),
         'cellb': ParagraphStyle('cb', parent=body, fontName='Helvetica-Bold', fontSize=8.8, leading=11.5)}
    P = lambda t, s='body': Paragraph(t, S[s])
    esc = lambda t: escape(str(t or '')).replace('\n', '<br/>')
    ANS = {'yes': ('Ja', colors.HexColor('#176b55')), 'no': ('Nee', colors.HexColor('#b42318')), 'na': ('n.v.t.', MUTED)}

    def heading(nl, en):
        return [P(esc(nl), 'h2'), P(esc(en), 'h2en')]

    def table(rows, widths, header=True):
        t = Table(rows, colWidths=widths, repeatRows=1 if header else 0)
        style = [('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LINEBELOW', (0, 0), (-1, -1), .4, LINE), ('TOPPADDING', (0, 0), (-1, -1), 3), ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
                 ('LEFTPADDING', (0, 0), (-1, -1), 4), ('RIGHTPADDING', (0, 0), (-1, -1), 4)]
        if header:
            style.append(('BACKGROUND', (0, 0), (-1, 0), PALE))
        t.setStyle(TableStyle(style))
        return t

    def photos(ids, size=52):
        cells = []
        for pid in ids:
            key = files.get(pid)
            if not key:
                continue
            try:
                path = db.DATA_DIR / 'uploads' / key
                iw, ih = ImageReader(str(path)).getSize()
                scale = min(size * mm / iw, size * mm / ih)
                cells.append(Image(str(path), width=iw * scale, height=ih * scale))
            except Exception:
                continue
        if not cells:
            return []
        per = int(width // ((size + 4) * mm)) or 1
        grid = [cells[i:i + per] + [''] * (per - len(cells[i:i + per])) for i in range(0, len(cells), per)]
        t = Table(grid, colWidths=[width / per] * per)
        t.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LEFTPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 5)]))
        return [Spacer(1, 3), t]

    kind_nl = KINDS_NL.get(row['kind'], row['kind'])
    story = []
    if draft:
        story.append(P('<font color="#b42318"><b>CONCEPT – nog niet definitief / DRAFT – not final</b></font>'))
    story += [P(esc(brand.full()), 'sub'), P('INSPECTIERAPPORT', 'title'), P(f'Inspection report · {esc(row["kind"])}', 'sub'), Spacer(1, 4),
              HRFlowable(width='100%', thickness=2, color=GREEN), Spacer(1, 6)]
    info = [['Woning / Property', f"{prop['address']}, {prop.get('postcode') or ''} {prop['city']}".replace(' ,', ',')],
            ['Huurder / Tenant', tenant['name']], ['Soort inspectie / Type', f"{kind_nl} / {row['kind']}"],
            ['Datum / Date', _date(row['inspected_on'])], ['Verhuurder / Landlord', company['name']]]
    if report.get('summary', {}).get('present'):
        info.append(['Aanwezig / Present', report['summary']['present']])
    story.append(table([[P(esc(a), 'cellb'), P(esc(b), 'cell')] for a, b in info], [width * .3, width * .7], header=False))

    # summary first: the overall picture
    sm = report.get('summary', {})
    story += heading('Samenvatting', 'Summary')
    cond = CONDITION.get(sm.get('condition'))
    if cond:
        story.append(P(f'<b>Algemene staat / Overall condition:</b> {cond[0]} / {cond[1]}'))
    if sm.get('impression'):
        story += [Spacer(1, 3), P('<b>Indruk / Impression</b>'), P(esc(sm['impression']))]
    actions = [(r['name'], f) for r in report.get('rooms', []) for f in r['findings'] if f.get('action')] + [('', a) for a in sm.get('actions', [])]
    if actions:
        story += [Spacer(1, 5), P('<b>Actiepunten / Action points</b>')]
        story.append(table([[P('Ruimte / Room', 'cellb'), P('Actie / Action', 'cellb'), P('Wie / Who', 'cellb')]] +
                           [[P(esc(room or '—'), 'cell'), P(esc(a['text']), 'cell'), P(esc(WHO[a['who']][0] if a.get('who') else '—'), 'cell')] for room, a in actions],
                           [width * .25, width * .55, width * .2]))
    if sm.get('next_steps'):
        story += [Spacer(1, 5), P('<b>Vervolgstappen / Next steps</b>'), P(esc(sm['next_steps']))]

    # utilities and installations
    m = report.get('meters', {})
    story += heading('Meterstanden', 'Meter readings')
    mrows = [[P('Meter', 'cellb'), P('Stand / Reading', 'cellb'), P('Meternummer / Meter no.', 'cellb')]]
    mrows += [[P(esc(f'{METERS[k][0]} / {METERS[k][1]}'), 'cell'), P(esc(m[k]['value']), 'cell'), P(esc(m[k].get('number') or '—'), 'cell')] for k in METERS if k in m]
    story.append(table(mrows, [width * .45, width * .25, width * .3]) if len(mrows) > 1 else P('Geen meterstanden ingevuld. / No readings filled in.', 'small'))
    if m.get('feed_in'):
        story.append(P(f"Wordt er elektra teruggeleverd? / Electricity fed back? <b>{ANS[m['feed_in']][0]}</b>", 'small'))
    if m.get('remarks'):
        story.append(P(esc(m['remarks'])))
    story += photos([p for k in METERS if k in m for p in m[k]['photos']], 40)

    ins = report.get('install', {})
    story += heading('Installaties', 'Installations')
    irows = [[P(esc(f'{v[0]} / {v[1]}'), 'cell'), P(f'<font color="{ANS[ins[k]][1].hexval()}"><b>{ANS[ins[k]][0]}</b></font>', 'cell')] for k, v in INSTALL.items() if ins.get(k)]
    if ins.get('boiler_service'):
        irows.append([P('Laatste onderhoud CV / Last boiler service', 'cell'), P(esc(ins['boiler_service']), 'cell')])
    if irows:
        story.append(table(irows, [width * .78, width * .22], header=False))
    elif not ins.get('remarks'):
        story.append(P('Niet ingevuld. / Not filled in.', 'small'))
    if ins.get('remarks'):
        story += [Spacer(1, 3), P(esc(ins['remarks']))]
    story += photos(ins.get('photos', []), 40)

    # rooms
    room_head = heading('Ruimtes', 'Rooms')
    for r in report.get('rooms', []):
        block, room_head = room_head + [P(f"<b>{esc(r['name'])}</b> <font color='#687b74'>· {esc(ROOMS[r['type']][1])}</font>", 'body'), Spacer(1, 2)], []
        crow = []
        for k in ROOMS[r['type']][2]:
            a = r['checks'].get(k)
            if a:
                crow.append([P(esc(C[k][0]) + f"<br/><font size='7.5' color='#687b74'>{esc(C[k][1])}</font>", 'cell'),
                             P(f'<font color="{ANS[a][1].hexval()}"><b>{ANS[a][0]}</b></font>', 'cell')])
        if crow:
            half = (len(crow) + 1) // 2
            left, right = crow[:half], crow[half:] + [['', '']] * (half - len(crow[half:]))
            grid = Table([l + rr for l, rr in zip(left, right)], colWidths=[width * .38, width * .12] * 2)
            grid.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LINEBELOW', (0, 0), (-1, -1), .3, LINE), ('LEFTPADDING', (0, 0), (-1, -1), 3), ('TOPPADDING', (0, 0), (-1, -1), 2), ('BOTTOMPADDING', (0, 0), (-1, -1), 2)]))
            block.append(grid)
        story.append(KeepTogether(block))
        if r.get('remarks'):
            story += [Spacer(1, 3), P('<b>Opmerkingen / Remarks:</b> ' + esc(r['remarks']))]
        story += photos(r.get('photos', []), 40)
        for f in r['findings']:
            tag = ' <font color="#b42318"><b>[Actie / Action' + (f" – {WHO[f['who']][0]}" if f.get('who') else '') + ']</b></font>' if f.get('action') else ''
            story += [Spacer(1, 3), P('<b>Gebrek / Defect:</b> ' + esc(f['text'] or '—') + tag)]
            story += photos(f.get('photos', []), 48)
        story.append(Spacer(1, 8))

    # keys
    k = report.get('keys', {})
    story += heading('Sleutels', 'Keys')
    krows = [[P(esc(f'{KEYS[x][0]} / {KEYS[x][1]}'), 'cell'), P(str(k[x]), 'cell')] for x in KEYS if k.get(x)]
    story.append(table(krows, [width * .78, width * .22], header=False) if krows else P('Geen sleutels geregistreerd. / No keys recorded.', 'small'))
    if k.get('remarks'):
        story.append(P(esc(k['remarks'])))

    # signatures
    sign = report.get('tenant_sign') or {}
    cells = [[P('<b>Namens de verhuurder / For the landlord</b>'), P('<b>Huurder / Tenant</b>')]]
    tenant_cell = []
    if sign.get('image'):
        try:
            raw = base64.b64decode(sign['image'].split(',', 1)[1])
            ir = ImageReader(io.BytesIO(raw))
            iw, ih = ir.getSize()
            sc = min(60 * mm / iw, 22 * mm / ih)
            tenant_cell = [Image(io.BytesIO(raw), width=iw * sc, height=ih * sc), P(esc(sign.get('name')), 'small'), P(_date((sign.get('at') or '')[:10]), 'small')]
        except Exception:
            tenant_cell = [P(esc(sign.get('name')), 'small')]
    elif sign.get('absent'):
        tenant_cell = [P('Niet getekend (huurder niet aanwezig) / Not signed (tenant not present)', 'small')]
    else:
        tenant_cell = [Spacer(1, 22 * mm), P('Naam / Name: ____________________', 'small')]
    landlord_cell = [Spacer(1, 4), P(esc(inspector) if inspector else 'Naam / Name: ____________________', 'body'), P('Opgesteld en ondertekend / Prepared and attested', 'small')]
    cells.append([landlord_cell, tenant_cell])
    st = Table(cells, colWidths=[width / 2, width / 2])
    st.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LEFTPADDING', (0, 0), (-1, -1), 0), ('TOPPADDING', (0, 1), (-1, 1), 6)]))
    story += [Spacer(1, 6)] + [KeepTogether(heading('Ondertekening', 'Signatures') + [st])]
    story += [Spacer(1, 8), P('Dit rapport legt de staat van de woning vast op de datum van inspectie. Foto’s horen bij dit rapport. / '
                              'This report records the condition of the home on the inspection date. The photos are part of this report.', 'small')]

    footer = f"Inspectie {row['id']}  ·  {prop['address']}"[:60]

    def make_canvas(*args, **kwargs):
        c = NumberedCanvas(*args, **kwargs)
        c.footer_text = footer
        c.initials = False
        return c

    doc.build(story, canvasmaker=make_canvas)
    return stream.getvalue()


def _date(v):
    try:
        y, m, d = str(v)[:10].split('-')
        return f'{d}-{m}-{y}'
    except ValueError:
        return str(v or '')
