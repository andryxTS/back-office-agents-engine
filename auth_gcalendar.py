"""
Modulo di Autenticazione OAuth 2.0 per Google Calendar API
Supporta autorizzazione offline permanente (refresh token a vita per app In Produzione),
salvataggio preventivo di PKCE code_verifier e auto-refresh delle credenziali.
"""

import os
import sys
import json
import html
import tempfile
import urllib.parse
import http.server
import threading
import time
import webbrowser
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request

SCOPES = [
    'https://www.googleapis.com/auth/calendar',
    'https://www.googleapis.com/auth/calendar.events'
]

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
try:
    from tools.workspace_paths import resolve_oauth_file as _resolve_oauth_file
except Exception:
    _resolve_oauth_file = None


def _oauth_path(filename: str, for_write: bool = False) -> str:
    if _resolve_oauth_file is not None:
        return str(_resolve_oauth_file(filename, engine_root=BASE_DIR, for_write=for_write))
    return os.path.join(BASE_DIR, filename)


TOKEN_FILE = _oauth_path('calendar_token.json', for_write=True)
STATE_FILE = os.path.join(tempfile.gettempdir(), 'backoffice_oauth_state', 'calendar_oauth_state.json')
REDIRECT_URI = 'http://localhost:8085/oauth/callback'
PORT = 8085

def get_client_config():
    """
    Carica la configurazione del client OAuth2 da client_secret.json (fuori Engine o fallback legacy)
    oppure dalle variabili d'ambiente GOOGLE_CLIENT_ID e GOOGLE_CLIENT_SECRET.
    """
    secret_path = _oauth_path('client_secret.json', for_write=False)
    for candidate in (secret_path, os.path.join(BASE_DIR, 'client_secret.json')):
        if candidate and os.path.exists(candidate):
            with open(candidate, 'r', encoding='utf-8') as f:
                return json.load(f)

    client_id = os.environ.get('GOOGLE_CLIENT_ID')
    client_secret = os.environ.get('GOOGLE_CLIENT_SECRET')
    if client_id and client_secret:
        return {
            "web": {
                "client_id": client_id,
                "project_id": os.environ.get('GOOGLE_PROJECT_ID', 'gen-lang-client-0573932198'),
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
                "client_secret": client_secret,
                "redirect_uris": [
                    "https://antigravity.google/oauth-callback",
                    "http://localhost:8085/oauth/callback"
                ]
            }
        }
    expected_path = _oauth_path('client_secret.json', for_write=True)
    raise FileNotFoundError(
        "Configurazione client OAuth non trovata.\n"
        f"Salva il file JSON delle credenziali Google esattamente in: '{expected_path}' "
        "(oppure imposta le variabili d'ambiente GOOGLE_CLIENT_ID e GOOGLE_CLIENT_SECRET)."
    )


# Nota: la configurazione client GCP viene risolta dinamicamente in start_calendar_oauth()
# così eventuali import del modulo senza client_secret.json non sollevano errori.


def get_calendar_credentials_custom():
    """Carica o rinnova il token da calendar_token.json."""
    if not os.path.exists(TOKEN_FILE):
        raise FileNotFoundError(f"File token '{TOKEN_FILE}' non trovato.")

    creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            with open(TOKEN_FILE, 'w', encoding='utf-8') as f:
                f.write(creds.to_json())
        else:
            raise ValueError("Credenziali Calendar non valide o prive di refresh token.")
    return creds


class CalendarOAuthCallbackHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        print(f"[HTTP-CAL] {format % args}", flush=True)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == '/oauth/callback':
            query = urllib.parse.parse_qs(parsed.query)
            code = query.get('code', [None])[0]
            error = query.get('error', [None])[0]

            if code:
                try:
                    self.server.flow.fetch_token(code=code)
                    creds = self.server.flow.credentials

                    with open(TOKEN_FILE, 'w', encoding='utf-8') as f:
                        f.write(creds.to_json())

                    self.send_response(200)
                    self.send_header('Content-Type', 'text/html; charset=utf-8')
                    self.end_headers()

                    html_content = """<!DOCTYPE html>
<html lang="it">
<head>
  <meta charset="utf-8">
  <title>Autenticazione Calendar Completata</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #f0f4f9; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; }
    .card { background: white; padding: 48px; border-radius: 16px; box-shadow: 0 4px 24px rgba(0,0,0,0.08); text-align: center; max-width: 480px; }
    .icon { font-size: 48px; margin-bottom: 16px; }
    h1 { color: #1a73e8; font-size: 24px; margin: 0 0 12px 0; }
    p { color: #444746; font-size: 15px; line-height: 1.5; margin: 0 0 20px 0; }
    .badge { display: inline-block; background: #e8f0fe; color: #1a73e8; font-weight: 600; padding: 6px 14px; border-radius: 20px; font-size: 13px; }
  </style>
</head>
<body>
  <div class="card">
    <div class="icon">📅</div>
    <h1>Autenticazione Google Calendar completata!</h1>
    <p>I permessi per la consultazione e gestione degli eventi del calendario sono stati concessi con successo.</p>
    <span class="badge">Token permanente salvato</span>
    <p style="margin-top: 24px; font-size: 13px; color: #70757a;">Puoi chiudere questa scheda e tornare alla chat con l'Agente.</p>
  </div>
</body>
</html>"""
                    self.wfile.write(html_content.encode('utf-8'))
                    self.wfile.flush()
                    print("TOKEN_SAVED_SUCCESS", flush=True)
                    self.server.auth_success = True

                    def shutdown_server():
                        time.sleep(0.8)
                        try:
                            self.server.shutdown()
                        except Exception:
                            pass
                        time.sleep(1.5)
                        os._exit(0)

                    threading.Thread(target=shutdown_server, daemon=True).start()

                except Exception as e:
                    self.send_response(500)
                    self.send_header('Content-Type', 'text/html; charset=utf-8')
                    self.end_headers()
                    self.wfile.write(f"<h1>Errore scambio token: {html.escape(str(e))}</h1>".encode('utf-8'))
                    print(f"TOKEN_EXCHANGE_ERROR: {e}", flush=True)
            else:
                self.send_response(400)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.end_headers()
                self.wfile.write(f"<h1>Errore OAuth: {html.escape(str(error or 'Nessun codice ricevuto'))}</h1>".encode('utf-8'))
                print(f"AUTH_ERROR: {error}", flush=True)
        else:
            self.send_response(404)
            self.end_headers()


def start_calendar_oauth(timeout_sec: int = 300, print_url_only: bool = False, open_browser: bool = False):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
    client_config = get_client_config()
    flow = Flow.from_client_config(client_config, scopes=SCOPES, redirect_uri=REDIRECT_URI)
    auth_url, state = flow.authorization_url(access_type='offline', prompt='consent')

    state_payload = {
        "state": state,
        "code_verifier": flow.code_verifier,
        "auth_url": auth_url,
        "redirect_uri": REDIRECT_URI,
        "scopes": SCOPES
    }
    with open(STATE_FILE, 'w', encoding='utf-8') as f:
        json.dump(state_payload, f, indent=2)

    print(f"AUTH_URL: {auth_url}", flush=True)
    if print_url_only:
        return

    if open_browser:
        try:
            webbrowser.open(auth_url)
        except Exception as e:
            print(f"OPEN_BROWSER_WARNING: {e}", flush=True)

    server = http.server.HTTPServer(('127.0.0.1', PORT), CalendarOAuthCallbackHandler)
    server.flow = flow
    server.auth_success = False

    def timeout_watcher():
        time.sleep(max(10, int(timeout_sec)))
        if not server.auth_success:
            print("SERVER_TIMEOUT_EXPIRED", flush=True)
            server.shutdown()

    threading.Thread(target=timeout_watcher, daemon=True).start()
    print(f"SERVER_LISTENING on http://127.0.0.1:{PORT}/oauth/callback", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == '__main__':
    argv = sys.argv[1:]
    print_only = '--print-url-only' in argv
    open_br = '--open-browser' in argv
    timeout_val = 300
    if '--timeout' in argv:
        idx = argv.index('--timeout')
        if idx + 1 < len(argv):
            try:
                timeout_val = int(argv[idx + 1])
            except ValueError:
                timeout_val = 300
    start_calendar_oauth(timeout_sec=timeout_val, print_url_only=print_only, open_browser=open_br)
