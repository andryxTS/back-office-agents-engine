import os
import sys
import json
import time
import threading
import urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import requests
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

PORT = 3055
DEFAULT_DOC_ID = os.environ.get('BACKOFFICE_DEFAULT_GDOC_ID', '').strip()
DEFAULT_PRES_ID = os.environ.get('BACKOFFICE_DEFAULT_GPRES_ID', '').strip()
DIR_PATH = os.path.dirname(os.path.abspath(__file__))
if DIR_PATH not in sys.path:
    sys.path.insert(0, DIR_PATH)
try:
    from tools.workspace_paths import resolve_oauth_file as _resolve_oauth_file
    TOKEN_FILE = str(_resolve_oauth_file('token.json', engine_root=DIR_PATH, for_write=True))
except Exception:
    TOKEN_FILE = os.path.join(DIR_PATH, 'token.json')
SCOPES = [
    'https://www.googleapis.com/auth/documents',
    'https://www.googleapis.com/auth/presentations'
]

class DocsServiceState:
    def __init__(self):
        self.session = requests.Session()
        adapter = requests.adapters.HTTPAdapter(pool_connections=10, pool_maxsize=10, max_retries=2)
        self.session.mount("https://", adapter)
        self.creds = None
        self.active_doc_id = DEFAULT_DOC_ID
        self.active_pres_id = DEFAULT_PRES_ID
        self.cached_doc = None
        self.last_cache_time = 0
        self.current_selection = {"text": "", "timestamp": 0, "url": "", "is_focus": False, "doc_title": ""}
        self.selection_history = []
        self.sse_clients = []
        self.sse_lock = threading.Lock()
        self.load_credentials()
        self.warmup()

    def add_sse_client(self, client_wfile):
        with self.sse_lock:
            self.sse_clients.append(client_wfile)

    def remove_sse_client(self, client_wfile):
        with self.sse_lock:
            if client_wfile in self.sse_clients:
                self.sse_clients.remove(client_wfile)

    def broadcast_sse(self, event, data):
        payload = f"event: {event}\ndata: {json.dumps(data)}\n\n".encode('utf-8')
        with self.sse_lock:
            dead = []
            for client in self.sse_clients:
                try:
                    client.write(payload)
                    client.flush()
                except Exception:
                    dead.append(client)
            for d in dead:
                if d in self.sse_clients:
                    self.sse_clients.remove(d)

    def load_credentials(self):
        if os.path.exists(TOKEN_FILE):
            try:
                self.creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
                if self.creds.expired and self.creds.refresh_token:
                    self.creds.refresh(Request())
                    with open(TOKEN_FILE, 'w') as f:
                        f.write(self.creds.to_json())
            except Exception as e:
                print(f"[Sidecar] Attenzione: Impossibile aggiornare token Google Docs ({e}). Modalità bridge eventi attiva.")
                self.creds = None

    def get_token(self):
        if not self.creds or not self.creds.valid:
            self.load_credentials()
        elif self.creds.expired and self.creds.refresh_token:
            try:
                self.creds.refresh(Request())
                with open(TOKEN_FILE, 'w') as f:
                    f.write(self.creds.to_json())
            except Exception as e:
                print(f"[Sidecar] Refresh token fallito: {e}")
        return self.creds.token if self.creds else None

    def warmup(self):
        t0 = time.perf_counter()
        token = self.get_token()
        if not token:
            print("[WARMUP INFO] Token Google Docs non presente o non valido. Il bridge eventi locali è comunque operativo.", flush=True)
            return
        if not self.active_doc_id:
            print("[WARMUP INFO] Nessun documento Google predefinito configurato. Il bridge eventi locali è operativo.", flush=True)
            return
        url = f"https://docs.googleapis.com/v1/documents/{self.active_doc_id}"
        try:
            res = self.session.get(url, headers={"Authorization": f"Bearer {token}"})
            if res.status_code == 200:
                self.cached_doc = res.json()
                self.last_cache_time = time.perf_counter()
                elapsed = (time.perf_counter() - t0) * 1000
                print(f"[WARMUP COMPLETATO] Connessione TCP/TLS calda in {elapsed:.1f}ms! Titolo: {self.cached_doc.get('title')}", flush=True)
        except Exception as e:
            print(f"[WARMUP WARNING]: {e}", flush=True)

    def get_document(self, doc_id=None, force_refresh=True):
        doc_id = doc_id or self.active_doc_id
        token = self.get_token()
        url = f"https://docs.googleapis.com/v1/documents/{doc_id}"
        res = self.session.get(url, headers={"Authorization": f"Bearer {token}"})
        if res.status_code == 200:
            doc = res.json()
            if doc_id == self.active_doc_id:
                self.cached_doc = doc
                self.last_cache_time = time.perf_counter()
            return doc
        return None

    def batch_update(self, requests_list, doc_id=None):
        doc_id = doc_id or self.active_doc_id
        token = self.get_token()
        url = f"https://docs.googleapis.com/v1/documents/{doc_id}:batchUpdate"
        t0 = time.perf_counter()
        res = self.session.post(
            url,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={"requests": requests_list}
        )
        elapsed = (time.perf_counter() - t0) * 1000
        return res.status_code, res.json() if res.content else {}, elapsed

    def get_presentation(self, pres_id=None):
        pres_id = pres_id or self.active_pres_id
        token = self.get_token()
        if not token:
            return None
        url = f"https://slides.googleapis.com/v1/presentations/{pres_id}"
        res = self.session.get(url, headers={"Authorization": f"Bearer {token}"})
        if res.status_code == 200:
            return res.json()
        return None

    def slides_batch_update(self, requests_list, pres_id=None):
        pres_id = pres_id or self.active_pres_id
        token = self.get_token()
        url = f"https://slides.googleapis.com/v1/presentations/{pres_id}:batchUpdate"
        t0 = time.perf_counter()
        res = self.session.post(
            url,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={"requests": requests_list}
        )
        elapsed = (time.perf_counter() - t0) * 1000
        return res.status_code, res.json() if res.content else {}, elapsed

    def delete_first_table(self, doc_id=None):
        t0 = time.perf_counter()
        doc = self.get_document(doc_id=doc_id, force_refresh=True)
        if not doc:
            return False, "Impossibile recuperare il documento", 0
        
        body = doc.get('body', {}).get('content', [])
        table_elem = None
        for el in body:
            if 'table' in el:
                table_elem = el
                break
                
        if not table_elem:
            return False, "Nessuna tabella trovata nel documento", (time.perf_counter() - t0)*1000

        start_idx = table_elem['startIndex']
        end_idx = table_elem['endIndex']
        
        status, data, _ = self.batch_update([{
            "deleteContentRange": {
                "range": {"startIndex": start_idx, "endIndex": end_idx}
            }
        }], doc_id=doc_id)
        
        total_elapsed = (time.perf_counter() - t0) * 1000
        if status == 200:
            return True, f"Tabella [{start_idx} -> {end_idx}] eliminata con successo!", total_elapsed
        return False, f"Errore batchUpdate ({status}): {data}", total_elapsed

state = DocsServiceState()

class SidecarHandler(BaseHTTPRequestHandler):
    def _send_json(self, status, payload):
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode("utf-8"))
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            pass

    def _parse_params(self):
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)
        doc_id = params.get('docId', [None])[0]
        return parsed.path, doc_id, params

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        path, doc_id, params = self._parse_params()
        if path == "/health":
            from tools.workspace_paths import get_user_config_dir as _get_user_cfg_dir, resolve_oauth_file as _res_oauth
            try:
                import email_tool
                email_accounts_exist = bool(email_tool.load_accounts_config())
            except Exception:
                email_accounts_exist = (_get_user_cfg_dir(engine_root=DIR_PATH) / 'email_accounts.json').is_file()
            plugin_token_exists = os.path.exists(os.path.expanduser(r'~\.gemini\antigravity\plugin_data\gcalendar\token.json'))
            local_token_exists = _res_oauth('calendar_token.json', engine_root=DIR_PATH, for_write=False).is_file()
            env_gcli_active = bool(
                (os.environ.get("GCLI_ACCESS_TOKEN") or "").strip()
                or (os.environ.get("GOOGLE_OAUTH_ACCESS_TOKEN") or "").strip()
            )
            calendar_enabled = plugin_token_exists or local_token_exists or env_gcli_active
            self._send_json(200, {
                "status": "ready",
                "active_doc_id": state.active_doc_id,
                "doc_title": state.cached_doc.get("title") if state.cached_doc else None,
                "sse_clients_count": len(state.sse_clients),
                "gmail_enabled": _res_oauth('gmail_token.json', engine_root=DIR_PATH, for_write=False).is_file(),
                "email_enabled": email_accounts_exist,
                "calendar_enabled": calendar_enabled
            })
        elif path == "/email/accounts":
            transport = params.get('transport', [None])[0]
            try:
                import email_tool
                accounts = email_tool.list_accounts(transport_override=transport)
                self._send_json(200, {"accounts": accounts, "count": len(accounts)})
            except Exception as e:
                self._send_json(500, {"error": str(e)})
        elif path == "/email/search":
            account = params.get('account', [None])[0]
            folder = params.get('folder', ['INBOX'])[0]
            query = params.get('q', params.get('query', ['ALL']))[0]
            transport = params.get('transport', [None])[0]
            limit_str = params.get('limit', ['10'])[0]
            try:
                limit = int(limit_str)
            except ValueError:
                limit = 10
            try:
                import email_tool
                if not account:
                    try:
                        account = email_tool.resolve_account_name(None)
                    except ValueError:
                        self._send_json(400, {"error": "Parametro 'account' obbligatorio"})
                        return
                messages = email_tool.search_emails(
                    account_name=account,
                    folder=folder,
                    query=query,
                    limit=limit,
                    transport_mode=transport,
                )
                self._send_json(200, {
                    "account": account,
                    "folder": folder,
                    "query": query,
                    "messages": messages,
                    "count": len(messages)
                })
            except Exception as e:
                import email_tool
                self._send_json(500, {"error": email_tool.format_error(e)})
        elif path.startswith("/email/messages/"):
            subpath = path[len("/email/messages/"):].strip()
            parts = [p for p in subpath.split('/') if p]
            if len(parts) < 2:
                self._send_json(400, {"error": "Percorso non valido: atteso /email/messages/{account}/{id}"})
                return
            account = parts[0]
            msg_id = parts[1]
            folder = params.get('folder', ['INBOX'])[0]
            transport = params.get('transport', [None])[0]
            mark_seen = str(params.get('mark_seen', ['false'])[0]).lower() in ('1', 'true', 'yes')
            try:
                import email_tool
                msg = email_tool.get_email(
                    account_name=account,
                    msg_id=msg_id,
                    folder=folder,
                    mark_seen=mark_seen,
                    transport_mode=transport,
                )
                self._send_json(200, msg)
            except Exception as e:
                import email_tool
                self._send_json(500, {"error": email_tool.format_error(e)})
        elif path == "/gmail/search":
            q = params.get('q', [''])[0]
            limit_str = params.get('limit', ['10'])[0]
            try:
                limit = int(limit_str)
            except ValueError:
                limit = 10
            try:
                import gmail_tool
                messages = gmail_tool.search_messages(query=q, max_results=limit)
                self._send_json(200, {"messages": messages, "count": len(messages)})
            except Exception as e:
                import gmail_tool
                self._send_json(500, {"error": gmail_tool.format_error(e)})
        elif path.startswith("/gmail/messages/"):
            msg_id = path[len("/gmail/messages/"):].strip()
            if not msg_id:
                self._send_json(400, {"error": "Message ID required"})
                return
            try:
                import gmail_tool
                msg = gmail_tool.get_message(msg_id)
                self._send_json(200, msg)
            except Exception as e:
                import gmail_tool
                self._send_json(500, {"error": gmail_tool.format_error(e)})
        elif path == "/calendar/today":
            date_arg = params.get('date', [None])[0]
            try:
                import calendar_tool
                res = calendar_tool.get_today_events(target_date_str=date_arg)
                self._send_json(200, res)
            except Exception as e:
                import calendar_tool
                self._send_json(500, {"error": calendar_tool.format_error(e)})
        elif path == "/calendar/events":
            start_arg = params.get('start', [None])[0]
            end_arg = params.get('end', [None])[0]
            limit_str = params.get('limit', ['50'])[0]
            try:
                limit = int(limit_str)
            except ValueError:
                limit = 50
            try:
                import calendar_tool
                events = calendar_tool.list_events(time_min=start_arg, time_max=end_arg, max_results=limit)
                self._send_json(200, {"events": events, "count": len(events)})
            except Exception as e:
                import calendar_tool
                self._send_json(500, {"error": calendar_tool.format_error(e)})
        elif path == "/calendar/status":
            try:
                import calendar_tool
                creds = calendar_tool.get_calendar_credentials()
                self._send_json(200, {
                    "status": "connected",
                    "valid": creds.valid,
                    "expired": creds.expired,
                    "has_refresh_token": bool(creds.refresh_token)
                })
            except Exception as e:
                self._send_json(200, {
                    "status": "not_connected",
                    "error": str(e)
                })
        elif path == "/doc":
            doc = state.get_document(doc_id=doc_id)
            self._send_json(200, doc if doc else {"error": "fetch failed"})
        elif path == "/slides":
            pres = state.get_presentation(pres_id=doc_id)
            self._send_json(200, pres if pres else {"error": "fetch presentation failed"})
        elif path == "/selection":
            self._send_json(200, {
                "current": state.current_selection,
                "history": state.selection_history[-10:]
            })
        elif path == "/events":
            # Server-Sent Events stream persistente
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()

            state.add_sse_client(self.wfile)
            print(f"[SSE CLIENT CONNESSO] Totale listener: {len(state.sse_clients)}", flush=True)

            try:
                # Invia evento iniziale di benvenuto e stato
                init_msg = {
                    "type": "init",
                    "doc_title": state.cached_doc.get("title") if state.cached_doc else "Google Docs",
                    "current": state.current_selection
                }
                self.wfile.write(f"event: init\ndata: {json.dumps(init_msg)}\n\n".encode('utf-8'))
                self.wfile.flush()

                while True:
                    time.sleep(15)
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
            except Exception:
                pass
            finally:
                state.remove_sse_client(self.wfile)
                print(f"[SSE CLIENT DISCONNESSO] Listener rimanenti: {len(state.sse_clients)}", flush=True)
        else:
            self._send_json(404, {"error": "Not found"})

    def _read_json_body(self, max_bytes=10 * 1024 * 1024):
        raw_len = self.headers.get('content-length', '0')
        try:
            length = int(raw_len)
        except (TypeError, ValueError):
            self._send_json(400, {"error": "Invalid Content-Length header"})
            return None
        if length < 0 or length > max_bytes:
            self._send_json(400, {"error": "Content-Length out of range"})
            return None
        try:
            raw = self.rfile.read(length) if length > 0 else b'{}'
            body = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            self._send_json(400, {"error": "Invalid JSON body"})
            return None
        if not isinstance(body, dict):
            self._send_json(400, {"error": "JSON body must be an object"})
            return None
        return body

    def do_POST(self):
        path, doc_id, params = self._parse_params()
        if path == "/selection":
            body = self._read_json_body()
            if body is None:
                return
            is_focus = bool(body.get("is_focus", False))
            text_val = body.get("text", "")
            doc_title = body.get("doc_title") or (state.cached_doc.get("title") if state.cached_doc else "Google Docs")
            
            item = {
                "text": text_val,
                "doc_title": doc_title,
                "url": body.get("url", ""),
                "timestamp": body.get("timestamp", time.time()),
                "is_focus": is_focus
            }
            state.current_selection = item
            state.selection_history.append(item)
            if len(state.selection_history) > 50:
                state.selection_history.pop(0)

            if is_focus:
                print(f"[FOCUS ESPLICITO UTENTE]: {repr(text_val[:70])}", flush=True)
            else:
                print(f"[SELEZIONE RICEVUTA]: {repr(text_val[:50])}", flush=True)

            # Broadcast SSE istantaneo a tutti i listener (inclusa l'estensione di Antigravity)
            state.broadcast_sse("selection", item)

            self._send_json(200, {"success": True, "text": text_val, "is_focus": is_focus})

        elif path == "/delete-table":
            ok, msg, ms = state.delete_first_table(doc_id=doc_id)
            self._send_json(200 if ok else 400, {
                "success": ok,
                "message": msg,
                "latency_ms": round(ms, 1)
            })
        elif path == "/batch":
            body = self._read_json_body()
            if body is None:
                return
            requests_list = body.get("requests", [])
            status, res, ms = state.batch_update(requests_list, doc_id=doc_id)
            self._send_json(status, {
                "response": res,
                "latency_ms": round(ms, 1)
            })
        elif path == "/slides/batch":
            body = self._read_json_body()
            if body is None:
                return
            requests_list = body.get("requests", [])
            status, res, ms = state.slides_batch_update(requests_list, pres_id=doc_id)
            self._send_json(status, {
                "response": res,
                "latency_ms": round(ms, 1)
            })
        elif path == "/switch-doc":
            if doc_id:
                state.active_doc_id = doc_id
                state.warmup()
                self._send_json(200, {"success": True, "active_doc_id": doc_id, "title": state.cached_doc.get("title") if state.cached_doc else None})
            else:
                self._send_json(400, {"error": "docId required"})
        elif path == "/gmail/drafts":
            body = self._read_json_body()
            if body is None:
                return
            try:
                to_addr = body.get('to')
                subject = body.get('subject', '')
                body_text = body.get('body') or body.get('body_text', '')
                body_html = body.get('html') or body.get('body_html')
                if not to_addr or not body_text:
                    self._send_json(400, {"error": "Campi 'to' e 'body' obbligatori"})
                    return
                import gmail_tool
                draft = gmail_tool.create_draft(to=to_addr, subject=subject, body_text=body_text, body_html=body_html)
                self._send_json(200, draft)
            except Exception as e:
                import gmail_tool
                self._send_json(500, {"error": gmail_tool.format_error(e)})
        elif path == "/gmail/send":
            body = self._read_json_body()
            if body is None:
                return
            try:
                to_addr = body.get('to')
                subject = body.get('subject', '')
                body_text = body.get('body') or body.get('body_text', '')
                body_html = body.get('html') or body.get('body_html')
                if not to_addr or not body_text:
                    self._send_json(400, {"error": "Campi 'to' e 'body' obbligatori"})
                    return
                import gmail_tool
                sent = gmail_tool.send_message(to=to_addr, subject=subject, body_text=body_text, body_html=body_html)
                self._send_json(200, sent)
            except Exception as e:
                import gmail_tool
                self._send_json(500, {"error": gmail_tool.format_error(e)})
        elif path == "/email/drafts":
            body = self._read_json_body()
            if body is None:
                return
            try:
                account = body.get('account')
                to_addr = body.get('to')
                subject = body.get('subject', '')
                body_text = body.get('body') or body.get('body_text', '')
                body_html = body.get('html') or body.get('body_html')
                folder = body.get('folder')
                cc = body.get('cc')
                bcc = body.get('bcc')
                reply_to = body.get('reply_to')
                in_reply_to = body.get('in_reply_to')
                references = body.get('references')
                attachments = body.get('attachments')
                save_eml = body.get('save_eml')
                transport = body.get('transport')

                import email_tool
                if not account:
                    try:
                        account = email_tool.resolve_account_name(None)
                    except ValueError:
                        self._send_json(400, {"error": "Campo 'account' obbligatorio"})
                        return
                if not to_addr or not body_text:
                    self._send_json(400, {"error": "Campi 'to' e 'body' obbligatori"})
                    return

                draft = email_tool.create_draft(
                    account_name=account,
                    to=to_addr,
                    subject=subject,
                    body_text=body_text,
                    body_html=body_html,
                    folder=folder,
                    cc=cc,
                    bcc=bcc,
                    reply_to=reply_to,
                    in_reply_to=in_reply_to,
                    references=references,
                    attachments=attachments,
                    save_eml=save_eml,
                    transport_mode=transport,
                )
                self._send_json(200, draft)
            except Exception as e:
                import email_tool
                self._send_json(500, {"error": email_tool.format_error(e)})
        elif path == "/email/send":
            body = self._read_json_body()
            if body is None:
                return
            try:
                account = body.get('account')
                to_addr = body.get('to')
                subject = body.get('subject', '')
                body_text = body.get('body') or body.get('body_text', '')
                body_html = body.get('html') or body.get('body_html')
                save_to_sent = body.get('save_to_sent', True)
                confirm_send = body.get('confirm_send', False) is True
                cc = body.get('cc')
                bcc = body.get('bcc')
                reply_to = body.get('reply_to')
                in_reply_to = body.get('in_reply_to')
                references = body.get('references')
                attachments = body.get('attachments')
                transport = body.get('transport')

                if not confirm_send:
                    self._send_json(403, {
                        "error": (
                            "INVIO BLOCCATO (Safe Drafts by Default): l'invio reale richiede 'confirm_send': true "
                            "nel payload JSON solo dopo autorizzazione esplicita dell'utente. "
                            "Usa POST /email/drafts per creare una bozza sicura."
                        ),
                        "blocked_by": "safe_drafts_guardrail",
                    })
                    return

                import email_tool
                if not account:
                    try:
                        account = email_tool.resolve_account_name(None)
                    except ValueError:
                        self._send_json(400, {"error": "Campo 'account' obbligatorio"})
                        return
                if not to_addr or not body_text:
                    self._send_json(400, {"error": "Campi 'to' e 'body' obbligatori"})
                    return

                sent = email_tool.send_email(
                    account_name=account,
                    to=to_addr,
                    subject=subject,
                    body_text=body_text,
                    body_html=body_html,
                    save_to_sent=save_to_sent,
                    cc=cc,
                    bcc=bcc,
                    reply_to=reply_to,
                    in_reply_to=in_reply_to,
                    references=references,
                    attachments=attachments,
                    confirm_send=True,
                    transport_mode=transport,
                )
                self._send_json(200, sent)
            except PermissionError as e:
                import email_tool
                self._send_json(403, {"error": email_tool.format_error(e), "blocked_by": "safe_drafts_guardrail"})
            except Exception as e:
                import email_tool
                self._send_json(500, {"error": email_tool.format_error(e)})
        elif path == "/calendar/events":
            body = self._read_json_body()
            if body is None:
                return
            try:
                summary = body.get('summary')
                start_iso = body.get('start')
                end_iso = body.get('end')
                description = body.get('description', '')
                location = body.get('location', '')
                attendees = body.get('attendees', [])

                if not summary or not start_iso or not end_iso:
                    self._send_json(400, {"error": "Campi 'summary', 'start' e 'end' obbligatori"})
                    return

                import calendar_tool
                res = calendar_tool.create_event(
                    summary=summary,
                    start_iso=start_iso,
                    end_iso=end_iso,
                    description=description,
                    location=location,
                    attendees=attendees,
                    send_updates=body.get('send_updates', 'none')
                )
                self._send_json(200, res)
            except Exception as e:
                import calendar_tool
                self._send_json(500, {"error": calendar_tool.format_error(e)})
        elif path == "/calendar/events/update":
            body = self._read_json_body()
            if body is None:
                return
            try:
                event_id = body.get('id') or body.get('event_id')
                if not event_id:
                    self._send_json(400, {"error": "Campo 'id' obbligatorio"})
                    return
                import calendar_tool
                res = calendar_tool.update_event(
                    event_id=event_id,
                    summary=body.get('summary'),
                    start_iso=body.get('start'),
                    end_iso=body.get('end'),
                    description=body.get('description'),
                    location=body.get('location'),
                    send_updates=body.get('send_updates', 'none')
                )
                self._send_json(200, res)
            except ValueError as e:
                self._send_json(400, {"error": str(e)})
            except Exception as e:
                import calendar_tool
                self._send_json(500, {"error": calendar_tool.format_error(e)})
        elif path == "/calendar/events/delete":
            body = self._read_json_body()
            if body is None:
                return
            try:
                event_id = body.get('id') or body.get('event_id')
                if not event_id:
                    self._send_json(400, {"error": "Campo 'id' obbligatorio"})
                    return
                import calendar_tool
                res = calendar_tool.delete_event(event_id, send_updates=body.get('send_updates', 'none'))
                self._send_json(200, res)
            except Exception as e:
                import calendar_tool
                self._send_json(500, {"error": calendar_tool.format_error(e)})
        else:
            self._send_json(404, {"error": "Not found"})

    def log_message(self, format, *args):
        pass

def run():
    server = ThreadingHTTPServer(('127.0.0.1', PORT), SidecarHandler)
    print(f"[DOCS SIDECAR AVVIATO] Ascolto su http://127.0.0.1:{PORT} (Threading & SSE abilitati)...", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    server.server_close()

if __name__ == '__main__':
    run()
