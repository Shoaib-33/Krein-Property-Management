"""Who is responsible, the tenant or the landlord? The AI reads the rental contract (boss, 22 and 23-12-2026).

POST /api/contracts/{id}/responsibility {question, lang}: for staff only (the boss: the answer goes "to us", never straight
to the tenant). The contract PDF of that tenancy goes to the AI service together with the question (the boss agreed, as with
the mailbox). Many contracts are scans, so the PDF itself is sent (Gemini reads the pages), not extracted text.

When the contract says nothing about it, the AI answers from the general rules: the tenant-duties summary of the repair
knowledge base (app/knowledge/tenant_repairs.md, section 14: article 7:206/7:217 BW, Besluit kleine herstellingen, the
Huurcommissie) plus the sections that match the question. General conditions (for example ROZ) or house rules can be added
later as extra text for every contract (GENERAL_CONDITIONS below; the boss checks with Ralph).

The answer: who (tenant, landlord, shared or unclear), a short explanation, the basis (contract or general rules), and for the
contract the article and a short quote, so staff can check it in the PDF. It is a suggestion to check, not a ruling.

Sent: the question (contact details and account numbers masked), the contract PDF and the general rules. Not sent: names
from Krein's own records, rents, payments. Each question is written to the audit log; the daily AI limit applies."""
import base64
import json
import logging
import os
import re
import urllib.error
import urllib.request

from fastapi import APIRouter, Depends, HTTPException

from .db import audit, connect, transaction
from .security import authorize, current_user, record

log = logging.getLogger(__name__)
router = APIRouter()
ROLES = ('property', 'manager', 'landlord')   # and admin
MODEL = 'google/gemini-3.8-flash'   # reads scanned PDFs; KREIN_CONTRACT_AI_MODEL (Cloud Run) overrides it
MAX_PDF = 15 * 1024 * 1024
WHO = ('tenant', 'landlord', 'vve', 'insurer', 'shared', 'unclear')
GENERAL_CONDITIONS = ''   # general conditions or house rules for every contract, once the boss sends them

PROMPT = """You help the staff of a Dutch property manager decide who must fix and pay for something in a rented home: the
tenant or the landlord. Answer in {lang}. The staff check your answer before they tell the tenant.

How to decide:
0. If the staff recorded who is responsible for this home (RECORDED FOR THIS HOME below), that comes from the deed of
   division, VvE rules, an insurance policy or the contract: use it, and name it.
1. Then look in the attached rental contract (and its general conditions if they are in the PDF). If an article covers it,
   that decides, within the law: a contract can give the landlord more tasks, but cannot give the tenant more than the law.
2. If the contract says nothing about it, or there is no contract, use the GENERAL RULES below (Dutch law, the Besluit kleine
   herstellingen and the Huurcommissie), and say that the contract does not cover it.
3. Damage caused by the tenant, their visitors or pets is the tenant's cost, also when the repair itself is a landlord job.
4. If you cannot tell (for example the cause is unknown), say "unclear" and what the staff should find out.

Reply with ONLY a JSON object:
{{"who": "tenant" | "landlord" | "vve" | "insurer" | "shared" | "unclear",
  "answer": "two to four short sentences: who, why, and what to check",
  "basis": "contract" | "recorded" | "general_rules",
  "article": "the article number or heading in the contract, or empty",
  "quote": "the exact words from the contract, at most 40 words, or empty",
  "page": the page number of the quote in the PDF, or null}}
Never invent an article or a quote: copy them from the contract, or leave them empty.
{contract_note}
RECORDED FOR THIS HOME:
{recorded}

GENERAL RULES:
{rules}
{general}"""


def _documents(conn, contract):
    """The contract PDFs of this tenancy, newest first: the signed agreement, linked to the contract or shared with it."""
    return [dict(r) for r in conn.execute(
        """SELECT d.* FROM documents d WHERE d.company_id=? AND lower(d.kind)='contract' AND d.mime='application/pdf' AND d.file_key IS NOT NULL
           AND (d.contract_id=? OR d.id IN (SELECT document_id FROM shared_documents WHERE contract_id=? AND revoked=0)) ORDER BY d.id DESC""",
        (contract['company_id'], contract['id'], contract['id'])).fetchall()]


def _rules(question):
    from .repair_help import _load, excerpts
    kb = _load()
    duties = next((c['text'] for c in kb['chunks'] if 'rights and duties' in c['head']), '')
    found = [c['text'] for c in excerpts(question, limit=2) if c['text'] != duties]
    return '\n\n'.join([duties] + found) or '(no general rules found)'


def _ask(system, question, pdf=None, name='contract.pdf'):
    """The AI's raw answer: OpenRouter first (the PDF as a file part), then Gemini (the PDF inline). None when neither answered."""
    from .assistant import API, DEFAULT_MODEL, OPENROUTER_API
    b64 = base64.b64encode(pdf).decode() if pdf else ''
    key = os.environ.get('OPENROUTER_API_KEY', '').strip()
    if key:
        content = [{'type': 'text', 'text': question}]
        if pdf:
            content.append({'type': 'file', 'file': {'filename': name, 'file_data': 'data:application/pdf;base64,' + b64}})
        model = os.environ.get('KREIN_CONTRACT_AI_MODEL', MODEL).strip() or MODEL
        body = json.dumps({'model': model, 'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': content}],
                           'temperature': 0.1, 'max_tokens': 900, 'reasoning': {'effort': 'low', 'exclude': True},
                           'provider': {'data_collection': 'deny'}}).encode()
        req = urllib.request.Request(OPENROUTER_API, data=body, method='POST', headers={
            'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key, 'User-Agent': 'krein-contract/1.0', 'X-Title': 'Krein Contract AI'})
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                text = (json.load(resp)['choices'][0]['message']['content'] or '').strip()
            if text:
                return text
        except urllib.error.HTTPError as err:
            log.warning('Contract AI (OpenRouter) failed: HTTP %s %s', err.code, err.read(200).decode('utf-8', 'replace').replace(key, '<key>'))
        except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError) as err:
            log.warning('Contract AI (OpenRouter) failed: %s', type(err).__name__)
    key = os.environ.get('GEMINI_API_KEY', '').strip()
    if key:
        parts = [{'text': question}] + ([{'inline_data': {'mime_type': 'application/pdf', 'data': b64}}] if pdf else [])
        model = os.environ.get('KREIN_GEMINI_MODEL', DEFAULT_MODEL).strip() or DEFAULT_MODEL
        body = json.dumps({'systemInstruction': {'parts': [{'text': system}]}, 'contents': [{'role': 'user', 'parts': parts}],
                           'generationConfig': {'temperature': 0.1, 'maxOutputTokens': 900, 'responseMimeType': 'application/json'}}).encode()
        req = urllib.request.Request(API.format(model=model), data=body, method='POST', headers={'Content-Type': 'application/json', 'x-goog-api-key': key})
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                got = json.load(resp)['candidates'][0]['content']['parts']
            return ''.join(p.get('text', '') for p in got).strip() or None
        except urllib.error.HTTPError as err:
            log.warning('Contract AI (Gemini) failed: HTTP %s', err.code)
        except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError) as err:
            log.warning('Contract AI (Gemini) failed: %s', type(err).__name__)
    return None


def _clean(text, n):
    return ' '.join(str(text or '').split())[:n]


@router.post('/api/contracts/{contract_id}/responsibility')
def responsibility(contract_id: int, data: dict, user=Depends(current_user)):
    from . import db
    from .assistant import within_daily_limit
    from .calendar_ai import _mask, configured
    question = _clean((data or {}).get('question'), 800)
    if len(question) < 3:
        raise HTTPException(422, 'Describe what needs fixing or paying, for example: "the boiler is broken" or "a blocked drain".')
    lang = 'Dutch' if (data or {}).get('lang') == 'nl' else 'English'
    with connect() as conn:
        contract = dict(record(conn, 'contracts', contract_id, user, ROLES))
        authorize(conn, user, contract['company_id'], ROLES)
        docs = _documents(conn, contract)
        from .responsibilities import lines
        home = conn.execute('SELECT * FROM properties WHERE id=?', (contract['property_id'],)).fetchone()
        recorded = lines(conn, dict(home)) if home else []
    if not configured():
        raise HTTPException(503, 'The AI is not set up for this workspace.')
    doc, pdf = None, None
    for d in docs:   # the newest contract PDF that is still on disk and not too large
        path = db.DATA_DIR / 'uploads' / d['file_key']
        try:
            if path.stat().st_size <= MAX_PDF:
                doc, pdf = d, path.read_bytes()
                break
        except OSError:
            continue
    if not within_daily_limit():
        raise HTTPException(429, 'The AI has reached its limit for today. Try again tomorrow.')
    from .assistant import redact
    asked = redact(_mask(question))   # e-mail addresses, phone and account numbers
    system = PROMPT.format(lang=lang, rules=_rules(question),
                           contract_note='The rental contract is attached as a PDF.' if pdf else 'There is NO contract PDF for this tenancy: answer from the general rules only, with basis "general_rules", and say that no contract was found.',
                           recorded='\n'.join(f"- {r['subject']} ({r['scope']}): {r['party']}" + (f", {r['document_name'] or r['document_kind'] or 'document'} {r['clause']}".rstrip() if r['document_id'] or r['clause'] else '')
                                                + (f". {r['note']}" if r['note'] else '') for r in recorded) or '(nothing recorded)',
                           general=('GENERAL CONDITIONS FOR EVERY CONTRACT:\n' + GENERAL_CONDITIONS) if GENERAL_CONDITIONS else '')
    reply = _ask(system, asked, pdf, (doc or {}).get('name') or 'contract.pdf')
    with transaction() as conn:
        audit(conn, user['id'], contract['company_id'], 'contract_ai_asked', 'contract', contract_id,
              {'document_id': doc['id'] if doc else None, 'answered': bool(reply)})
    if not reply:
        raise HTTPException(502, 'The AI did not answer. Try again in a moment.')
    found = re.search(r'\{.*\}', reply, re.S)
    try:
        parsed = json.loads(found.group(0)) if found else {}
    except ValueError:
        parsed = {}
    if not isinstance(parsed, dict):
        parsed = {}
    who = parsed.get('who') if parsed.get('who') in WHO else 'unclear'
    basis = 'contract' if parsed.get('basis') == 'contract' and pdf else 'recorded' if parsed.get('basis') == 'recorded' and recorded else 'general_rules'
    page = parsed.get('page') if isinstance(parsed.get('page'), int) and parsed.get('page') > 0 else None
    return {
        'who': who, 'answer': _clean(parsed.get('answer'), 900) or _clean(reply, 600), 'basis': basis,
        'article': _clean(parsed.get('article'), 120) if basis == 'contract' else '',
        'quote': _clean(parsed.get('quote'), 400) if basis == 'contract' else '',
        'page': page if basis == 'contract' else None,
        'document': {'id': doc['id'], 'name': doc['name']} if doc else None,
        'contract_found': bool(pdf), 'recorded': len(recorded),
    }
