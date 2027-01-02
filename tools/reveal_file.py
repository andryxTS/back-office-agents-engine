import ctypes
import json
import os
import shutil
import subprocess
import sys
from ctypes import wintypes

sys.stdout.reconfigure(encoding="utf-8")


def get_windows_downloads_dir() -> str:
    if sys.platform == "win32":
        try:
            import winreg

            key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                val, _ = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")
                if val:
                    expanded = os.path.expandvars(str(val).strip())
                    if expanded:
                        return os.path.abspath(expanded)
        except Exception:
            pass
    return os.path.join(os.path.expanduser("~"), "Downloads")


HOST_APP_ENV_EXACT = (
    "ELECTRON_RUN_AS_NODE",
    "ELECTRON_NO_ATTACH_CONSOLE",
    "ELECTRON_NO_ASAR",
    "NODE_OPTIONS",
    "NODE_INSPECT",
    "NODE_DEBUG",
    "CHROME_CRASHPAD_PIPE_NAME",
)
HOST_APP_ENV_PREFIXES = ("VSCODE_",)


def sanitize_native_env() -> list[str]:
    """Rimuove variabili d'ambiente ereditate da host Electron/VS Code prima di aprire app native."""
    exact_upper = {k.upper() for k in HOST_APP_ENV_EXACT}
    removed: list[str] = []
    for key in list(os.environ.keys()):
        upper = key.upper()
        if upper in exact_upper or any(upper.startswith(p) for p in HOST_APP_ENV_PREFIXES):
            os.environ.pop(key, None)
            removed.append(key)
    return removed


def reveal_in_explorer(abs_path: str) -> None:
    if sys.platform != "win32":
        return
    sanitize_native_env()
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(
        f'explorer.exe /select,"{abs_path}"',
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=flags,
    )


def open_native(abs_path: str) -> None:
    sanitize_native_env()
    os.startfile(abs_path)


def copy_to_downloads(abs_path: str) -> dict:
    downloads_dir = get_windows_downloads_dir()
    os.makedirs(downloads_dir, exist_ok=True)
    base = os.path.basename(abs_path)
    stem, ext = os.path.splitext(base)
    dest_path = os.path.join(downloads_dir, base)
    counter = 1
    while os.path.exists(dest_path):
        dest_path = os.path.join(downloads_dir, f"{stem} ({counter}){ext}")
        counter += 1
    shutil.copy2(abs_path, dest_path)
    return {
        "ok": True,
        "action": "copy-downloads",
        "downloads_dir": downloads_dir,
        "dest_path": dest_path,
        "dest_name": os.path.basename(dest_path),
        "size": os.path.getsize(dest_path),
    }


def render_pdf_thumb(abs_pdf_path: str, out_png_path: str) -> dict:
    try:
        import pymupdf as fitz_mod
    except ImportError:
        import fitz as fitz_mod

    os.makedirs(os.path.dirname(os.path.abspath(out_png_path)), exist_ok=True)
    doc = fitz_mod.open(abs_pdf_path)
    try:
        pages = int(doc.page_count)
        if pages <= 0:
            raise ValueError("PDF senza pagine")
        page = doc.load_page(0)
        scale = min(2.0, max(0.5, 900.0 / max(1.0, float(page.rect.width))))
        pix = page.get_pixmap(matrix=fitz_mod.Matrix(scale, scale), alpha=False)
        pix.save(out_png_path)
        return {
            "ok": True,
            "pages": pages,
            "width": int(pix.width),
            "height": int(pix.height),
            "out_path": os.path.abspath(out_png_path),
        }
    finally:
        doc.close()


def main() -> None:
    if len(sys.argv) < 2:
        print(json.dumps({"ok": False, "error": "Uso: reveal_file.py <reveal|open|copy-downloads|downloads-dir|pdf-thumb> [path]"}))
        sys.exit(1)

    action = sys.argv[1]
    if action == "downloads-dir":
        print(json.dumps({"ok": True, "downloads_dir": get_windows_downloads_dir()}, ensure_ascii=False))
        sys.exit(0)

    if action == "pdf-thumb":
        if len(sys.argv) < 4:
            print(json.dumps({"ok": False, "error": "Uso: reveal_file.py pdf-thumb <pdf_path> <out_png_path>"}))
            sys.exit(1)
        abs_pdf = os.path.abspath(sys.argv[2].strip())
        out_png = os.path.abspath(sys.argv[3].strip())
        if not os.path.exists(abs_pdf):
            print(json.dumps({"ok": False, "error": f"File non trovato: {abs_pdf}"}))
            sys.exit(2)
        try:
            res = render_pdf_thumb(abs_pdf, out_png)
            print(json.dumps(res, ensure_ascii=False))
            sys.exit(0)
        except Exception as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            sys.exit(3)

    if action not in ("reveal", "open", "copy-downloads") or len(sys.argv) < 3:
        print(json.dumps({"ok": False, "error": "Uso: reveal_file.py <reveal|open|copy-downloads> <path>"}))
        sys.exit(1)

    raw_path = sys.argv[2].strip()
    abs_path = os.path.abspath(raw_path)

    if not os.path.exists(abs_path):
        print(json.dumps({"ok": False, "error": f"File non trovato: {abs_path}"}))
        sys.exit(2)

    if action == "reveal":
        try:
            reveal_in_explorer(abs_path)
            print(json.dumps({"ok": True, "action": action, "path": abs_path}, ensure_ascii=False))
        except OSError as exc:
            msg = str(exc)
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
            sys.exit(3)
    elif action == "open":
        try:
            open_native(abs_path)
            print(json.dumps({"ok": True, "action": action, "path": abs_path}, ensure_ascii=False))
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1155:
                msg = "Nessuna applicazione predefinita associata a questo tipo di file."
            else:
                msg = str(exc)
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
            sys.exit(3)
    elif action == "copy-downloads":
        res = copy_to_downloads(abs_path)
        print(json.dumps(res, ensure_ascii=False))

    sys.exit(0)


if __name__ == "__main__":
    main()
