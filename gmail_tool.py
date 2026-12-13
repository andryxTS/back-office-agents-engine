#!/usr/bin/env python3
"""
gmail_tool.py - Modulo Core & CLI per Gmail API (Workspace Coworking)
Fornisce ricerca email, lettura dettagliata (con decodifica MIME e allegati),
download allegati e creazione bozze.
"""

import os
import sys
import json
import base64
import argparse
import html
from html.parser import HTMLParser
import re
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# Import credenziali con auto-refresh
try:
    from auth_gmail import get_gmail_credentials
except ImportError:
    # Se eseguito da altra directory
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
    from auth_gmail import get_gmail_credentials

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')


class HTMLTextExtractor(HTMLParser):
    """Estrae testo leggibile / markdown-like da HTML usando standard library."""
    def __init__(self):
        super().__init__()
        self.result = []
        self.ignore = False
        self.current_link = None

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in ('script', 'style', 'head', 'title', 'meta'):
            self.ignore = True
        elif t in ('p', 'div', 'tr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
            self.result.append('\n')
        elif t == 'br':
            self.result.append('\n')
        elif t == 'li':
            self.result.append('\n• ')
        elif t == 'a':
            attrs_dict = dict(attrs)
            self.current_link = attrs_dict.get('href')

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in ('script', 'style', 'head', 'title', 'meta'):
            self.ignore = False
        elif t in ('p', 'div', 'tr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
            self.result.append('\n')
        elif t == 'a':
            if self.current_link:
                # Se il testo conteneva già il link o vuoto
                self.current_link = None

    def handle_data(self, data):
        if not self.ignore:
            text = data
            if text:
                self.result.append(text)

    def get_text(self):
        raw = "".join(self.result)
        # Normalizza righe vuote multiple
        lines = [line.strip() for line in raw.split('\n')]
        cleaned = []
        last_empty = False
        for l in lines:
            if not l:
                if not last_empty:
                    cleaned.append("")
                    last_empty = True
            else:
                cleaned.append(l)
                last_empty = False
        return "\n".join(cleaned).strip()


def html_to_plain_text(html_content: str) -> str:
    """Converte frammenti o pagine HTML in testo leggibile pulito."""
    if not html_content:
        return ""
    try:
        parser = HTMLTextExtractor()
        parser.feed(html_content)
        parsed = parser.get_text()
        return html.unescape(parsed)
    except Exception:
        # Fallback basato su regex semplice
        no_tags = re.sub(r'<[^>]+>', ' ', html_content)
        return html.unescape(re.sub(r'\s+', ' ', no_tags)).strip()


def get_service():
    """Costruisce e restituisce il servizio client Gmail v1."""
    creds = get_gmail_credentials()
    return build('gmail', 'v1', credentials=creds, cache_discovery=False)


def search_messages(query: str, max_results: int = 10) -> list:
    """
    Cerca messaggi in Gmail in base alla query specificata.
    Restituisce una lista di dict strutturati con:
    id, threadId, from, to, date, subject, snippet.
    """
    service = get_service()
    res = service.users().messages().list(
        userId='me',
        q=query,
        maxResults=max_results
    ).execute()

    raw_list = res.get('messages', [])
    if not raw_list:
        return []

    results = []
    for item in raw_list:
        msg_id = item['id']
        try:
            # Recupera solo i metadata per massima efficienza e velocità
            detail = service.users().messages().get(
                userId='me',
                id=msg_id,
                format='metadata',
                metadataHeaders=['From', 'To', 'Date', 'Subject']
            ).execute()

            headers_list = detail.get('payload', {}).get('headers', [])
            headers = {h['name'].lower(): h['value'] for h in headers_list}

            results.append({
                'id': msg_id,
                'threadId': detail.get('threadId'),
                'from': headers.get('from', ''),
                'to': headers.get('to', ''),
                'date': headers.get('date', ''),
                'subject': headers.get('subject', '(Nessun oggetto)'),
                'snippet': html.unescape(detail.get('snippet', ''))
            })
        except Exception as e:
            # Fallback parziale
            results.append({
                'id': msg_id,
                'threadId': item.get('threadId'),
                'from': '',
                'to': '',
                'date': '',
                'subject': f"(Errore recupero metadati: {e})",
                'snippet': ''
            })

    return results


def _extract_body_and_attachments(part, body_plain_list, body_html_list, attachments_list):
    """Visita ricorsivamente le parti MIME del messaggio."""
    mime_type = part.get('mimeType', '')
    filename = part.get('filename', '')
    body = part.get('body', {})
    data = body.get('data')
    attachment_id = body.get('attachmentId')
    size = body.get('size', 0)

    # Verifica se è un allegato esplicito
    if (filename and len(filename.strip()) > 0) or attachment_id:
        attachments_list.append({
            'filename': filename if filename else f"attachment_{len(attachments_list)+1}",
            'mimeType': mime_type,
            'size': size,
            'attachmentId': attachment_id
        })
        # Se è un allegato, non considerarlo testo del messaggio principale
        return

    # Se non è un allegato ed ha dati
    if data:
        try:
            decoded_bytes = base64.urlsafe_b64decode(data.encode('utf-8'))
            decoded_text = decoded_bytes.decode('utf-8', errors='replace')
            if mime_type == 'text/plain':
                body_plain_list.append(decoded_text)
            elif mime_type == 'text/html':
                body_html_list.append(decoded_text)
        except Exception:
            pass

    # Ricorsione su eventuali sub-parti
    for subpart in part.get('parts', []):
        _extract_body_and_attachments(subpart, body_plain_list, body_html_list, attachments_list)


def get_message(msg_id: str) -> dict:
    """
    Estrae i dettagli completi di un messaggio:
    - Headers (From, To, Cc, Bcc, Date, Subject, Reply-To)
    - Body decodificato (plain text ed eventuale HTML convertito)
    - Allegati con ID e dimensioni
    """
    service = get_service()
    detail = service.users().messages().get(
        userId='me',
        id=msg_id,
        format='full'
    ).execute()

    payload = detail.get('payload', {})
    raw_headers = payload.get('headers', [])
    headers = {}
    for h in raw_headers:
        name = h.get('name', '')
        # Normalizziamo chiavi di interesse
        headers[name] = h.get('value', '')

    body_plain_parts = []
    body_html_parts = []
    attachments = []

    _extract_body_and_attachments(payload, body_plain_parts, body_html_parts, attachments)

    body_plain = "\n\n".join(body_plain_parts).strip()
    body_html = "\n\n".join(body_html_parts).strip()

    if body_plain:
        body_text = body_plain
    elif body_html:
        body_text = html_to_plain_text(body_html)
    else:
        body_text = html.unescape(detail.get('snippet', ''))

    return {
        'id': msg_id,
        'threadId': detail.get('threadId'),
        'labelIds': detail.get('labelIds', []),
        'snippet': html.unescape(detail.get('snippet', '')),
        'headers': {
            'from': headers.get('From', ''),
            'to': headers.get('To', ''),
            'cc': headers.get('Cc', ''),
            'bcc': headers.get('Bcc', ''),
            'date': headers.get('Date', ''),
            'subject': headers.get('Subject', '(Nessun oggetto)'),
            'reply_to': headers.get('Reply-To', '')
        },
        'body_text': body_text,
        'body_plain': body_plain,
        'body_html': body_html,
        'attachments': attachments
    }


def get_attachment(msg_id: str, attachment_id: str, save_path: str) -> dict:
    """
    Scarica l'allegato specificato e lo salva su file system.
    """
    service = get_service()
    res = service.users().messages().attachments().get(
        userId='me',
        messageId=msg_id,
        id=attachment_id
    ).execute()

    data_b64 = res.get('data')
    if not data_b64:
        raise ValueError(f"Dati allegato vuoti per attachmentId '{attachment_id}'")

    file_data = base64.urlsafe_b64decode(data_b64.encode('utf-8'))

    # Crea eventuale directory di destinazione
    out_dir = os.path.dirname(os.path.abspath(save_path))
    if out_dir and not os.path.exists(out_dir):
        os.makedirs(out_dir, exist_ok=True)

    with open(save_path, 'wb') as f:
        f.write(file_data)

    return {
        'success': True,
        'save_path': os.path.abspath(save_path),
        'size_bytes': len(file_data)
    }


def create_draft(to: str, subject: str, body_text: str, body_html: str = None) -> dict:
    """
    Crea una bozza in Gmail con i destinatari, l'oggetto e il testo indicati.
    """
    service = get_service()

    if body_html:
        msg = MIMEMultipart('alternative')
        msg['To'] = to
        msg['Subject'] = subject
        part1 = MIMEText(body_text, 'plain', 'utf-8')
        part2 = MIMEText(body_html, 'html', 'utf-8')
        msg.attach(part1)
        msg.attach(part2)
    else:
        msg = MIMEText(body_text, 'plain', 'utf-8')
        msg['To'] = to
        msg['Subject'] = subject

    raw_bytes = base64.urlsafe_b64encode(msg.as_bytes()).decode('utf-8')
    draft_body = {
        'message': {
            'raw': raw_bytes
        }
    }

    draft = service.users().drafts().create(userId='me', body=draft_body).execute()
    return {
        'success': True,
        'draft_id': draft.get('id'),
        'message_id': draft.get('message', {}).get('id'),
        'to': to,
        'subject': subject
    }


def send_message(to: str, subject: str, body_text: str, body_html: str = None) -> dict:
    """
    Invia un'email reale tramite Gmail API v1 (users.messages.send).
    """
    service = get_service()

    if body_html:
        msg = MIMEMultipart('alternative')
        msg['To'] = to
        msg['Subject'] = subject
        part1 = MIMEText(body_text, 'plain', 'utf-8')
        part2 = MIMEText(body_html, 'html', 'utf-8')
        msg.attach(part1)
        msg.attach(part2)
    else:
        msg = MIMEText(body_text, 'plain', 'utf-8')
        msg['To'] = to
        msg['Subject'] = subject

    raw_bytes = base64.urlsafe_b64encode(msg.as_bytes()).decode('utf-8')
    send_body = {
        'raw': raw_bytes
    }

    sent = service.users().messages().send(userId='me', body=send_body).execute()
    return {
        'success': True,
        'message_id': sent.get('id'),
        'thread_id': sent.get('threadId'),
        'label_ids': sent.get('labelIds', []),
        'to': to,
        'subject': subject
    }


def format_error(e: Exception) -> str:
    """Formatta in modo leggibile ed esplicito gli errori tipici delle API Google."""
    if isinstance(e, HttpError):
        details = str(e)
        if "accessNotConfigured" in details or "has not been used in project" in details:
            return (
                "⚠️ La Gmail API non è ancora abilitata per questo progetto Google Cloud (593367937386).\n"
                "👉 Abilitala con un click a questo link:\n"
                "https://console.developers.google.com/apis/api/gmail.googleapis.com/overview?project=593367937386\n"
                "Dopo aver cliccato 'Abilita', attendi qualche secondo e riesegui il comando."
            )
        try:
            return f"Errore Google API ({e.resp.status}): {e.reason}"
        except Exception:
            return str(e)
    return str(e)


# ==============================================================================
# CLI COMMANDS
# ==============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="CLI di Gestione & Automazione Gmail per Antigravity"
    )
    subparsers = parser.add_subparsers(dest="command", help="Comando da eseguire")

    # Command: search
    search_p = subparsers.add_parser("search", help="Cerca messaggi in Gmail")
    search_p.add_argument("query", help="Query di ricerca (es. 'newer_than:7d', 'from:google')")
    search_p.add_argument("--limit", "-n", type=int, default=10, help="Numero massimo di risultati (default: 10)")
    search_p.add_argument("--json", action="store_true", help="Formatta l'output come JSON puro")

    # Command: read
    read_p = subparsers.add_parser("read", help="Legge i dettagli di un messaggio per ID")
    read_p.add_argument("msg_id", help="ID del messaggio Gmail")
    read_p.add_argument("--json", action="store_true", help="Formatta l'output come JSON puro")

    # Command: draft
    draft_p = subparsers.add_parser("draft", help="Crea una nuova bozza in Gmail")
    draft_p.add_argument("--to", required=True, help="Indirizzo email del destinatario")
    draft_p.add_argument("--subject", required=True, help="Oggetto dell'email")
    draft_p.add_argument("--body", required=True, help="Testo dell'email")
    draft_p.add_argument("--html", default=None, help="Testo HTML opzionale")

    # Command: attachment
    att_p = subparsers.add_parser("attachment", help="Scarica un allegato")
    att_p.add_argument("msg_id", help="ID del messaggio Gmail")
    att_p.add_argument("attachment_id", help="ID dell'allegato")
    att_p.add_argument("--out", required=True, help="Percorso locale del file di salvataggio")

    # Command: send
    send_p = subparsers.add_parser("send", help="Invia un'email reale tramite Gmail API")
    send_p.add_argument("--to", required=True, help="Indirizzo email del destinatario")
    send_p.add_argument("--subject", required=True, help="Oggetto dell'email")
    send_p.add_argument("--body", required=True, help="Testo dell'email")
    send_p.add_argument("--html", default=None, help="Testo HTML opzionale")
    send_p.add_argument("--json", action="store_true", help="Formatta l'output come JSON puro")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    try:
        if args.command == "search":
            results = search_messages(args.query, max_results=args.limit)
            if args.json:
                print(json.dumps(results, indent=2, ensure_ascii=False))
            else:
                print(f"📧 Ricerca Gmail: \"{args.query}\" (Trovati: {len(results)})\n" + "=" * 70)
                for i, r in enumerate(results, 1):
                    print(f"[{i}] ID: {r['id']}")
                    print(f"    Data:    {r['date']}")
                    print(f"    Da:      {r['from']}")
                    print(f"    A:       {r['to']}")
                    print(f"    Oggetto: {r['subject']}")
                    print(f"    Snippet: {r['snippet'][:100]}...")
                    print("-" * 70)

        elif args.command == "read":
            msg = get_message(args.msg_id)
            if args.json:
                print(json.dumps(msg, indent=2, ensure_ascii=False))
            else:
                h = msg['headers']
                print("=" * 70)
                print(f"📧 DETTAGLI MESSAGGIO ID: {msg['id']}")
                print("=" * 70)
                print(f"Da:      {h['from']}")
                print(f"A:       {h['to']}")
                if h['cc']:
                    print(f"Cc:      {h['cc']}")
                print(f"Data:    {h['date']}")
                print(f"Oggetto: {h['subject']}")
                print(f"Etichette: {', '.join(msg['labelIds'])}")
                print("-" * 70)
                if msg['attachments']:
                    print("📎 ALLEGATI:")
                    for a in msg['attachments']:
                        print(f"   - {a['filename']} ({a['mimeType']}, {a['size']} bytes) [ID: {a['attachmentId']}]")
                    print("-" * 70)
                print("📝 CORPO DEL MESSAGGIO:")
                print(msg['body_text'])
                print("=" * 70)

        elif args.command == "draft":
            res = create_draft(args.to, args.subject, args.body, args.html)
            print(f"✅ Bozza creata con successo! ID Bozza: {res['draft_id']} (Message ID: {res['message_id']})")
            print(f"   Destinatario: {res['to']}")
            print(f"   Oggetto:      {res['subject']}")

        elif args.command == "attachment":
            res = get_attachment(args.msg_id, args.attachment_id, args.out)
            print(f"✅ Allegato scaricato con successo!")
            print(f"   Percorso: {res['save_path']}")
            print(f"   Dimensione: {res['size_bytes']} bytes")

        elif args.command == "send":
            res = send_message(args.to, args.subject, args.body, args.html)
            if getattr(args, 'json', False):
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                print(f"✅ Email inviata con successo via Gmail API! ID Messaggio: {res['message_id']}")
                print(f"   Destinatario: {res['to']}")
                print(f"   Oggetto:      {res['subject']}")
                print(f"   Thread ID:    {res['thread_id']}")

    except Exception as e:
        print(f"\n{format_error(e)}\n", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
