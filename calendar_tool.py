#!/usr/bin/env python3
"""
calendar_tool.py - Modulo Core & CLI per Google Calendar API (Back-Office Coworking)
Supporta doppio binario di autenticazione permanente:
1. Token ufficiale del plugin gcalendar (%USERPROFILE%\\.gemini\\antigravity\\plugin_data\\gcalendar\\token.json)
2. Token locale custom (calendar_token.json)

Fornisce:
- Lettura appuntamenti di oggi (get_today_events)
- Ricerca eventi per data o intervallo (list_events)
- Creazione, aggiornamento ed eliminazione eventi
- Integrazione nativa in docs_sidecar.py (:3055)
"""

import os
import re
import sys
import json
import datetime
import argparse
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
from tools.workspace_paths import resolve_oauth_file as _resolve_oauth_file

LOCAL_TOKEN_FILE = str(_resolve_oauth_file('calendar_token.json', engine_root=BASE_DIR, for_write=True))
PLUGIN_TOKEN_FILE = os.path.expanduser(r'~\.gemini\antigravity\plugin_data\gcalendar\token.json')

SCOPES = [
    'https://www.googleapis.com/auth/calendar',
    'https://www.googleapis.com/auth/calendar.events'
]


def get_calendar_credentials():
    """
    Risolve e carica le credenziali con refresh automatico.
    Priorità:
    1. Plugin token ufficiale gcalendar (~\\.gemini\\antigravity\\plugin_data\\gcalendar\\token.json)
    2. Token locale calendar_token.json
    3. Fallback bearer da ambiente (GCLI_ACCESS_TOKEN / GOOGLE_OAUTH_ACCESS_TOKEN)
    """
    token_path = None
    is_plugin_format = False

    if os.path.exists(PLUGIN_TOKEN_FILE):
        token_path = PLUGIN_TOKEN_FILE
        is_plugin_format = True
    elif os.path.exists(LOCAL_TOKEN_FILE):
        token_path = LOCAL_TOKEN_FILE
        is_plugin_format = False
    else:
        gcli_bearer = (
            (os.environ.get("GCLI_ACCESS_TOKEN") or "").strip()
            or (os.environ.get("GOOGLE_OAUTH_ACCESS_TOKEN") or "").strip()
        )
        if gcli_bearer:
            return Credentials(gcli_bearer, scopes=SCOPES)
        raise FileNotFoundError(
            f"Nessun file token trovato per Google Calendar.\n"
            f"Verifica '{PLUGIN_TOKEN_FILE}' o '{LOCAL_TOKEN_FILE}'.\n"
            f"Se il plugin Antigravity usa OAuth gestito (GCLI_ACCESS_TOKEN), usa direttamente `gcalendar readonly ...` oppure esegui `gcalendar auth login` / `python auth_gcalendar.py`."
        )

    with open(token_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    if is_plugin_format:
        tok = data.get('token', {})
        access_token = tok.get('access_token')
        refresh_token = tok.get('refresh_token')
        client_id = data.get('client_id')
        client_secret = data.get('client_secret')
        scopes = data.get('scopes', SCOPES)

        creds = Credentials(
            token=access_token,
            refresh_token=refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=client_id,
            client_secret=client_secret,
            scopes=scopes
        )

        if not creds.valid or creds.expired:
            if creds.refresh_token:
                creds.refresh(Request())
                data['token']['access_token'] = creds.token
                if creds.expiry:
                    data['token']['expiry'] = creds.expiry.isoformat()
                with open(token_path, 'w', encoding='utf-8') as fw:
                    json.dump(data, fw, indent=2)
            else:
                raise ValueError("Token gcalendar privo di refresh_token. Riesegui gcalendar auth login.")
    else:
        creds = Credentials.from_authorized_user_file(token_path, SCOPES)
        if not creds.valid or creds.expired:
            if creds.refresh_token:
                creds.refresh(Request())
                with open(token_path, 'w', encoding='utf-8') as fw:
                    fw.write(creds.to_json())
            else:
                raise ValueError("Token locale privo di refresh_token. Riesegui python auth_gcalendar.py.")

    return creds


def get_calendar_service():
    """Costruisce il client di servizio Google Calendar API v3."""
    creds = get_calendar_credentials()
    return build('calendar', 'v3', credentials=creds, cache_discovery=False)


def format_error(e):
    """Formatta gli errori in modo chiaro e leggibile."""
    if isinstance(e, HttpError):
        try:
            err_details = json.loads(e.content.decode('utf-8'))
            msg = err_details.get('error', {}).get('message', str(e))
            code = err_details.get('error', {}).get('code', e.resp.status)
            return f"Errore Google Calendar API [{code}]: {msg}"
        except Exception:
            return f"Errore Google Calendar API: {e}"
    return str(e)


def list_events(calendar_id='primary', time_min=None, time_max=None, max_results=50, single_events=True, order_by='startTime', query=None):
    """
    Recupera una lista di eventi dal calendario specificato (con filtro testuale opzionale `query`).
    """
    service = get_calendar_service()
    kwargs = {
        'calendarId': calendar_id,
        'maxResults': max_results,
        'singleEvents': single_events,
    }
    if time_min:
        kwargs['timeMin'] = time_min
    if time_max:
        kwargs['timeMax'] = time_max
    if query:
        kwargs['q'] = query
    if single_events and order_by:
        kwargs['orderBy'] = order_by

    res = service.events().list(**kwargs).execute()
    items = res.get('items', [])
    events = []
    for item in items:
        start = item.get('start', {})
        end = item.get('end', {})
        events.append({
            'id': item.get('id'),
            'summary': item.get('summary', '(Nessun titolo)'),
            'description': item.get('description', ''),
            'location': item.get('location', ''),
            'start': start.get('dateTime') or start.get('date'),
            'end': end.get('dateTime') or end.get('date'),
            'status': item.get('status'),
            'htmlLink': item.get('htmlLink'),
            'attendees': [att.get('email') for att in item.get('attendees', [])],
            'colorId': str(item.get('colorId') or '').strip(),
            'created': item.get('created') or '',
            'updated': item.get('updated') or '',
            'calendarId': calendar_id,
        })
    return events


def get_today_events(target_date_str=None, calendar_id='primary'):
    """
    Recupera tutti gli eventi per una determinata giornata (default: OGGI).
    target_date_str nel formato 'YYYY-MM-DD' o None per la data corrente.
    """
    if target_date_str:
        target_date = datetime.date.fromisoformat(target_date_str)
    else:
        target_date = datetime.date.today()

    start_dt = datetime.datetime.combine(target_date, datetime.time.min).astimezone()
    end_dt = datetime.datetime.combine(target_date, datetime.time.max).astimezone()

    time_min = start_dt.isoformat()
    time_max = end_dt.isoformat()

    events = list_events(
        calendar_id=calendar_id,
        time_min=time_min,
        time_max=time_max,
        max_results=100,
        single_events=True,
        order_by='startTime'
    )
    return {
        'date': target_date.isoformat(),
        'count': len(events),
        'events': events
    }


def create_event(summary, start_iso, end_iso, description="", location="", attendees=None, calendar_id='primary', send_updates='none'):
    """
    Crea un nuovo evento su Google Calendar.
    start_iso e end_iso devono essere stringhe ISO (es. '2026-11-04T15:00:00+01:00' o '2026-11-04').
    """
    service = get_calendar_service()
    event_body = {
        'summary': summary,
        'description': description,
        'location': location
    }

    if 'T' in start_iso:
        event_body['start'] = {'dateTime': start_iso}
        event_body['end'] = {'dateTime': end_iso}
    else:
        event_body['start'] = {'date': start_iso}
        event_body['end'] = {'date': end_iso}

    if attendees:
        event_body['attendees'] = [{'email': email.strip()} for email in attendees if email.strip()]

    created = service.events().insert(calendarId=calendar_id, sendUpdates=send_updates, body=event_body).execute()
    return {
        'id': created.get('id'),
        'summary': created.get('summary'),
        'start': created.get('start', {}).get('dateTime') or created.get('start', {}).get('date'),
        'end': created.get('end', {}).get('dateTime') or created.get('end', {}).get('date'),
        'htmlLink': created.get('htmlLink')
    }


def update_event(event_id, summary=None, start_iso=None, end_iso=None, description=None, location=None, calendar_id='primary', send_updates='none'):
    """
    Aggiorna/sposta un evento esistente su Google Calendar tramite patch parziale.
    """
    patch_body = {}
    if summary is not None:
        patch_body['summary'] = summary
    if start_iso is not None:
        patch_body['start'] = {'dateTime': start_iso} if 'T' in start_iso else {'date': start_iso}
    if end_iso is not None:
        patch_body['end'] = {'dateTime': end_iso} if 'T' in end_iso else {'date': end_iso}
    if description is not None:
        patch_body['description'] = description
    if location is not None:
        patch_body['location'] = location

    if not patch_body:
        raise ValueError("Specificare almeno un campo da aggiornare (start, end, summary, description, location).")

    service = get_calendar_service()
    updated = service.events().patch(
        calendarId=calendar_id,
        eventId=event_id,
        sendUpdates=send_updates,
        body=patch_body
    ).execute()
    return {
        'id': updated.get('id'),
        'summary': updated.get('summary'),
        'start': updated.get('start', {}).get('dateTime') or updated.get('start', {}).get('date'),
        'end': updated.get('end', {}).get('dateTime') or updated.get('end', {}).get('date'),
        'htmlLink': updated.get('htmlLink'),
        'status': updated.get('status')
    }


def delete_event(event_id, calendar_id='primary', send_updates='none'):
    """Elimina un evento specificato."""
    service = get_calendar_service()
    service.events().delete(calendarId=calendar_id, eventId=event_id, sendUpdates=send_updates).execute()
    return {'id': event_id, 'deleted': True}


def search_events(query, calendar_id='primary', time_min=None, time_max=None, max_results=50, single_events=True, order_by='startTime'):
    """Cerca eventi per parola chiave tramite il parametro nativo `q` di Google Calendar API v3."""
    return list_events(
        calendar_id=calendar_id,
        time_min=time_min,
        time_max=time_max,
        max_results=max_results,
        single_events=single_events,
        order_by=order_by,
        query=query,
    )


SEARCH_COMMAND_ALIASES = frozenset({"find", "query", "cerca", "trova"})


class _CalendarArgumentParser(argparse.ArgumentParser):
    """Parser CLI con suggerimento deterministico su alias di ricerca non standard."""

    def error(self, message):
        self.print_usage(sys.stderr)
        hint = ""
        match = re.search(r"invalid choice:\s*'([^']+)'", message)
        if match and match.group(1).strip().lower() in SEARCH_COMMAND_ALIASES:
            bad_cmd = match.group(1)
            hint = (
                f"\nSuggerimento: il comando '{bad_cmd}' non esiste in calendar_tool.py. "
                "Usa 'search \"<testo>\"' (opzionali --start / --end / --max / --json) per cercare eventi per parola chiave, "
                "oppure 'list' / 'today --date YYYY-MM-DD' per elencarli."
            )
        self.exit(2, f"{self.prog}: error: {message}{hint}\n")


def build_parser():
    """Costruisce e restituisce il parser CLI di calendar_tool.py."""
    parser = _CalendarArgumentParser(description="Calendar Tool - CLI di gestione Google Calendar")
    subparsers = parser.add_subparsers(dest="command", help="Comando da eseguire")

    # Comando 'today'
    p_today = subparsers.add_parser("today", help="Mostra gli eventi programmati per oggi")
    p_today.add_argument("--date", help="Data specifica YYYY-MM-DD (default: oggi)")
    p_today.add_argument("--json", action="store_true", help="Output formattato in JSON")

    # Comando 'list'
    p_list = subparsers.add_parser("list", help="Elenca eventi in un intervallo")
    p_list.add_argument("--start", help="Data/ora minima ISO (es. 2026-11-01T00:00:00Z)")
    p_list.add_argument("--end", help="Data/ora massima ISO (es. 2026-11-30T23:59:59Z)")
    p_list.add_argument("--max", type=int, default=50, help="Numero massimo di eventi (default 50)")
    p_list.add_argument("--query", "-q", help="Filtro testuale libero opzionale")
    p_list.add_argument("--json", action="store_true", help="Output formattato in JSON")

    # Comando 'search'
    p_search = subparsers.add_parser("search", help="Cerca eventi per parola chiave")
    p_search.add_argument("query", nargs="+", help="Parola chiave o frase da cercare")
    p_search.add_argument("--start", help="Data/ora minima ISO (es. 2026-11-01T00:00:00Z)")
    p_search.add_argument("--end", help="Data/ora massima ISO (es. 2026-11-30T23:59:59Z)")
    p_search.add_argument("--max", type=int, default=50, help="Numero massimo di eventi (default 50)")
    p_search.add_argument("--json", action="store_true", help="Output formattato in JSON")

    # Comando 'create'
    p_create = subparsers.add_parser("create", help="Crea un nuovo evento")
    p_create.add_argument("--summary", required=True, help="Titolo dell'evento")
    p_create.add_argument("--start", required=True, help="Inizio ISO (es. 2026-11-04T15:00:00+01:00)")
    p_create.add_argument("--end", required=True, help="Fine ISO (es. 2026-11-04T16:00:00+01:00)")
    p_create.add_argument("--desc", default="", help="Descrizione dell'evento")
    p_create.add_argument("--loc", default="", help="Luogo")
    p_create.add_argument("--attendees", nargs="*", default=[], help="Lista di email partecipanti")
    p_create.add_argument("--send-updates", dest="send_updates", choices=("none", "all", "externalOnly"), default="none", help="Gestione notifiche email partecipanti (default: none)")

    # Comando 'update'
    p_update = subparsers.add_parser("update", help="Aggiorna o sposta un evento esistente")
    p_update.add_argument("event_id", help="ID dell'evento da aggiornare")
    p_update.add_argument("--summary", default=None, help="Nuovo titolo dell'evento")
    p_update.add_argument("--start", default=None, help="Nuovo inizio ISO (es. 2026-11-04T15:00:00+01:00)")
    p_update.add_argument("--end", default=None, help="Nuova fine ISO (es. 2026-11-04T16:00:00+01:00)")
    p_update.add_argument("--desc", default=None, help="Nuova descrizione dell'evento")
    p_update.add_argument("--loc", default=None, help="Nuovo luogo")
    p_update.add_argument("--send-updates", dest="send_updates", choices=("none", "all", "externalOnly"), default="none", help="Gestione notifiche email partecipanti (default: none)")
    p_update.add_argument("--json", action="store_true", help="Output formattato in JSON")

    # Comando 'delete'
    p_del = subparsers.add_parser("delete", help="Elimina un evento per ID")
    p_del.add_argument("event_id", help="ID dell'evento da eliminare")
    p_del.add_argument("--send-updates", dest="send_updates", choices=("none", "all", "externalOnly"), default="none", help="Gestione notifiche email partecipanti (default: none)")

    # Comando 'status'
    subparsers.add_parser("status", help="Verifica lo stato del token Google Calendar")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.command or args.command == "status":
        try:
            creds = get_calendar_credentials()
            print("STATUS: Connessione Google Calendar attiva!")
            print(f"Token valido: {creds.valid}, Scaduto: {creds.expired}")
            print(f"Refresh token presente: {bool(creds.refresh_token)}")
        except Exception as e:
            print(f"STATUS ERRORE: {format_error(e)}")
            sys.exit(1)
        return

    try:
        if args.command == "today":
            data = get_today_events(target_date_str=args.date)
            if args.json:
                print(json.dumps(data, indent=2, ensure_ascii=False))
            else:
                print(f"\n📅 Eventi per {data['date']} (Totale: {data['count']}):")
                print("="*60)
                if not data['events']:
                    print("  Nessun evento o appuntamento programmato per questa giornata.")
                for ev in data['events']:
                    print(f"• [{ev['start']} - {ev['end']}] {ev['summary']}")
                    if ev['location']:
                        print(f"  📍 Luogo: {ev['location']}")
                    if ev['description']:
                        print(f"  📝 Note: {ev['description']}")
                    print(f"  🔗 Link: {ev['htmlLink']}")
                print("="*60 + "\n")

        elif args.command == "list":
            events = list_events(time_min=args.start, time_max=args.end, max_results=args.max, query=args.query)
            if args.json:
                print(json.dumps(events, indent=2, ensure_ascii=False))
            else:
                print(f"\n📅 Eventi trovati (Totale: {len(events)}):")
                print("="*60)
                for ev in events:
                    print(f"• [{ev['start']}] {ev['summary']} (ID: {ev['id']})")
                print("="*60 + "\n")

        elif args.command == "search":
            query_text = " ".join(args.query).strip()
            events = search_events(query=query_text, time_min=args.start, time_max=args.end, max_results=args.max)
            if args.json:
                print(json.dumps(events, indent=2, ensure_ascii=False))
            else:
                print(f"\n🔍 Risultati ricerca '{query_text}' (Totale: {len(events)}):")
                print("="*60)
                if not events:
                    print("  Nessun evento trovato per questa ricerca.")
                for ev in events:
                    print(f"• [{ev['start']}] {ev['summary']} (ID: {ev['id']})")
                print("="*60 + "\n")

        elif args.command == "create":
            res = create_event(
                summary=args.summary,
                start_iso=args.start,
                end_iso=args.end,
                description=args.desc,
                location=args.loc,
                attendees=args.attendees,
                send_updates=args.send_updates
            )
            print(f"✅ Evento creato con successo! ID: {res['id']}")
            print(f"🔗 Link: {res['htmlLink']}")

        elif args.command == "update":
            res = update_event(
                event_id=args.event_id,
                summary=args.summary,
                start_iso=args.start,
                end_iso=args.end,
                description=args.desc,
                location=args.loc,
                send_updates=args.send_updates
            )
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                print(f"✅ Evento aggiornato con successo! ID: {res['id']}")
                print(f"📅 {res['summary']} [{res['start']} - {res['end']}]")
                print(f"🔗 Link: {res['htmlLink']}")

        elif args.command == "delete":
            res = delete_event(args.event_id, send_updates=args.send_updates)
            print(f"🗑️ Evento eliminato con successo: {res['id']}")

    except Exception as e:
        print(f"ERRORE: {format_error(e)}", file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
