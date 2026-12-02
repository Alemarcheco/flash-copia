"""Cosas propias de Windows: portapapeles del Explorador, menú contextual,
una sola ventana abierta, apagar el PC y abrir carpetas."""
import json
import os
import socket
import subprocess
import sys
import threading

PUERTO = 47332
ES_WINDOWS = os.name == "nt"


def carpeta_datos():
    base = os.environ.get("APPDATA") or os.path.expanduser("~/.config")
    ruta = os.path.join(base, "Flash Copia")
    os.makedirs(ruta, exist_ok=True)
    return ruta


def ejecutable():
    if getattr(sys, "frozen", False):
        return '"%s"' % sys.executable
    return '"%s" "%s"' % (sys.executable.replace("python.exe", "pythonw.exe"),
                          os.path.join(os.path.dirname(os.path.abspath(__file__)), "flash_copia.py"))


# ------------------------------------------------------------ portapapeles

def archivos_del_portapapeles():
    """Lo que se copió (Ctrl+C) o cortó (Ctrl+X) en el Explorador.

    Devuelve (lista_de_rutas, cortar).
    """
    if not ES_WINDOWS:
        return [], False
    import ctypes
    from ctypes import wintypes
    user32, shell32, kernel32 = ctypes.windll.user32, ctypes.windll.shell32, ctypes.windll.kernel32
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterClipboardFormatW.restype = wintypes.UINT
    shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
    shell32.DragQueryFileW.restype = wintypes.UINT
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]

    rutas, cortar = [], False
    for _ in range(10):
        if user32.OpenClipboard(None):
            break
        import time
        time.sleep(0.05)
    else:
        return [], False
    try:
        h = user32.GetClipboardData(15)          # CF_HDROP
        if h:
            n = shell32.DragQueryFileW(h, 0xFFFFFFFF, None, 0)
            for i in range(n):
                largo = shell32.DragQueryFileW(h, i, None, 0)
                buf = ctypes.create_unicode_buffer(largo + 1)
                shell32.DragQueryFileW(h, i, buf, largo + 1)
                rutas.append(buf.value)
        fmt = user32.RegisterClipboardFormatW("Preferred DropEffect")
        h2 = user32.GetClipboardData(fmt)
        if h2:
            p = kernel32.GlobalLock(h2)
            if p:
                cortar = bool(ctypes.c_uint32.from_address(p).value & 2)
                kernel32.GlobalUnlock(h2)
    finally:
        user32.CloseClipboard()
    return rutas, cortar


# ------------------------------------------------------------ menú del Explorador

_CLAVES_MENU = [
    (r"Software\Classes\Directory\Background\shell\FlashCopiaPegar", "Pegar con Flash Copia", "--pegar \"%V\""),
    (r"Software\Classes\Directory\shell\FlashCopiaPegar", "Pegar dentro con Flash Copia", "--pegar \"%1\""),
    (r"Software\Classes\Drive\shell\FlashCopiaPegar", "Pegar con Flash Copia", "--pegar \"%1\""),
]


def menu_instalado():
    if not ES_WINDOWS:
        return False
    import winreg
    try:
        winreg.OpenKey(winreg.HKEY_CURRENT_USER, _CLAVES_MENU[0][0]).Close()
        return True
    except OSError:
        return False


def instalar_menu(poner=True):
    if not ES_WINDOWS:
        return
    import winreg
    exe = ejecutable()
    icono = sys.executable if getattr(sys, "frozen", False) else ""
    for clave, texto, args in _CLAVES_MENU:
        if poner:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, clave) as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, texto)
                if icono:
                    winreg.SetValueEx(k, "Icon", 0, winreg.REG_SZ, icono)
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, clave + r"\command") as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "%s %s" % (exe, args))
        else:
            for sub in (clave + r"\command", clave):
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
                except OSError:
                    pass


# ------------------------------------------------------------ una sola ventana

def enviar_a_abierto(argumentos):
    """Si ya hay un Flash Copia abierto, le manda los argumentos y devuelve True."""
    try:
        with socket.create_connection(("127.0.0.1", PUERTO), timeout=1.5) as s:
            s.sendall(json.dumps({"args": argumentos, "cwd": os.getcwd()}).encode("utf-8"))
            s.shutdown(socket.SHUT_WR)
            return s.recv(16) == b"ok"
    except OSError:
        return False


def escuchar(recibir):
    """Atiende a otros FlashCopia.exe que se abran (p. ej. desde el menú del Explorador)."""
    servidor = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        servidor.bind(("127.0.0.1", PUERTO))
    except OSError:
        return False
    servidor.listen(8)

    def bucle():
        while True:
            try:
                c, _ = servidor.accept()
            except OSError:
                return
            with c:
                try:
                    c.settimeout(3)
                    datos = b""
                    while True:
                        b = c.recv(65536)
                        if not b:
                            break
                        datos += b
                    msg = json.loads(datos.decode("utf-8"))
                    c.sendall(b"ok")
                    recibir(msg.get("args", []))
                except Exception:
                    pass
    threading.Thread(target=bucle, daemon=True).start()
    return True


# ------------------------------------------------------------ varios

def abrir_carpeta(ruta, seleccionar=None):
    if ES_WINDOWS:
        if seleccionar and os.path.exists(seleccionar):
            subprocess.Popen(["explorer", "/select,", seleccionar])
        else:
            os.startfile(ruta)
    else:
        subprocess.Popen(["xdg-open", ruta])


def apagar(cancelar=False):
    if ES_WINDOWS:
        subprocess.Popen(["shutdown", "/a"] if cancelar else ["shutdown", "/s", "/t", "60"],
                         creationflags=0x08000000)


def suspender():
    if ES_WINDOWS:
        subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
                         creationflags=0x08000000)


def poner_ids_de_app():
    """Icono propio en la barra de tareas y nitidez en pantallas con zoom."""
    if not ES_WINDOWS:
        return
    import ctypes
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("FlashCopia.App.1")
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


# ------------------------------------------------------------ iniciar con Windows

_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"


def inicio_con_windows():
    if not ES_WINDOWS:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN) as k:
            winreg.QueryValueEx(k, "Flash Copia")
        return True
    except OSError:
        return False


def poner_inicio_con_windows(poner=True):
    if not ES_WINDOWS:
        return
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN) as k:
        if poner:
            winreg.SetValueEx(k, "Flash Copia", 0, winreg.REG_SZ, "%s --bandeja" % ejecutable())
        else:
            try:
                winreg.DeleteValue(k, "Flash Copia")
            except OSError:
                pass


# ------------------------------------------------------------ tomar el Ctrl+V del Explorador

def carpeta_escritorio():
    if ES_WINDOWS:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf) == 0:
            return buf.value
    return os.path.join(os.path.expanduser("~"), "Desktop")


def carpeta_de_ventana(hwnd):
    """Carpeta que muestra una ventana del Explorador (la pestaña activa en Windows 11)."""
    import ctypes
    user32 = ctypes.windll.user32

    def clase(h):
        b = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(h, b, 256)
        return b.value

    def texto(h):
        b = ctypes.create_unicode_buffer(1024)
        user32.GetWindowTextW(h, b, 1024)
        return b.value

    if clase(hwnd) in ("Progman", "WorkerW"):
        return carpeta_escritorio()

    # En Windows 11 con pestañas, la primera ShellTabWindowClass es la pestaña visible.
    user32.FindWindowExW.restype = ctypes.c_void_p
    user32.FindWindowExW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p]
    pestaña = user32.FindWindowExW(hwnd, None, "ShellTabWindowClass", None)
    nombre_activo = texto(pestaña) if pestaña else ""
    titulo = texto(hwnd)

    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    try:
        candidatos = []
        for w in win32com.client.Dispatch("Shell.Application").Windows():
            try:
                if int(w.HWND) != int(hwnd):
                    continue
                ruta = w.Document.Folder.Self.Path
                candidatos.append((w.LocationName, ruta))
            except Exception:
                continue
    finally:
        pythoncom.CoUninitialize()
    candidatos = [(n, r) for n, r in candidatos if r and os.path.isdir(r)]
    if len(candidatos) == 1:
        return candidatos[0][1]
    for referencia in (nombre_activo, titulo):
        if not referencia:
            continue
        iguales = [r for n, r in candidatos if n == referencia or referencia.startswith(n + " ")]
        if len(iguales) >= 1 and len(set(iguales)) == 1:
            return iguales[0]
    return None


def vaciar_portapapeles():
    if ES_WINDOWS:
        import ctypes
        u = ctypes.windll.user32
        if u.OpenClipboard(None):
            u.EmptyClipboard()
            u.CloseClipboard()


class GanchoPegar:
    """Toma el Ctrl+V del Explorador cuando lo copiado son archivos y se lo pasa a Flash Copia.

    Si no puede saber a qué carpeta se pega (p. ej. un teléfono conectado o una carpeta
    especial), deja pasar el Ctrl+V y Windows copia como siempre.
    """
    MAGIA = 0x43505931
    VENTANAS = ("CabinetWClass", "ExploreWClass", "Progman", "WorkerW")
    FOCOS = ("DirectUIHWND", "SysListView32")

    def __init__(self, al_pegar):
        self.al_pegar = al_pegar          # función(rutas, destino, cortar)
        self.activo = True
        self._hilo = None

    def iniciar(self):
        if not ES_WINDOWS or self._hilo:
            return
        self._hilo = threading.Thread(target=self._bucle, name="gancho", daemon=True)
        self._hilo.start()

    def _bucle(self):
        import ctypes
        from ctypes import wintypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32

        class KBD(ctypes.Structure):
            _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class GUITHREADINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwndActive", wintypes.HWND),
                        ("hwndFocus", wintypes.HWND), ("hwndCapture", wintypes.HWND),
                        ("hwndMenuOwner", wintypes.HWND), ("hwndMoveSize", wintypes.HWND),
                        ("hwndCaret", wintypes.HWND), ("rcCaret", wintypes.RECT)]

        LRESULT = ctypes.c_ssize_t
        PROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, PROC, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = ctypes.c_void_p
        user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = LRESULT
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
        user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE

        def clase(h):
            b = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(h, b, 64)
            return b.value

        def pulsada(vk):
            return bool(user32.GetAsyncKeyState(vk) & 0x8000)

        def explorador_enfocado():
            fg = user32.GetForegroundWindow()
            if not fg or clase(fg) not in self.VENTANAS:
                return None
            info = GUITHREADINFO()
            info.cbSize = ctypes.sizeof(GUITHREADINFO)
            if not user32.GetGUIThreadInfo(user32.GetWindowThreadProcessId(fg, None), ctypes.byref(info)):
                return None
            if info.hwndCaret:                     # se está escribiendo (renombrar, barra de dirección…)
                return None
            if not info.hwndFocus or clase(info.hwndFocus) not in self.FOCOS:
                return None
            return fg

        def proc(codigo, wparam, lparam):
            try:
                if codigo == 0 and self.activo and wparam in (0x100, 0x104):
                    kb = ctypes.cast(lparam, ctypes.POINTER(KBD)).contents
                    if (kb.vkCode == 0x56 and kb.dwExtraInfo != self.MAGIA and pulsada(0x11)
                            and not pulsada(0x12) and not pulsada(0x5B) and not pulsada(0x5C)
                            and not pulsada(0x10) and user32.IsClipboardFormatAvailable(15)):
                        fg = explorador_enfocado()
                        if fg:
                            threading.Thread(target=self._resolver, args=(int(fg),), daemon=True).start()
                            return 1
            except Exception:
                pass
            return user32.CallNextHookEx(None, codigo, wparam, lparam)

        self._proc = PROC(proc)
        self._gancho = user32.SetWindowsHookExW(13, self._proc, kernel32.GetModuleHandleW(None), 0)
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def _resolver(self, hwnd):
        destino = None
        try:
            rutas, cortar = archivos_del_portapapeles()
            destino = carpeta_de_ventana(hwnd) if rutas else None
        except Exception:
            rutas, cortar = [], False
        if rutas and destino and os.path.isdir(destino):
            if cortar:
                vaciar_portapapeles()      # como hace Windows: lo cortado se pega una sola vez
            self.al_pegar(rutas, destino, cortar)
        else:
            self._reenviar()

    def _reenviar(self):
        """Devuelve el Ctrl+V a Windows tal cual."""
        import ctypes
        from ctypes import wintypes

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class INPUT(ctypes.Structure):
            class _U(ctypes.Union):
                _fields_ = [("ki", KEYBDINPUT), ("relleno", ctypes.c_byte * 32)]
            _anonymous_ = ("u",)
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]

        teclas = [(0x11, 0), (0x56, 0), (0x56, 2), (0x11, 2)]
        arreglo = (INPUT * len(teclas))()
        for i, (vk, flags) in enumerate(teclas):
            arreglo[i].type = 1
            arreglo[i].ki = KEYBDINPUT(vk, 0, flags, 0, self.MAGIA)
        ctypes.windll.user32.SendInput(len(teclas), arreglo, ctypes.sizeof(INPUT))


# ------------------------------------------------------------ aspecto de Windows 11

def windows_en_oscuro():
    if not ES_WINDOWS:
        return os.environ.get("FLASH_COPIA_OSCURO") == "1"
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


def barra_titulo(ventana, oscuro, color_fondo=None):
    """Barra de título oscura/clara, esquinas redondeadas y del mismo color que la ventana (Windows 11)."""
    if not ES_WINDOWS:
        return
    import ctypes
    try:
        ventana.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(ventana.winfo_id()) or ventana.winfo_id()
        dwm = ctypes.windll.dwmapi

        def poner(atributo, valor):
            v = ctypes.c_int(valor)
            dwm.DwmSetWindowAttribute(hwnd, atributo, ctypes.byref(v), ctypes.sizeof(v))
        poner(20, 1 if oscuro else 0)          # DWMWA_USE_IMMERSIVE_DARK_MODE
        poner(33, 2)                           # DWMWA_WINDOW_CORNER_PREFERENCE = redondeadas
        if color_fondo and color_fondo.startswith("#") and len(color_fondo) == 7:
            r, g, b = int(color_fondo[1:3], 16), int(color_fondo[3:5], 16), int(color_fondo[5:7], 16)
            poner(35, (b << 16) | (g << 8) | r)  # DWMWA_CAPTION_COLOR
    except Exception:
        pass


_MENU_CLASICO = r"Software\Classes\CLSID\{86ca1aa0-34aa-4e8b-a509-50c905bae2a2}"


def menu_clasico_activo():
    if not ES_WINDOWS:
        return False
    import winreg
    try:
        winreg.OpenKey(winreg.HKEY_CURRENT_USER, _MENU_CLASICO + r"\InprocServer32").Close()
        return True
    except OSError:
        return False


def poner_menu_clasico(poner=True):
    """Windows 11: muestra el clic derecho completo (con «Pegar con Flash Copia») sin «Mostrar más opciones»."""
    if not ES_WINDOWS:
        return
    import winreg
    if poner:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _MENU_CLASICO + r"\InprocServer32") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "")
    else:
        for sub in (_MENU_CLASICO + r"\InprocServer32", _MENU_CLASICO):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
            except OSError:
                pass


def reiniciar_explorador():
    if ES_WINDOWS:
        subprocess.run(["taskkill", "/f", "/im", "explorer.exe"], creationflags=0x08000000)
        subprocess.Popen(["explorer.exe"])


def cargar_fuentes(carpeta):
    """Carga las letras incluidas (Nunito) solo para este programa, sin instalarlas en Windows."""
    if not ES_WINDOWS or not os.path.isdir(carpeta):
        return
    import ctypes
    for nombre in os.listdir(carpeta):
        if nombre.lower().endswith((".ttf", ".otf")):
            try:
                ctypes.windll.gdi32.AddFontResourceExW(ctypes.c_wchar_p(os.path.join(carpeta, nombre)), 0x10, 0)
            except Exception:
                pass
