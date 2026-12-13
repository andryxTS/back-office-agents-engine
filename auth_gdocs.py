import os
import sys
import json
import http.server
import urllib.parse
from google_auth_oauthlib.flow import Flow

SCOPES = [
    'https://www.googleapis.com/auth/documents',
    'https://www.googleapis.com/auth/presentations'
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


TOKEN_FILE = _oauth_path('token.json', for_write=True)
REDIRECT_URI = 'http://localhost:8085/oauth/callback'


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


CLIENT_CONFIG = get_client_config()

flow = Flow.from_client_config(
    CLIENT_CONFIG,
    scopes=SCOPES,
    redirect_uri=REDIRECT_URI
)

auth_url, state = flow.authorization_url(
    access_type='offline',
    prompt='consent'
)

print(f"AUTH_URL:{auth_url}", flush=True)

class CallbackHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == '/oauth/callback':
            query = urllib.parse.parse_qs(parsed.query)
            code = query.get('code', [None])[0]
            if code:
                flow.fetch_token(code=code)
                creds = flow.credentials
                with open(TOKEN_FILE, 'w', encoding='utf-8') as f:
                    f.write(creds.to_json())
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.end_headers()
                self.wfile.write(b"<h1>Autenticazione completata con successo!</h1><p>Puoi chiudere questa scheda.</p>")
                print("TOKEN_SAVED_SUCCESS", flush=True)
            else:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Errore: Nessun codice di autorizzazione ricevuto.")

if __name__ == '__main__':
    server = http.server.HTTPServer(('127.0.0.1', 8085), CallbackHandler)
    server.handle_request()
    server.server_close()
