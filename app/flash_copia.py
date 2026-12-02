"""Flash Copia — copiador de archivos para Windows con cola, pausa y copia forzada.

Gratis, sin cuentas. La ventana usa Tkinter; el trabajo lo hace motor.py.
"""
import collections
import json
import os
import queue
import sys
import threading
import time

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import motor
import sistema
from bandeja import Bandeja
from motor import (CANCELADO, COPIANDO, ERROR, HECHO, OMITIDO, PENDIENTE, SIN_ESPACIO,
                   TEXTO_ESTADO, formato_tamano, formato_tiempo)

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
except Exception:          # sin arrastrar y soltar, pero funciona igual
    TkinterDnD = None

VERSION = "1.0.0"
NOMBRE = "Flash Copia"

SI_EXISTE = [
    ("preguntar", "Preguntarme"),
    ("reemplazar", "Reemplazar siempre"),
    ("si_es_nuevo", "Reemplazar si es más nuevo"),
    ("omitir", "Omitir (dejar el que hay)"),
    ("renombrar", "Guardar los dos (renombrar)"),
]
SI_ERROR = [
    ("preguntar", "Preguntarme"),
    ("reintentar", "Reintentar y, si no, omitir"),
    ("omitir", "Omitir y apuntarlo en el registro"),
]
SIN_ESPACIO_OPC = [
    ("preguntar", "Parar y preguntarme"),
    ("seguir", "Copiar lo que quepa y dejar el resto esperando"),
]
AL_TERMINAR = [
    ("nada", "No hacer nada"),
    ("cerrar", "Cerrar Flash Copia"),
    ("suspender", "Suspender el PC"),
    ("apagar", "Apagar el PC"),
]

_ESTADOS_CLARO = {
    HECHO: "#0f7b0f", ERROR: "#c42b1c", SIN_ESPACIO: "#9d5d00", OMITIDO: "#6e6e6e",
    CANCELADO: "#8a8a8a", COPIANDO: "#005fb8", PENDIENTE: "#1b1b1b",
}
_ESTADOS_OSCURO = {
    HECHO: "#6ccb5f", ERROR: "#ff99a4", SIN_ESPACIO: "#fce100", OMITIDO: "#a0a0a0",
    CANCELADO: "#8a8a8a", COPIANDO: "#60cdff", PENDIENTE: "#ffffff",
}
TEMA_CLARO = dict(fondo="#fafafa", texto="#1b1b1b", suave="#616161", borde="#e0e0e0", campo="#ffffff",
                  acento="#005fb8", grafica_fondo="#ffffff", grafica_progreso="#dff6dd", grafica_area="#a7dba7",
                  grafica_linea="#0f7b0f", aviso_fondo="#fff4ce", aviso_borde="#f0d78a", aviso_texto="#3d2c00",
                  aviso_icono="#9d5d00", fila_copiando="#e5f1fb", estados=_ESTADOS_CLARO)
TEMA_OSCURO = dict(fondo="#1c1c1c", texto="#ffffff", suave="#b5b5b5", borde="#3d3d3d", campo="#2b2b2b",
                   acento="#60cdff", grafica_fondo="#262626", grafica_progreso="#1d3a1f", grafica_area="#2f6b31",
                   grafica_linea="#6ccb5f", aviso_fondo="#433519", aviso_borde="#5e4b20", aviso_texto="#ffffff",
                   aviso_icono="#fce100", fila_copiando="#1f3a4d", estados=_ESTADOS_OSCURO)
COLORES = _ESTADOS_CLARO
_TEMA = {"oscuro": False, "fondo": "#fafafa"}


def aplicar_barra(ventana):
    """Barra de título del color del tema (Windows 11)."""
    try:
        ventana.after(10, lambda: sistema.barra_titulo(ventana, _TEMA["oscuro"], _TEMA["fondo"]))
    except tk.TclError:
        pass


class Pista:
    """Texto de ayuda al dejar el ratón encima (tooltip)."""

    def __init__(self, widget, texto):
        self.widget, self.texto, self.ventana, self._id = widget, texto, None, None
        widget.bind("<Enter>", self._programar, add=True)
        widget.bind("<Leave>", self._ocultar, add=True)
        widget.bind("<ButtonPress>", self._ocultar, add=True)

    def _programar(self, _e=None):
        self._id = self.widget.after(600, self._mostrar)

    def _mostrar(self):
        if self.ventana:
            return
        x = self.widget.winfo_rootx() + 8
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self.ventana = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry("+%d+%d" % (x, y))
        oscuro = _TEMA["oscuro"]
        tk.Label(tw, text=self.texto, justify="left", wraplength=320, padx=8, pady=5,
                 bg="#2b2b2b" if oscuro else "#ffffff", fg="#ffffff" if oscuro else "#1b1b1b",
                 highlightthickness=1, highlightbackground="#454545" if oscuro else "#d0d0d0").pack()

    def _ocultar(self, _e=None):
        if self._id:
            self.widget.after_cancel(self._id)
            self._id = None
        if self.ventana:
            self.ventana.destroy()
            self.ventana = None


def texto_de(lista, clave):
    return dict(lista).get(clave, lista[0][1])


def clave_de(lista, texto):
    for k, t in lista:
        if t == texto:
            return k
    return lista[0][0]


# ======================================================================= config

def ruta_config():
    return os.path.join(sistema.carpeta_datos(), "config.json")


def ruta_cola():
    return os.path.join(sistema.carpeta_datos(), "cola.json")


def cargar_config():
    config = {
        "opciones": dict(motor.POR_DEFECTO),
        "ultimo_destino": os.path.expanduser("~"),
        "guardar_cola": True,
        "al_terminar": "nada",
        "geometria": "1060x680",
        "bandeja": True,              # minimizar/cerrar deja Flash Copia junto al reloj
        "reemplazar_pegar": True,     # Flash Copia se encarga del Ctrl+V del Explorador
        "compacta": True,
        "tema": "auto",
    }
    try:
        with open(ruta_config(), encoding="utf-8") as f:
            guardada = json.load(f)
        config["opciones"].update(guardada.pop("opciones", {}))
        config.update(guardada)
    except (OSError, ValueError):
        pass
    config["opciones"]["limite_mb"] = 0 if not config["opciones"].get("limite_mb") else config["opciones"]["limite_mb"]
    return config


def guardar_config(config):
    try:
        with open(ruta_config(), "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


# ======================================================================= diálogos

class Dialogo(tk.Toplevel):
    """Ventanita modal con mensaje y botones. Devuelve (valor, casilla_marcada)."""

    def __init__(self, padre, titulo, mensaje, botones, detalle=None, casilla=None,
                 icono="pregunta", por_defecto=None):
        super().__init__(padre)
        self.withdraw()
        self.title(titulo)
        self.transient(padre)
        self.resizable(False, False)
        self.resultado = (botones[-1][1], False)
        self.casilla = tk.BooleanVar(value=False)
        marco = ttk.Frame(self, padding=18)
        marco.pack(fill="both", expand=True)

        simbolos = {"pregunta": ("?", "#0067c0"), "aviso": ("!", "#b35900"), "error": ("✕", "#c42b1c")}
        s, color = simbolos.get(icono, simbolos["pregunta"])
        cab = ttk.Frame(marco)
        cab.pack(fill="x")
        lienzo = tk.Canvas(cab, width=38, height=38, highlightthickness=0, bg=padre.cget("bg") if False else self._fondo())
        lienzo.create_oval(2, 2, 36, 36, fill=color, outline=color)
        lienzo.create_text(19, 19, text=s, fill="white", font=("Segoe UI", 15, "bold"))
        lienzo.pack(side="left", anchor="n", padx=(0, 12))
        ttk.Label(cab, text=mensaje, wraplength=470, justify="left", style="Pregunta.TLabel").pack(side="left", fill="x")

        if detalle:
            tabla = ttk.Frame(marco, padding=(50, 12, 0, 0))
            tabla.pack(fill="x")
            for i, fila in enumerate(detalle):
                for j, celda in enumerate(fila):
                    estilo = "Cabecera.TLabel" if (i == 0 or j == 0) else "TLabel"
                    ttk.Label(tabla, text=celda, style=estilo).grid(row=i, column=j, sticky="w", padx=(0, 18), pady=1)

        if casilla:
            ttk.Checkbutton(marco, text=casilla, variable=self.casilla).pack(anchor="w", padx=(50, 0), pady=(12, 0))

        fila = ttk.Frame(marco)
        fila.pack(fill="x", pady=(18, 0))
        primero = None
        for texto, valor in reversed(botones):
            b = ttk.Button(fila, text=texto, command=lambda v=valor: self._elegir(v),
                           style="Accent.TButton" if valor == por_defecto else "TButton")
            b.pack(side="right", padx=(6, 0))
            if valor == por_defecto:
                primero = b
        self.protocol("WM_DELETE_WINDOW", lambda: self._elegir(botones[-1][1]))
        self.bind("<Escape>", lambda _e: self._elegir(botones[-1][1]))
        self.update_idletasks()
        x = padre.winfo_rootx() + max(0, (padre.winfo_width() - self.winfo_reqwidth()) // 2)
        y = padre.winfo_rooty() + max(0, (padre.winfo_height() - self.winfo_reqheight()) // 3)
        self.geometry("+%d+%d" % (x, y))
        self.deiconify()
        aplicar_barra(self)
        self.grab_set()
        (primero or self).focus_set()
        if primero:
            self.bind("<Return>", lambda _e: primero.invoke())

    def _fondo(self):
        return ttk.Style().lookup("TFrame", "background") or "#f3f3f3"

    def _elegir(self, valor):
        self.resultado = (valor, self.casilla.get())
        self.grab_release()
        self.destroy()

    def mostrar(self):
        self.wait_window()
        return self.resultado


class NuevaTarea(tk.Toplevel):
    """Elegir destino y si se copia o se mueve."""

    def __init__(self, app, rutas, mover=False):
        super().__init__(app.root)
        self.app = app
        self.rutas = rutas
        self.resultado = None
        self.withdraw()
        self.title("Nueva copia")
        self.transient(app.root)
        self.resizable(False, False)
        m = ttk.Frame(self, padding=18)
        m.pack(fill="both", expand=True)

        carpetas = sum(1 for r in rutas if os.path.isdir(r))
        archivos = len(rutas) - carpetas
        partes = []
        if archivos:
            partes.append("%d archivo%s" % (archivos, "" if archivos == 1 else "s"))
        if carpetas:
            partes.append("%d carpeta%s" % (carpetas, "" if carpetas == 1 else "s"))
        ttk.Label(m, text="Vas a copiar " + " y ".join(partes), style="Titulo.TLabel").pack(anchor="w")
        muestra = "\n".join("• " + (os.path.basename(r.rstrip("\\/")) or r) for r in rutas[:5])
        if len(rutas) > 5:
            muestra += "\n… y %d más" % (len(rutas) - 5)
        ttk.Label(m, text=muestra, style="Suave.TLabel").pack(anchor="w", pady=(4, 12))

        ttk.Label(m, text="Destino:").pack(anchor="w")
        fila = ttk.Frame(m)
        fila.pack(fill="x", pady=(2, 2))
        self.destino = tk.StringVar(value=app.config["ultimo_destino"])
        e = ttk.Entry(fila, textvariable=self.destino, width=58)
        e.pack(side="left", fill="x", expand=True)
        ttk.Button(fila, text="Elegir…", command=self._elegir).pack(side="left", padx=(6, 0))
        self.libre = ttk.Label(m, text="", style="Suave.TLabel")
        self.libre.pack(anchor="w", pady=(0, 10))
        self.destino.trace_add("write", lambda *_: self._medir())

        self.mover = tk.BooleanVar(value=mover)
        op = ttk.Frame(m)
        op.pack(anchor="w")
        ttk.Radiobutton(op, text="Copiar", variable=self.mover, value=False).pack(side="left")
        ttk.Radiobutton(op, text="Mover (se borran del origen al terminar)", variable=self.mover,
                        value=True).pack(side="left", padx=(16, 0))

        botones = ttk.Frame(m)
        botones.pack(fill="x", pady=(18, 0))
        ttk.Button(botones, text="Cancelar", command=self.destroy).pack(side="right", padx=(6, 0))
        ok = ttk.Button(botones, text="Añadir a la cola", style="Accent.TButton", command=self._aceptar)
        ok.pack(side="right")
        self.bind("<Return>", lambda _e: self._aceptar())
        self.bind("<Escape>", lambda _e: self.destroy())
        self._medir()
        self.update_idletasks()
        r = app.root
        self.geometry("+%d+%d" % (r.winfo_rootx() + max(0, (r.winfo_width() - self.winfo_reqwidth()) // 2),
                                  r.winfo_rooty() + 80))
        self.deiconify()
        aplicar_barra(self)
        self.grab_set()
        ok.focus_set()

    def _medir(self):
        d = self.destino.get().strip()
        if not d:
            self.libre.config(text="")
            return
        libre = motor.espacio_libre(d)
        if libre >= 1 << 60:
            self.libre.config(text="")
            return
        self.libre.config(text="Libre en %s: %s" % (motor.unidad_de(d), formato_tamano(libre)))

    def _elegir(self):
        d = filedialog.askdirectory(parent=self, initialdir=self.destino.get() or None,
                                    title="¿A qué carpeta copio?")
        if d:
            self.destino.set(os.path.normpath(d))

    def _aceptar(self):
        d = self.destino.get().strip()
        if not d:
            messagebox.showwarning(NOMBRE, "Elige la carpeta de destino.", parent=self)
            return
        self.resultado = (os.path.normpath(d), self.mover.get())
        self.destroy()

    def mostrar(self):
        self.wait_window()
        return self.resultado


class Opciones(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.withdraw()
        self.title("Opciones de Flash Copia")
        self.transient(app.root)
        self.resizable(False, False)
        o = app.motor.opciones
        m = ttk.Frame(self, padding=18)
        m.pack(fill="both", expand=True)

        def combo(fila, texto, lista, valor):
            ttk.Label(m, text=texto).grid(row=fila, column=0, sticky="w", pady=4)
            v = tk.StringVar(value=texto_de(lista, valor))
            ttk.Combobox(m, textvariable=v, values=[t for _, t in lista], state="readonly",
                         width=40).grid(row=fila, column=1, sticky="w", pady=4)
            return v

        self.existe = combo(0, "Si el archivo ya existe:", SI_EXISTE, o["si_existe"])
        self.error = combo(1, "Si hay un error:", SI_ERROR, o["si_error"])
        ttk.Label(m, text="Reintentos:").grid(row=2, column=0, sticky="w", pady=4)
        f = ttk.Frame(m)
        f.grid(row=2, column=1, sticky="w")
        self.reintentos = tk.IntVar(value=int(o["reintentos"]))
        ttk.Spinbox(f, from_=0, to=50, width=5, textvariable=self.reintentos).pack(side="left")
        ttk.Label(f, text="  esperando").pack(side="left")
        self.espera = tk.DoubleVar(value=float(o["espera_reintento"]))
        ttk.Spinbox(f, from_=0.5, to=60, increment=0.5, width=5, textvariable=self.espera).pack(side="left", padx=4)
        ttk.Label(f, text="segundos entre intentos").pack(side="left")
        self.espacio = combo(3, "Si no cabe todo en el destino:", SIN_ESPACIO_OPC, o["sin_espacio"])

        self.esperar = tk.BooleanVar(value=o["esperar_espacio"])
        self.pequenos = tk.BooleanVar(value=o["pequenos_primero"])
        self.verificar = tk.BooleanVar(value=o["verificar"])
        self.guardar = tk.BooleanVar(value=app.config.get("guardar_cola", True))
        casillas = [
            (self.esperar, "Cuando falte espacio, seguir solo en cuanto se libere"),
            (self.pequenos, "Al añadir, poner primero los archivos pequeños (caben más)"),
            (self.verificar, "Verificar cada archivo después de copiarlo (más lento, más seguro)"),
            (self.guardar, "Al cerrar, guardar la cola para continuar después"),
        ]
        for i, (var, texto) in enumerate(casillas):
            ttk.Checkbutton(m, text=texto, variable=var).grid(row=4 + i, column=0, columnspan=2, sticky="w", pady=2)

        ttk.Label(m, text="Limitar velocidad:").grid(row=8, column=0, sticky="w", pady=(10, 4))
        f2 = ttk.Frame(m)
        f2.grid(row=8, column=1, sticky="w", pady=(10, 4))
        self.limite = tk.IntVar(value=int(o.get("limite_mb") or 0))
        ttk.Spinbox(f2, from_=0, to=5000, width=7, textvariable=self.limite).pack(side="left")
        ttk.Label(f2, text=" MB/s   (0 = sin límite)").pack(side="left")

        ttk.Separator(m).grid(row=9, column=0, columnspan=2, sticky="ew", pady=12)
        self.reemplazar = tk.BooleanVar(value=app.config.get("reemplazar_pegar", True))
        self.bandeja = tk.BooleanVar(value=app.config.get("bandeja", True))
        self.inicio = tk.BooleanVar(value=sistema.inicio_con_windows())
        ttk.Checkbutton(m, text="Usar Flash Copia al pegar archivos en el Explorador (Ctrl+V)",
                        variable=self.reemplazar).grid(row=10, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(m, text="Al minimizar o cerrar, quedarse en la bandeja junto al reloj",
                        variable=self.bandeja).grid(row=11, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(m, text="Iniciar con Windows (escondido en la bandeja)",
                        variable=self.inicio).grid(row=12, column=0, columnspan=2, sticky="w", pady=2)
        self.tema = tk.StringVar(value={"auto": "Como Windows", "claro": "Claro", "oscuro": "Oscuro"}[app.config.get("tema", "auto")])
        ttk.Label(m, text="Tema:").grid(row=15, column=0, sticky="w", pady=(8, 0))
        ft = ttk.Frame(m)
        ft.grid(row=15, column=1, sticky="w", pady=(8, 0))
        ttk.Combobox(ft, textvariable=self.tema, values=["Como Windows", "Claro", "Oscuro"], state="readonly",
                     width=16).pack(side="left")
        ttk.Label(ft, text="  (se aplica al volver a abrir)", style="Suave.TLabel").pack(side="left")
        if sistema.ES_WINDOWS:
            self.clasico = tk.BooleanVar(value=sistema.menu_clasico_activo())
            ttk.Checkbutton(m, text="Windows 11: ver «Pegar con Flash Copia» directamente al hacer clic derecho\n"
                                    "(muestra el menú completo, sin tener que pulsar «Mostrar más opciones»)",
                            variable=self.clasico).grid(row=16, column=0, columnspan=2, sticky="w", pady=(8, 0))
            self.menu_txt = tk.StringVar()
            ttk.Label(m, text="Clic derecho:").grid(row=13, column=0, sticky="w", pady=(8, 0))
            ttk.Button(m, textvariable=self.menu_txt, command=self._menu).grid(row=13, column=1, sticky="w", pady=(8, 0))
            self._poner_menu_txt()

        b = ttk.Frame(m)
        b.grid(row=17, column=0, columnspan=2, sticky="e", pady=(18, 0))
        ttk.Button(b, text="Guardar", style="Accent.TButton", command=self._guardar).pack(side="left")
        ttk.Button(b, text="Cancelar", command=self.destroy).pack(side="left", padx=(6, 0))
        self.bind("<Escape>", lambda _e: self.destroy())
        self.update_idletasks()
        r = app.root
        self.geometry("+%d+%d" % (r.winfo_rootx() + max(0, (r.winfo_width() - self.winfo_reqwidth()) // 2),
                                  r.winfo_rooty() + 60))
        self.deiconify()
        aplicar_barra(self)
        self.grab_set()

    def _poner_menu_txt(self):
        self.menu_txt.set("Quitar «Pegar con Flash Copia»" if sistema.menu_instalado()
                          else "Añadir «Pegar con Flash Copia» al clic derecho")

    def _menu(self):
        sistema.instalar_menu(not sistema.menu_instalado())
        self._poner_menu_txt()

    def _guardar(self):
        o = self.app.motor.opciones
        o["si_existe"] = clave_de(SI_EXISTE, self.existe.get())
        o["si_error"] = clave_de(SI_ERROR, self.error.get())
        o["sin_espacio"] = clave_de(SIN_ESPACIO_OPC, self.espacio.get())
        try:
            o["reintentos"] = max(0, int(self.reintentos.get()))
            o["espera_reintento"] = max(0.5, float(self.espera.get()))
            o["limite_mb"] = max(0, int(self.limite.get()))
        except (tk.TclError, ValueError):
            pass
        o["esperar_espacio"] = self.esperar.get()
        o["pequenos_primero"] = self.pequenos.get()
        o["verificar"] = self.verificar.get()
        self.app.motor.recordar.clear()
        self.app.config["guardar_cola"] = self.guardar.get()
        self.app.config["reemplazar_pegar"] = self.reemplazar.get()
        self.app.config["tema"] = {"Como Windows": "auto", "Claro": "claro", "Oscuro": "oscuro"}[self.tema.get()]
        if sistema.ES_WINDOWS and self.clasico.get() != sistema.menu_clasico_activo():
            sistema.poner_menu_clasico(self.clasico.get())
            if messagebox.askyesno(NOMBRE, "Para ver el cambio en el clic derecho hay que reiniciar el Explorador "
                                           "(la barra de tareas parpadeará un segundo). ¿Lo reinicio ahora?", parent=self):
                sistema.reiniciar_explorador()
        self.app.config["bandeja"] = self.bandeja.get()
        if self.inicio.get() != sistema.inicio_con_windows():
            sistema.poner_inicio_con_windows(self.inicio.get())
        self.app.sincronizar_controles()
        self.app.guardar_config()
        self.destroy()


# ======================================================================= ventana

class App:
    def __init__(self, root, argumentos):
        self.root = root
        self.config = cargar_config()
        self._preguntas = queue.Queue()
        self._termino = False
        self._cerrando = False
        self._analizando = 0
        self._orden = -1
        self._vistas = {}
        self._log_i = 0
        self._muestras = collections.deque(maxlen=40)
        self._ultimo_espacio = 0
        self._arrastre = None
        self._entrantes = queue.Queue()
        self._por_pegar = False
        self._aviso_bandeja = False

        self.motor = motor.Motor(self.config["opciones"], preguntar=self._preguntar_desde_hilo)
        self.motor.al_terminar = self._al_terminar_cola

        root.title(NOMBRE)
        root.minsize(560, 10)
        self._estilos()
        _TEMA["oscuro"], _TEMA["fondo"] = self.oscuro, self.fondo
        self._construir()
        self._icono()
        root.protocol("WM_DELETE_WINDOW", self.cerrar)
        root.bind("<Unmap>", self._al_minimizar)

        self.bandeja = Bandeja(NOMBRE)
        self.bandeja.reemplazar = self.config.get("reemplazar_pegar", True)
        self.gancho = sistema.GanchoPegar(lambda r, d, c: self._entrantes.put(("pegar", (r, d, c))))
        self.gancho.activo = self.config.get("reemplazar_pegar", True)
        self.gancho.iniciar()
        if "--bandeja" in argumentos and self.bandeja.disponible:
            root.withdraw()
        argumentos = [a for a in argumentos if a != "--bandeja"]
        # empieza pequeña, como la ventana de copiar de Windows
        self._compacta = not self.config.get("compacta", True)
        self.compacta(not self._compacta)

        sistema.escuchar(lambda args: self._entrantes.put(("args", args)))
        self.root.after(250, self._refrescar)
        self.root.after(300, self._colorear_banner)
        self.root.after(400, lambda: self._al_abrir(argumentos))

    # ------------------------------------------------------------------ aspecto
    def _tema_oscuro(self):
        tema = self.config.get("tema", "auto")
        if tema == "auto":
            return sistema.windows_en_oscuro()
        return tema == "oscuro"

    def _estilos(self):
        s = ttk.Style()
        self.oscuro = self._tema_oscuro()
        self.c = TEMA_OSCURO if self.oscuro else TEMA_CLARO
        try:
            import sv_ttk            # aspecto de Windows 11
            sv_ttk.set_theme("dark" if self.oscuro else "light")
        except Exception:
            if "vista" in s.theme_names():
                s.theme_use("vista")
            elif "clam" in s.theme_names():
                s.theme_use("clam")
        from tkinter import font
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        sistema.cargar_fuentes(os.path.join(base, "fuentes"))
        familias = set(font.families())
        if "Nunito" in familias:
            familia = titulo = "Nunito"          # letra elegida por el usuario
        elif "Segoe UI Variable Text" in familias:
            familia, titulo = "Segoe UI Variable Text", "Segoe UI Variable Display"
        elif sistema.ES_WINDOWS:
            familia = titulo = "Segoe UI"
        else:
            familia = titulo = os.environ.get("FLASH_COPIA_FUENTE", "DejaVu Sans")
        self.familia = familia
        self.familia_titulo = titulo
        for nombre in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "SunValleyBodyFont",
                       "SunValleyCaptionFont", "SunValleyBodyStrongFont"):
            try:
                font.nametofont(nombre).configure(family=familia, size=10)
            except tk.TclError:
                pass
        self._iconos = {}
        self._configurar_estilos()

    def _configurar_estilos(self):
        s = ttk.Style()
        familia, titulo = self.familia, self.familia_titulo
        fondo = s.lookup("TFrame", "background") or self.c["fondo"]
        self.fondo = fondo
        self.root.configure(bg=fondo)
        suave = self.c["suave"]
        s.configure("Treeview", rowheight=30)
        s.configure("Titulo.TLabel", font=(titulo, 15, "bold"))
        s.configure("Porcentaje.TLabel", font=(titulo, 11), foreground=suave)
        s.configure("Grande.TLabel", font=(familia, 11))
        s.configure("Pregunta.TLabel", font=(familia, 11))
        s.configure("Cabecera.TLabel", font=(familia, 10, "bold"))
        s.configure("Suave.TLabel", foreground=suave)
        s.configure("Dato.TLabel", foreground=suave)
        s.configure("Valor.TLabel", font=(familia, 10))
        s.configure("Total.Horizontal.TProgressbar", thickness=8)
        s.configure("Actual.Horizontal.TProgressbar", thickness=4)

    def icono(self, nombre, color=None, tam=16):
        """Iconos Fluent (Microsoft, MIT) pintados del color del tema."""
        color = color or self.c["texto"]
        clave = (nombre, color, tam)
        if clave in self._iconos:
            return self._iconos[clave]
        img = None
        try:
            from PIL import Image
            import base64
            import io
            base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
            ruta = os.path.join(base, "iconos", nombre + ".png")
            escala = max(1.0, self.root.winfo_fpixels("1i") / 96.0)
            lado = int(round(tam * escala))
            mascara = Image.open(ruta).convert("RGBA").split()[3].resize((lado, lado), Image.LANCZOS)
            pintado = Image.new("RGBA", (lado, lado), color)
            pintado.putalpha(mascara)
            b = io.BytesIO()
            pintado.save(b, "PNG")
            img = tk.PhotoImage(data=base64.b64encode(b.getvalue()).decode("ascii"))
        except Exception:
            img = None
        self._iconos[clave] = img
        return img

    def _boton(self, padre, texto, icono=None, comando=None, estilo="TButton", pista=None, color=None, **kw):
        img = self.icono(icono, color) if icono else None
        b = ttk.Button(padre, text=texto, command=comando, style=estilo,
                       image=img if img else "", compound="left" if (img and texto) else ("image" if img else "none"),
                       **kw)
        if img and texto:
            b.configure(text=" " + texto)
        if pista:
            Pista(b, pista)
        return b

    def _icono(self):
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        ico = os.path.join(base, "icono.ico")
        png = os.path.join(base, "icono.png")
        try:
            if sistema.ES_WINDOWS and os.path.exists(ico):
                self.root.iconbitmap(default=ico)
            elif os.path.exists(png):
                self._img_icono = tk.PhotoImage(file=png)
                self.root.iconphoto(True, self._img_icono)
        except tk.TclError:
            pass

    def _construir(self):
        r = self.root
        c = self.c

        # ============ parte de arriba: como la ventanita de copia de Windows
        self.arriba = ttk.Frame(r, padding=(20, 16, 20, 10))
        self.arriba.pack(side="top", fill="x")

        cab = ttk.Frame(self.arriba)
        cab.pack(fill="x")
        izq = ttk.Frame(cab)
        izq.pack(side="left", fill="x", expand=True)
        self.lbl_titulo = ttk.Label(izq, text="Listo para copiar", style="Titulo.TLabel")
        self.lbl_titulo.pack(anchor="w")
        self.lbl_porcentaje = ttk.Label(izq, text="Copia en el Explorador y pega con Ctrl+V, o arrastra archivos aquí.",
                                        style="Porcentaje.TLabel")
        self.lbl_porcentaje.pack(anchor="w", pady=(2, 0))
        der = ttk.Frame(cab)
        der.pack(side="right", anchor="n")
        self._boton(der, "", "add", self.añadir_archivos, "Toolbutton", "Añadir archivos").pack(side="left")
        self._boton(der, "", "folder_add", self.añadir_carpeta, "Toolbutton", "Añadir una carpeta").pack(side="left")
        self._boton(der, "", "clipboard_paste", self.pegar, "Toolbutton", "Pegar lo copiado (Ctrl+V)").pack(side="left")
        self._boton(der, "", "settings", lambda: Opciones(self), "Toolbutton", "Opciones").pack(side="left")

        # barra total + gráfica de velocidad
        self.bar_total = ttk.Progressbar(self.arriba, maximum=1000, style="Total.Horizontal.TProgressbar")
        self.bar_total.pack(fill="x", pady=(12, 0))
        self.grafica = tk.Canvas(self.arriba, height=74, highlightthickness=1, borderwidth=0,
                                 bg=c["grafica_fondo"], highlightbackground=c["borde"])
        self.grafica.pack(fill="x", pady=(10, 0))
        self.grafica.bind("<Configure>", lambda _e: self._pintar_grafica())
        self._historial = []

        datos = ttk.Frame(self.arriba)
        datos.pack(fill="x", pady=(10, 0))
        datos.columnconfigure(1, weight=1)
        self.lbl_nombre = self._dato(datos, 0, "Nombre:")
        self.lbl_desde = self._dato(datos, 1, "Desde:")
        self.lbl_ruta = self._dato(datos, 2, "Hacia:")
        self.lbl_tiempo = self._dato(datos, 3, "Tiempo restante:")
        self.lbl_stats = self._dato(datos, 4, "Elementos restantes:")
        self.bar_actual = ttk.Progressbar(self.arriba, maximum=1000, style="Actual.Horizontal.TProgressbar")
        self.bar_actual.pack(fill="x", pady=(8, 0))

        # botones
        ctrl = ttk.Frame(self.arriba)
        ctrl.pack(fill="x", pady=(14, 0))
        self.btn_pausa = self._boton(ctrl, "Pausar", "pause", self.pausa, "Accent.TButton", color="#ffffff" if not self.oscuro else "#000000", width=11)
        self.btn_pausa.pack(side="left")
        self._boton(ctrl, "Saltar", "next", self.motor.saltar, pista="Saltar el archivo que se está copiando").pack(side="left", padx=(6, 0))
        self._boton(ctrl, "Cancelar", "dismiss", self.cancelar, pista="Cancelar todo lo que falta").pack(side="left", padx=(6, 0))
        self.var_forzar = tk.BooleanVar(value=bool(self.motor.opciones.get("forzar")))
        forzar = ttk.Checkbutton(ctrl, text="Forzar copia", variable=self.var_forzar, style="Switch.TCheckbutton",
                                 command=self._cambio_forzar)
        forzar.pack(side="left", padx=(18, 0))
        Pista(forzar, "Copia lo que quepa aunque no haya espacio para todo, reintenta archivos bloqueados "
                      "y sigue aunque haya errores.")
        self._boton(ctrl, "", "warning" if False else "flash", self._explicar_forzar, "Toolbutton",
                    "¿Qué hace «Forzar copia»?", color=c["acento"]).pack(side="left")
        self.btn_lista = self._boton(ctrl, "Más detalles", "chevron_down", lambda: self.compacta(not self._compacta),
                                     "Toolbutton")
        self.btn_lista.pack(side="right")
        self._compacta = False

        # ============ aviso de espacio (InfoBar)
        self.banner = tk.Frame(r, bg=c["aviso_fondo"], highlightbackground=c["aviso_borde"], highlightthickness=1)
        fila_b = tk.Frame(self.banner, bg=c["aviso_fondo"])
        fila_b.pack(fill="x", padx=12, pady=(10, 4))
        img = self.icono("warning", c["aviso_icono"], 18)
        tk.Label(fila_b, image=img, bg=c["aviso_fondo"]).pack(side="left", anchor="n", padx=(0, 8)) if img else None
        self.banner_txt = tk.Label(fila_b, text="", bg=c["aviso_fondo"], fg=c["aviso_texto"], justify="left",
                                   anchor="w", font=(self.familia, 10))
        self.banner_txt.pack(side="left", fill="x", expand=True)
        bot = tk.Frame(self.banner, bg=c["aviso_fondo"])
        bot.pack(fill="x", padx=(38, 12), pady=(2, 10))
        self._boton(bot, "Copiar lo que quepa", "flash", self._quepa).pack(side="left")
        self._boton(bot, "Pequeños primero", "arrow_sort", lambda: self.motor.ordenar("pequenos")).pack(side="left", padx=(6, 0))
        self._boton(bot, "Lo que falta, a otro disco…", "folder_arrow_right", self._otro_destino_faltante).pack(side="left", padx=(6, 0))
        self._boton(bot, "Ya liberé espacio", "arrow_clockwise", self._ya_libere).pack(side="left", padx=(6, 0))
        self._partes_banner = (self.banner, fila_b, self.banner_txt, bot)

        # ============ detalles: cola y registro (se ven al agrandar)
        self.abajo = ttk.Frame(r, padding=(20, 4, 20, 14))
        self.aviso_analisis = ttk.Label(self.abajo, text="", style="Suave.TLabel")
        self.notebook = ttk.Notebook(self.abajo)
        cola = ttk.Frame(self.notebook, padding=(0, 8, 0, 0))
        reg = ttk.Frame(self.notebook, padding=(0, 8, 0, 0))
        self.notebook.add(cola, text="Cola")
        self.notebook.add(reg, text="Registro")
        self.pestaña_registro = reg
        self._construir_cola(cola)
        self._construir_registro(reg)
        pie = ttk.Frame(self.abajo)
        pie.pack(side="bottom", fill="x", pady=(10, 0))
        self.aviso_analisis.pack(anchor="w")
        self.notebook.pack(fill="both", expand=True)
        ttk.Label(pie, text="Si el archivo ya existe:").pack(side="left", padx=(0, 6))
        self.var_existe = tk.StringVar(value=texto_de(SI_EXISTE, self.motor.opciones["si_existe"]))
        cb2 = ttk.Combobox(pie, textvariable=self.var_existe, values=[t for _, t in SI_EXISTE], state="readonly", width=26)
        cb2.pack(side="left")
        cb2.bind("<<ComboboxSelected>>", lambda _e: self._cambio_existe())
        self.var_terminar = tk.StringVar(value=texto_de(AL_TERMINAR, self.config.get("al_terminar", "nada")))
        cb = ttk.Combobox(pie, textvariable=self.var_terminar, values=[t for _, t in AL_TERMINAR], state="readonly", width=18)
        cb.pack(side="right")
        cb.bind("<<ComboboxSelected>>", lambda _e: self._cambio_terminar())
        ttk.Label(pie, text="Al terminar:").pack(side="right", padx=(18, 6))

        r.bind("<Control-v>", lambda _e: self.pegar())
        r.bind("<Control-V>", lambda _e: self.pegar())
        r.bind("<Configure>", self._al_cambiar_tamano, add=True)

        if TkinterDnD is not None:
            try:
                r.drop_target_register(DND_FILES)
                r.dnd_bind("<<Drop>>", self._soltar)
            except Exception:
                pass

    def _dato(self, padre, fila, texto):
        ttk.Label(padre, text=texto, style="Dato.TLabel").grid(row=fila, column=0, sticky="w", padx=(0, 12), pady=1)
        valor = ttk.Label(padre, text="—", style="Valor.TLabel")
        valor.grid(row=fila, column=1, sticky="w", pady=1)
        return valor

    def _construir_cola(self, f):
        c = self.c
        herr = ttk.Frame(f)
        herr.pack(fill="x", pady=(0, 6))
        for texto, icono, accion, pista in (("", "arrow_upload", "arriba", "Copiar primero (al principio)"),
                                            ("", "arrow_up", "subir", "Subir (Ctrl+↑)"),
                                            ("", "arrow_down", "bajar", "Bajar (Ctrl+↓)"),
                                            ("", "arrow_download", "abajo", "Dejar para el final")):
            self._boton(herr, texto, icono, lambda a=accion: self._reordenar(a), "Toolbutton", pista).pack(side="left")
        ordenar = ttk.Menubutton(herr, text=" Ordenar", style="Toolbutton",
                                 image=self.icono("arrow_sort") or "", compound="left")
        menu = tk.Menu(ordenar, tearoff=False)
        for texto, clave in (("Por nombre", "nombre"), ("Por carpeta", "carpeta"), ("Por tipo de archivo", "tipo"),
                             ("Pequeños primero (caben más)", "pequenos"), ("Grandes primero", "grandes")):
            menu.add_command(label=texto, command=lambda k=clave: self.motor.ordenar(k))
        ordenar["menu"] = menu
        ordenar.pack(side="left", padx=(6, 0))
        self._boton(herr, "Quitar", "delete", self._quitar, "Toolbutton", "Quitar de la cola (Supr)").pack(side="left", padx=(6, 0))
        self._boton(herr, "Limpiar terminados", "broom", self.motor.quitar_terminados, "Toolbutton").pack(side="right")
        self._boton(herr, "Reintentar fallidos", "arrow_clockwise", lambda: self.motor.reintentar(), "Toolbutton").pack(side="right")
        self._boton(herr, "Cambiar destino", "folder_arrow_right", self._cambiar_destino, "Toolbutton").pack(side="right")

        marco = ttk.Frame(f)
        marco.pack(fill="both", expand=True)
        columnas = ("nombre", "tamano", "estado", "desde", "hacia")
        t = ttk.Treeview(marco, columns=columnas, show="headings", selectmode="extended")
        for col, texto, ancho, est in (("nombre", "Archivo", 250, True), ("tamano", "Tamaño", 90, False),
                                       ("estado", "Estado", 220, True), ("desde", "Desde", 210, True),
                                       ("hacia", "Hacia", 210, True)):
            t.heading(col, text=texto, anchor="w")
            t.column(col, width=ancho, stretch=est, anchor="e" if col == "tamano" else "w")
        for estado, color in c["estados"].items():
            t.tag_configure(estado, foreground=color)
        t.tag_configure(COPIANDO, background=c["fila_copiando"])
        sb = ttk.Scrollbar(marco, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=sb.set)
        t.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tabla = t

        self.vacio = ttk.Label(t, text="Arrastra aquí archivos o carpetas, o usa los botones de arriba.\n"
                                       "También puedes copiar en el Explorador (Ctrl+C) y pegar aquí con Ctrl+V.",
                               style="Suave.TLabel", justify="center")

        t.bind("<Delete>", lambda _e: self._quitar())
        t.bind("<Control-Up>", lambda _e: (self._reordenar("subir"), "break")[1])
        t.bind("<Control-Down>", lambda _e: (self._reordenar("bajar"), "break")[1])
        t.bind("<Button-3>", self._menu_contextual)
        t.bind("<Double-1>", lambda _e: self._abrir_destino())
        t.bind("<ButtonPress-1>", self._arrastre_inicio, add=True)
        t.bind("<B1-Motion>", self._arrastre_mueve, add=True)
        t.bind("<ButtonRelease-1>", self._arrastre_fin, add=True)

        self.menu_fila = tk.Menu(t, tearoff=False)
        self.menu_fila.add_command(label="Copiar primero", command=lambda: self._reordenar("arriba"))
        self.menu_fila.add_command(label="Dejar para el final", command=lambda: self._reordenar("abajo"))
        self.menu_fila.add_separator()
        self.menu_fila.add_command(label="Reintentar", command=lambda: self.motor.reintentar(set(self._ids())))
        self.menu_fila.add_command(label="Cambiar destino…", command=self._cambiar_destino)
        self.menu_fila.add_command(label="Quitar de la cola", command=self._quitar)
        self.menu_fila.add_separator()
        self.menu_fila.add_command(label="Abrir carpeta de destino", command=self._abrir_destino)
        self.menu_fila.add_command(label="Abrir carpeta de origen", command=lambda: self._abrir_destino(origen=True))

    def _construir_registro(self, f):
        c = self.c
        b = ttk.Frame(f)
        b.pack(fill="x", pady=(0, 6))
        self._boton(b, "Guardar registro…", "document_copy", self._guardar_registro, "Toolbutton").pack(side="left")
        self._boton(b, "Abrir carpeta de registros", "folder_open",
                    lambda: sistema.abrir_carpeta(self._carpeta_registros()), "Toolbutton").pack(side="left", padx=(6, 0))
        self.solo_errores = tk.BooleanVar(value=False)
        ttk.Checkbutton(b, text="Ver solo errores y avisos", variable=self.solo_errores, style="Switch.TCheckbutton",
                        command=self._repintar_registro).pack(side="left", padx=(16, 0))
        marco = ttk.Frame(f)
        marco.pack(fill="both", expand=True)
        mono = "Cascadia Mono" if sistema.ES_WINDOWS else "DejaVu Sans Mono"
        txt = tk.Text(marco, wrap="word", height=10, relief="flat", borderwidth=0, font=(mono, 9),
                      padx=10, pady=8, bg=c["campo"], fg=c["texto"], insertbackground=c["texto"],
                      highlightthickness=1, highlightbackground=c["borde"])
        sb = ttk.Scrollbar(marco, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=sb.set, state="disabled")
        txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        e = c["estados"]
        txt.tag_configure("error", foreground=e[ERROR])
        txt.tag_configure("aviso", foreground=e[SIN_ESPACIO])
        txt.tag_configure("ok", foreground=e[HECHO])
        txt.tag_configure("fin", foreground=e[HECHO], font=(mono, 9, "bold"))
        txt.tag_configure("hora", foreground=c["suave"])
        self.texto_registro = txt
        self._colores_texto = (txt,)

    # ------------------------------------------------------------------ añadir
    def añadir_archivos(self):
        rutas = filedialog.askopenfilenames(parent=self.root, title="Elige los archivos que quieres copiar")
        if rutas:
            self.nueva_tarea([os.path.normpath(r) for r in rutas])

    def añadir_carpeta(self):
        d = filedialog.askdirectory(parent=self.root, title="Elige la carpeta que quieres copiar")
        if d:
            self.nueva_tarea([os.path.normpath(d)])

    def pegar(self):
        rutas, cortar = sistema.archivos_del_portapapeles()
        if not rutas:
            messagebox.showinfo(NOMBRE, "No hay archivos copiados.\n\nEn el Explorador selecciona archivos o "
                                        "carpetas, pulsa Ctrl+C (o Ctrl+X para mover) y vuelve aquí.",
                                parent=self.root)
            return
        self.nueva_tarea(rutas, cortar)

    def _soltar(self, evento):
        rutas = [os.path.normpath(r) for r in self.root.tk.splitlist(evento.data)]
        if rutas:
            self.root.after(10, lambda: self.nueva_tarea(rutas))

    def nueva_tarea(self, rutas, mover=False):
        r = NuevaTarea(self, rutas, mover).mostrar()
        if r:
            destino, mover = r
            self.config["ultimo_destino"] = destino
            self.guardar_config()
            self.agregar(rutas, destino, mover)

    def agregar(self, rutas, destino, mover=False):
        if self.motor.actual is None and not any(e.estado == PENDIENTE for e in self.motor.elementos):
            self._historial = []
        self._analizando += 1
        self.aviso_analisis.config(text="Revisando archivos…")

        def avisar(n):
            self._contados = n

        def trabajo():
            try:
                self.motor.agregar(rutas, destino, mover, avisar)
            finally:
                self._analizando -= 1
                self._muestras.clear()
        self._contados = 0
        threading.Thread(target=trabajo, daemon=True).start()

    def procesar_args(self, args):
        self._al_frente()
        if not args:
            return
        if args[0] == "--pegar" and len(args) > 1:
            destino = args[1].strip('"')
            rutas, cortar = sistema.archivos_del_portapapeles()
            if not rutas:
                messagebox.showinfo(NOMBRE, "No hay archivos copiados. Primero selecciónalos en el Explorador "
                                            "y pulsa Ctrl+C (o Ctrl+X para mover).", parent=self.root)
                return
            self.pegado_explorador(rutas, destino, cortar)
        elif args[0] in ("--copiar-a", "--mover-a"):
            rutas = [a for a in args[1:] if os.path.exists(a)]
            if rutas:
                self.nueva_tarea(rutas, args[0] == "--mover-a")
        else:
            rutas = [a for a in args if os.path.exists(a)]
            if rutas:
                self.nueva_tarea(rutas)

    def pegado_explorador(self, rutas, destino, cortar):
        """Pegado desde el Explorador: ventana pequeña, como un copiador clásico."""
        if not self.root.winfo_viewable():
            self._por_pegar = True
            self.compacta(True)
        self._al_frente()
        self.agregar(rutas, destino, cortar)

    def compacta(self, si):
        """Ventana pequeña (como la de copiar de Windows) o grande con la cola."""
        if si == self._compacta:
            return
        self._compacta = si
        self.config["compacta"] = si
        if si:
            try:
                if self.root.state() == "zoomed":
                    self.root.state("normal")
            except tk.TclError:
                pass
            self.abajo.pack_forget()
            self.root.minsize(560, 10)
            self.btn_lista.configure(text=" Más detalles", image=self.icono("chevron_down") or "")
            self.root.after(20, self._ajustar_compacta)
        else:
            self.abajo.pack(side="top", fill="both", expand=True)
            self.root.minsize(820, 560)
            self.btn_lista.configure(text=" Menos detalles", image=self.icono("chevron_up") or "")
            try:
                if self.root.state() != "zoomed":
                    self.root.geometry(self.config.get("geometria_grande", "1060x760"))
            except tk.TclError:
                pass
            self._ultimo_espacio = 0

    def _ajustar_compacta(self):
        if self._compacta:
            self.root.update_idletasks()
            escala = max(1.0, self.root.winfo_fpixels("1i") / 96.0)
            ancho = max(int(660 * escala), self.root.winfo_reqwidth())
            self.root.geometry("%dx%d" % (ancho, self.root.winfo_reqheight()))

    def _al_cambiar_tamano(self, ev):
        if ev.widget is not self.root:
            return
        try:
            estado = self.root.state()
        except tk.TclError:
            return
        if estado == "zoomed" and self._compacta:
            self.compacta(False)            # al maximizar se ve todo
        elif estado == "normal" and not self._compacta:
            self.config["geometria_grande"] = self.root.geometry()

    def _colorear_banner(self):
        # el tema puede repintar los colores después de crear la ventana: se vuelven a poner
        c = self.c
        self._configurar_estilos()
        for w in self._partes_banner:
            w.configure(bg=c["aviso_fondo"])
        self.banner.configure(highlightbackground=c["aviso_borde"], highlightcolor=c["aviso_borde"])
        self.banner_txt.configure(fg=c["aviso_texto"])
        self.grafica.configure(bg=c["grafica_fondo"], highlightbackground=c["borde"])
        self.texto_registro.configure(bg=c["campo"], fg=c["texto"])
        aplicar_barra(self.root)

    def _al_minimizar(self, ev):
        if ev.widget is self.root and self.bandeja.disponible and self.config.get("bandeja", True):
            self.root.after(10, self._quizas_esconder)

    def _quizas_esconder(self):
        try:
            if self.root.state() == "iconic":
                self.esconder()
        except tk.TclError:
            pass

    def esconder(self):
        self.root.withdraw()
        if not self._aviso_bandeja:
            self._aviso_bandeja = True
            self.bandeja.avisar(NOMBRE, "Flash Copia sigue aquí, junto al reloj. Haz doble clic en el icono para verlo.")

    def mostrar(self):
        self._por_pegar = False
        self._al_frente()

    def _al_frente(self):
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(300, lambda: self.root.attributes("-topmost", False))
            self.root.focus_force()
        except tk.TclError:
            pass

    def _al_abrir(self, argumentos):
        if os.path.exists(ruta_cola()):
            try:
                with open(ruta_cola(), encoding="utf-8") as f:
                    datos = json.load(f)
                n = len(datos.get("elementos", []))
                tam = sum(d.get("tamano", 0) for d in datos.get("elementos", []))
            except (OSError, ValueError):
                n = 0
            if n:
                v, _ = Dialogo(self.root, NOMBRE,
                               "La última vez quedó una copia sin terminar: %d archivo(s), %s.\n¿La continúo?"
                               % (n, formato_tamano(tam)),
                               [("Continuar", "si"), ("Ponerla en pausa", "pausa"), ("Descartarla", "no")],
                               por_defecto="si").mostrar()
                if v in ("si", "pausa"):
                    if v == "pausa":
                        self.motor.pausar()
                    self.motor.cargar(ruta_cola())
                    self.motor.log("info", "Se recuperó la cola anterior (%d archivos)." % n)
            try:
                os.remove(ruta_cola())
            except OSError:
                pass
        if argumentos:
            self.procesar_args(argumentos)

    # ------------------------------------------------------------------ cola
    def _ids(self):
        return [int(i) for i in self.tabla.selection()]

    def _reordenar(self, donde):
        ids = self._ids()
        if ids:
            self.motor.reordenar(ids, donde)

    def _quitar(self):
        ids = self._ids()
        if ids:
            self.motor.quitar(ids)

    def _cambiar_destino(self):
        ids = self._ids()
        texto = "los archivos elegidos" if ids else "todo lo que falta por copiar"
        d = filedialog.askdirectory(parent=self.root, title="¿A dónde mando %s?" % texto)
        if d:
            self.motor.cambiar_destino(ids or None, os.path.normpath(d))

    def _elemento(self, id_):
        with self.motor.lock:
            for e in self.motor.elementos:
                if e.id == id_:
                    return e
        return None

    def _abrir_destino(self, origen=False):
        ids = self._ids()
        if not ids:
            return
        e = self._elemento(ids[0])
        if not e:
            return
        ruta = e.origen if origen else e.destino
        carpeta = ruta if e.es_dir else os.path.dirname(ruta)
        if os.path.isdir(carpeta):
            sistema.abrir_carpeta(carpeta, ruta if os.path.isfile(ruta) else None)

    def _menu_contextual(self, ev):
        fila = self.tabla.identify_row(ev.y)
        if fila and fila not in self.tabla.selection():
            self.tabla.selection_set(fila)
        if self.tabla.selection():
            self.menu_fila.tk_popup(ev.x_root, ev.y_root)

    def _arrastre_inicio(self, ev):
        fila = self.tabla.identify_row(ev.y)
        self._arrastre = {"y": ev.y, "activo": False} if fila else None

    def _arrastre_mueve(self, ev):
        if not self._arrastre:
            return
        if abs(ev.y - self._arrastre["y"]) > 8:
            self._arrastre["activo"] = True
            self.tabla.configure(cursor="sb_v_double_arrow")

    def _arrastre_fin(self, ev):
        a, self._arrastre = self._arrastre, None
        self.tabla.configure(cursor="")
        if not a or not a["activo"]:
            return
        ids = self._ids()
        fila = self.tabla.identify_row(ev.y)
        if not ids or (fila and int(fila) in ids):
            return
        if fila:
            caja = self.tabla.bbox(fila)
            if caja and ev.y > caja[1] + caja[3] / 2:
                siguiente = self.tabla.next(fila)
                fila = siguiente or None
        self.motor.colocar(ids, int(fila) if fila else None)

    # ------------------------------------------------------------------ controles
    def pausa(self):
        if self.motor.pausado:
            self.motor.reanudar()
        else:
            self.motor.pausar()
        self._muestras.clear()

    def cancelar(self):
        c, _, _ = self.motor.contar()
        if not (c[PENDIENTE] or c[COPIANDO] or c[SIN_ESPACIO]):
            return
        if messagebox.askyesno(NOMBRE, "¿Cancelar todo lo que falta por copiar?", parent=self.root):
            self.motor.cancelar()

    def _cambio_forzar(self):
        self.motor.opciones["forzar"] = self.var_forzar.get()
        self.motor.log("info", "Forzar copia: %s" % ("activado" if self.var_forzar.get() else "desactivado"))
        if self.var_forzar.get():
            self.motor.reintentar({e.id for e in self.motor.elementos if e.estado == ERROR})
        self.guardar_config()

    def _cambio_existe(self):
        self.motor.opciones["si_existe"] = clave_de(SI_EXISTE, self.var_existe.get())
        self.motor.recordar.pop("existe", None)
        self.guardar_config()

    def _cambio_terminar(self):
        self.config["al_terminar"] = clave_de(AL_TERMINAR, self.var_terminar.get())
        self.guardar_config()

    def sincronizar_controles(self):
        self.var_forzar.set(bool(self.motor.opciones.get("forzar")))
        self.var_existe.set(texto_de(SI_EXISTE, self.motor.opciones["si_existe"]))

    def _explicar_forzar(self):
        Dialogo(self.root, "Forzar copia",
                "Con «Forzar copia» activado, Flash Copia no se detiene por nada:\n\n"
                "• Si en el destino no cabe todo, copia lo que quepa y deja el resto «esperando espacio». "
                "En cuanto liberes espacio (o conectes otro disco y elijas «Lo que falta, a otro disco»), sigue solo.\n"
                "• Reemplaza archivos de solo lectura, ocultos o de sistema.\n"
                "• Si un archivo está en uso o el disco falla, lo reintenta varias veces y, si no puede, "
                "lo salta y lo apunta en el Registro para que lo reintentes después.\n"
                "• Si la copia se corta (se apagó el PC, se desconectó la memoria), al volver continúa "
                "desde donde iba.",
                [("Entendido", "ok")], icono="pregunta", por_defecto="ok").mostrar()

    def _quepa(self):
        self.motor.recordar["espacio"] = "seguir"
        self.motor.log("info", "Se copiará lo que quepa; el resto esperará espacio.")
        self.motor.reintentar({e.id for e in self.motor.elementos if e.estado == SIN_ESPACIO})

    def _ya_libere(self):
        n = self.motor.reintentar({e.id for e in self.motor.elementos if e.estado == SIN_ESPACIO})
        if not n:
            self.motor._despertar.set()

    def _otro_destino_faltante(self):
        d = filedialog.askdirectory(parent=self.root, title="¿En qué carpeta o disco pongo lo que falta?")
        if not d:
            return
        faltan = {u for u, _, _ in self.motor.faltantes()}
        with self.motor.lock:
            ids = [e.id for e in self.motor.elementos if e.estado in (PENDIENTE, SIN_ESPACIO)
                   and (not faltan or motor.unidad_de(os.path.dirname(e.destino)) in faltan)]
        self.motor.cambiar_destino(ids, os.path.normpath(d))

    # ------------------------------------------------------------------ preguntas del motor
    def _preguntar_desde_hilo(self, tipo, datos):
        if self._cerrando:
            return {"existe": "omitir", "error": "omitir", "espacio": "cancelar"}[tipo]
        listo = threading.Event()
        caja = {}
        self._preguntas.put((tipo, datos, listo, caja))
        while not listo.wait(0.5):
            if self._cerrando:
                return {"existe": ("omitir", False), "error": "omitir", "espacio": "cancelar"}[tipo]
        return caja["r"]

    def _atender_pregunta(self, tipo, datos):
        self._al_frente()
        self.root.bell()
        e = datos["elemento"]
        nombre = os.path.basename(e.origen)
        if tipo == "existe":
            so, sd = datos["origen"], datos["destino"]
            fecha = lambda t: time.strftime("%d/%m/%Y %H:%M", time.localtime(t))
            v, todos = Dialogo(
                self.root, "Ya existe",
                "Ya hay un archivo llamado «%s» en\n%s" % (nombre, os.path.dirname(e.destino)),
                [("Reemplazar", "reemplazar"), ("Si es más nuevo", "si_es_nuevo"),
                 ("Guardar los dos", "renombrar"), ("Omitir", "omitir"), ("Cancelar todo", "cancelar")],
                detalle=[("", "Tamaño", "Modificado"),
                         ("El que copio", formato_tamano(so.st_size), fecha(so.st_mtime)),
                         ("El que ya está", formato_tamano(sd.st_size), fecha(sd.st_mtime))],
                casilla="Hacer lo mismo con los demás", por_defecto="reemplazar").mostrar()
            if v == "cancelar":
                self.motor.cancelar()
            return (v, todos and v != "cancelar")
        if tipo == "error":
            v, _ = Dialogo(
                self.root, "No se pudo copiar",
                "No se pudo copiar «%s».\n\n%s" % (nombre, datos["mensaje"]),
                [("Reintentar", "reintentar"), ("Omitir", "omitir"), ("Omitir todos los errores", "omitir_todos"),
                 ("Cancelar todo", "cancelar")],
                detalle=[("Desde", e.origen), ("Hacia", e.destino)], icono="error",
                por_defecto="reintentar").mostrar()
            return v
        if tipo == "espacio":
            falta = datos["falta"] + motor.MARGEN_LIBRE - datos["libre"]
            while True:
                v, _ = Dialogo(
                    self.root, "No hay espacio",
                    "«%s» (%s) no cabe en %s.\nHay %s libres; faltan %s.\n\n"
                    "Puedes liberar espacio y reintentar, seguir copiando lo que quepa (el resto queda "
                    "esperando) o mandar lo que falta a otro disco."
                    % (nombre, formato_tamano(e.tamano), datos["unidad"], formato_tamano(datos["libre"]),
                       formato_tamano(falta)),
                    [("Ya liberé espacio", "reintentar"), ("Seguir con lo que quepa", "seguir"),
                     ("Otro destino…", "destino"), ("Omitir este", "omitir"), ("Cancelar todo", "cancelar")],
                    icono="aviso", por_defecto="seguir").mostrar()
                if v != "destino":
                    return v
                d = filedialog.askdirectory(parent=self.root, title="¿En qué carpeta o disco pongo lo que falta?")
                if d:
                    return ("destino", os.path.normpath(d))

    # ------------------------------------------------------------------ refresco
    def _al_terminar_cola(self):
        self._termino = True

    def _refrescar(self):
        try:
            self._refrescar_todo()
        except tk.TclError:
            return
        except Exception as ex:   # que un fallo de pintura nunca congele el programa
            self.motor.log("error", "Fallo de la ventana: %s" % ex)
        if not self._cerrando:
            self.root.after(250, self._refrescar)
        self.root.after(300, self._colorear_banner)

    def _refrescar_todo(self):
        while True:
            try:
                tipo, datos = self._entrantes.get_nowait()
            except queue.Empty:
                break
            if tipo == "pegar":
                self.pegado_explorador(*datos)
            else:
                self.procesar_args(datos)
        while True:
            try:
                orden = self.bandeja.ordenes.get_nowait()
            except queue.Empty:
                break
            if orden == "mostrar":
                self.mostrar()
            elif orden == "pausa":
                self.pausa()
            elif orden == "opciones":
                self.mostrar()
                Opciones(self)
            elif orden == "reemplazar":
                v = not self.config.get("reemplazar_pegar", True)
                self.config["reemplazar_pegar"] = v
                self.aplicar_reemplazo()
                self.guardar_config()
            elif orden == "salir":
                self.salir()
                return
        self._pintar_tabla()
        self._pintar_progreso()
        self._pintar_registro()

        ahora = time.monotonic()
        if ahora - self._ultimo_espacio > 1.5:
            self._ultimo_espacio = ahora
            self._pintar_banner()

        if self._analizando:
            self.aviso_analisis.config(text="Revisando archivos… %s" % (getattr(self, "_contados", 0) or ""))
        else:
            self.aviso_analisis.config(text="")

        if self._termino:
            self._termino = False
            self._cola_terminada()

        try:
            tipo, datos, listo, caja = self._preguntas.get_nowait()
        except queue.Empty:
            pass
        else:
            try:
                caja["r"] = self._atender_pregunta(tipo, datos)
            finally:
                caja.setdefault("r", "omitir")
                listo.set()

    def _fila(self, e):
        origen_dir = os.path.dirname(e.origen)
        destino_dir = e.destino if e.es_dir else os.path.dirname(e.destino)
        nombre = os.path.basename(e.origen) + ("  (carpeta)" if e.es_dir else "")
        if e.estado == COPIANDO and e.tamano:
            estado = "Copiando  %d %%" % (e.copiado * 100 // max(1, e.tamano))
            if e.mensaje:
                estado += " — " + e.mensaje
        else:
            estado = TEXTO_ESTADO[e.estado]
            if e.mensaje:
                estado = e.mensaje if e.estado == HECHO else estado + ": " + e.mensaje
        return (nombre, formato_tamano(e.tamano) if not e.es_dir or e.tamano else "", estado, origen_dir, destino_dir)

    def _pintar_tabla(self):
        t = self.tabla
        with self.motor.lock:
            lista = list(self.motor.elementos)
            orden = self.motor.orden_version
        if orden != self._orden:
            self._orden = orden
            deseados = [str(e.id) for e in lista]
            actuales = set(t.get_children())
            nuevos = set(deseados)
            borrar = [i for i in actuales if i not in nuevos]
            if borrar:
                t.delete(*borrar)
                for i in borrar:
                    self._vistas.pop(i, None)
            for e in lista:
                i = str(e.id)
                if i not in actuales:
                    t.insert("", "end", iid=i, values=self._fila(e), tags=(e.estado,))
                    self._vistas[i] = (e.version, e.copiado, e.destino)
            if list(t.get_children()) != deseados:
                for n, i in enumerate(deseados):
                    t.move(i, "", n)
        for e in lista:
            i = str(e.id)
            clave = (e.version, e.copiado >> 20 if e.estado == COPIANDO else 0, e.destino)
            if self._vistas.get(i) != clave:
                self._vistas[i] = clave
                try:
                    t.item(i, values=self._fila(e), tags=(e.estado,))
                except tk.TclError:
                    pass
        if lista:
            self.vacio.place_forget()
        else:
            self.vacio.place(relx=0.5, rely=0.45, anchor="center")

    def _pintar_progreso(self):
        c, total, hecho = self.motor.contar()
        e = self.motor.actual
        ahora = time.monotonic()
        self._muestras.append((ahora, self.motor.bytes_hechos))
        while len(self._muestras) > 2 and ahora - self._muestras[0][0] > 5:
            self._muestras.popleft()
        velocidad = 0
        if len(self._muestras) >= 2:
            (t0, b0), (t1, b1) = self._muestras[0], self._muestras[-1]
            if t1 - t0 > 0.4:
                velocidad = (b1 - b0) / (t1 - t0)

        archivos_total = sum(c[k] for k in (HECHO, COPIANDO, PENDIENTE, SIN_ESPACIO))
        restantes = c[COPIANDO] + c[PENDIENTE] + c[SIN_ESPACIO]
        pausado = self.motor.pausado
        porcentaje = (hecho * 100 / total) if total else 0
        clave_pausa = "play" if pausado else "pause"
        if getattr(self, "_icono_pausa", None) != clave_pausa:
            self._icono_pausa = clave_pausa
            self.btn_pausa.configure(text=" Continuar" if pausado else " Pausar",
                                     image=self.icono(clave_pausa, "#000000" if self.oscuro else "#ffffff") or "")

        if e is not None:
            verbo = "Moviendo" if e.mover else "Copiando"
            de = os.path.basename(os.path.dirname(e.origen)) or os.path.dirname(e.origen)
            a = os.path.basename(e.raiz.rstrip("\\/")) or e.raiz or os.path.dirname(e.destino)
            titulo = "%s %d elemento%s de %s a %s" % (verbo, restantes, "" if restantes == 1 else "s", de, a)
            self.lbl_titulo.config(text=("En pausa · " if pausado else "") + titulo)
            self.lbl_porcentaje.config(text="%d %% completado" % porcentaje)
            self.lbl_nombre.config(text=os.path.basename(e.origen))
            self.lbl_desde.config(text=os.path.dirname(e.origen))
            self.lbl_ruta.config(text=os.path.dirname(e.destino))
            self.bar_actual["value"] = (e.copiado * 1000 // e.tamano) if e.tamano else 0
        else:
            self.lbl_nombre.config(text="—")
            self.lbl_desde.config(text="—")
            self.lbl_ruta.config(text="—")
            self.bar_actual["value"] = 0
            if pausado and c[PENDIENTE]:
                self.lbl_titulo.config(text="En pausa")
                self.lbl_porcentaje.config(text="%d %% completado · pulsa «Continuar» para seguir" % porcentaje)
            elif c[SIN_ESPACIO]:
                self.lbl_titulo.config(text="Esperando espacio para %d archivo%s" % (c[SIN_ESPACIO], "" if c[SIN_ESPACIO] == 1 else "s"))
                self.lbl_porcentaje.config(text="%d %% completado · libera espacio y seguirá solo" % porcentaje)
            elif archivos_total:
                self.lbl_titulo.config(text="Copia terminada")
                extra = (" · %d con error" % c[ERROR]) if c[ERROR] else ""
                self.lbl_porcentaje.config(text="%d archivo%s copiado%s%s" % (
                    c[HECHO], "" if c[HECHO] == 1 else "s", "" if c[HECHO] == 1 else "s", extra))
            else:
                self.lbl_titulo.config(text="Listo para copiar")
                self.lbl_porcentaje.config(text="Copia en el Explorador y pega con Ctrl+V, o arrastra archivos aquí.")

        if e is not None and not pausado and velocidad > 0:
            self.lbl_tiempo.config(text="Unos %s" % formato_tiempo((total - hecho) / velocidad))
        elif e is not None and not pausado:
            self.lbl_tiempo.config(text="Calculando…")
        else:
            self.lbl_tiempo.config(text="—")

        self.bar_total["value"] = int(porcentaje * 10)
        if restantes or c[ERROR]:
            partes = ["%d (%s)" % (restantes, formato_tamano(max(0, total - hecho)))]
            if c[ERROR]:
                partes.append("%d con error" % c[ERROR])
            if c[OMITIDO]:
                partes.append("%d omitido%s" % (c[OMITIDO], "" if c[OMITIDO] == 1 else "s"))
            if c[SIN_ESPACIO]:
                partes.append("%d esperando espacio" % c[SIN_ESPACIO])
            self.lbl_stats.config(text="  ·  ".join(partes))
        else:
            self.lbl_stats.config(text="—")

        # gráfica de velocidad, como en Windows 11
        self._velocidad = velocidad if (e is not None and not pausado) else 0
        self._porcentaje = porcentaje
        if e is not None and not pausado and velocidad > 0:
            p = porcentaje / 100
            if not self._historial or p - self._historial[-1][0] > 0.002 or ahora - self._historial[-1][2] > 1:
                self._historial.append((p, velocidad, ahora))
                if len(self._historial) > 400:
                    self._historial = self._historial[::2]
        self._pintar_grafica()

        activo = e is not None or c[PENDIENTE]
        if activo:
            self.root.title("%d %% — %s%s" % (porcentaje, "En pausa — " if pausado else "", NOMBRE))
            pista = "%s — %d %%%s" % (NOMBRE, porcentaje, " (en pausa)" if pausado else "")
            if e is not None and not pausado and velocidad > 0:
                pista += "\n%s/s · quedan %s" % (formato_tamano(velocidad), formato_tiempo((total - hecho) / velocidad))
            self.bandeja.actualizar(porcentaje / 100, pista, pausado, bool(c[SIN_ESPACIO]))
        else:
            self.root.title(NOMBRE)
            if c[SIN_ESPACIO]:
                self.bandeja.actualizar(porcentaje / 100, "%s — %d archivo(s) esperan espacio" % (NOMBRE, c[SIN_ESPACIO]),
                                        False, True)
            else:
                self.bandeja.actualizar(None, NOMBRE + " — listo para copiar")

    def _pintar_grafica(self):
        g = self.grafica
        c = self.c
        w, h = g.winfo_width(), g.winfo_height()
        if w < 20:
            return
        g.delete("all")
        p = getattr(self, "_porcentaje", 0) / 100
        if p > 0:
            g.create_rectangle(0, 0, w * p, h, fill=c["grafica_progreso"], width=0)
        hist = self._historial
        if hist:
            maximo = max(v for _, v, _ in hist) * 1.25 or 1
            puntos = [(0, h)]
            for x, v, _ in hist:
                puntos.append((x * w, h - (v / maximo) * (h - 18)))
            puntos.append((hist[-1][0] * w, h))
            plano = [n for pt in puntos for n in pt]
            g.create_polygon(*plano, fill=c["grafica_area"], outline="")
            g.create_line(*[n for pt in puntos[1:-1] for n in pt], fill=c["grafica_linea"], width=2) if len(puntos) > 3 else None
            ultimo_y = puntos[-2][1]
            g.create_line(0, ultimo_y, w, ultimo_y, fill=c["grafica_linea"], dash=(2, 3))
        if getattr(self, "_velocidad", 0) > 0:
            g.create_text(w - 10, 8, anchor="ne", text="Velocidad: %s/s" % formato_tamano(self._velocidad),
                          fill=c["texto"], font=(self.familia, 9))
        elif not hist:
            g.create_text(w / 2, h / 2, text="Aquí verás la velocidad de la copia", fill=c["suave"],
                          font=(self.familia, 9))

    def _pintar_banner(self):
        faltan = self.motor.faltantes()
        if not faltan:
            if self.banner.winfo_ismapped():
                self.banner.pack_forget()
                self.root.after(50, self._ajustar_compacta)
            return
        lineas = []
        for u, necesita, libre in faltan:
            lineas.append("No cabe todo en %s: falta copiar %s y hay %s libres (faltan %s)."
                          % (u, formato_tamano(necesita), formato_tamano(libre),
                             formato_tamano(necesita + motor.MARGEN_LIBRE - libre)))
        c, _, _ = self.motor.contar()
        if c[SIN_ESPACIO]:
            lineas.append("%d archivo%s esperan espacio. Libera espacio y seguirán solos, o mándalos a otro disco."
                          % (c[SIN_ESPACIO], "" if c[SIN_ESPACIO] == 1 else "s"))
        elif not self.motor.opciones.get("forzar"):
            lineas.append("Activa «Forzar copia» o pulsa «Copiar lo que quepa» para empezar igual con lo que entre.")
        self.banner_txt.config(text="\n".join(lineas))
        if not self.banner.winfo_ismapped():
            self.banner.pack(side="top", fill="x", padx=20, pady=(0, 12), after=self.arriba)
            self.root.after(50, self._ajustar_compacta)

    def _carpeta_registros(self):
        d = os.path.join(sistema.carpeta_datos(), "registros")
        os.makedirs(d, exist_ok=True)
        return d

    def _pintar_registro(self):
        nuevos = self.motor.registro[self._log_i:]
        if not nuevos:
            return
        self._log_i += len(nuevos)
        try:
            with open(os.path.join(self._carpeta_registros(), time.strftime("%Y-%m-%d") + ".txt"),
                      "a", encoding="utf-8") as f:
                for hora, nivel, texto in nuevos:
                    f.write("%s  %-6s %s\n" % (hora, nivel.upper(), texto))
        except OSError:
            pass
        self._escribir_registro(nuevos)
        if any(n == "error" for _, n, _ in nuevos):
            self.notebook.tab(self.pestaña_registro, text="  Registro ●  ")

    def _escribir_registro(self, entradas):
        txt = self.texto_registro
        abajo = txt.yview()[1] > 0.98
        txt.configure(state="normal")
        for hora, nivel, texto in entradas:
            if self.solo_errores.get() and nivel not in ("error", "aviso"):
                continue
            txt.insert("end", hora + "  ", "hora")
            txt.insert("end", texto + "\n", nivel)
        txt.configure(state="disabled")
        if abajo:
            txt.see("end")

    def _repintar_registro(self):
        self.texto_registro.configure(state="normal")
        self.texto_registro.delete("1.0", "end")
        self.texto_registro.configure(state="disabled")
        self._escribir_registro(self.motor.registro[:self._log_i])

    def _guardar_registro(self):
        ruta = filedialog.asksaveasfilename(parent=self.root, defaultextension=".txt",
                                            initialfile="registro-flash-copia-%s.txt" % time.strftime("%Y%m%d-%H%M"),
                                            filetypes=[("Texto", "*.txt")])
        if ruta:
            with open(ruta, "w", encoding="utf-8") as f:
                for hora, nivel, texto in self.motor.registro:
                    f.write("%s  %-6s %s\n" % (hora, nivel.upper(), texto))

    def aplicar_reemplazo(self):
        self.gancho.activo = self.config.get("reemplazar_pegar", True)
        self.bandeja.reemplazar = self.gancho.activo

    def _cola_terminada(self):
        c, _, _ = self.motor.contar()
        if c[SIN_ESPACIO]:
            self.bandeja.avisar("Falta espacio", "%d archivo(s) esperan espacio libre en el destino." % c[SIN_ESPACIO])
            return          # el aviso amarillo ya explica qué hacer; no se apaga el PC
        texto = "%d archivo(s) copiados" % c[HECHO]
        if c[ERROR]:
            texto += ", %d con error (míralos en el Registro)" % c[ERROR]
        self.bandeja.avisar("Copia terminada", texto + ".")
        if self._por_pegar and not c[ERROR]:
            self._por_pegar = False
            self.root.after(2500, lambda: self.esconder() if self.bandeja.disponible and not self.motor.actual else None)
        self.root.bell()
        accion = self.config.get("al_terminar", "nada")
        if accion == "cerrar" and not (c[ERROR]):
            self.salir(preguntar=False)
        elif accion == "apagar":
            sistema.apagar()
            v, _ = Dialogo(self.root, NOMBRE, "Copia terminada. El PC se apagará en 1 minuto.",
                           [("Apagar ya", "ya"), ("No apagar", "no")], icono="aviso", por_defecto="no").mostrar()
            if v == "no":
                sistema.apagar(cancelar=True)
            else:
                self.salir(preguntar=False)
        elif accion == "suspender":
            sistema.suspender()

    # ------------------------------------------------------------------ cerrar
    def guardar_config(self):
        self.config["opciones"] = dict(self.motor.opciones)
        self.aplicar_reemplazo()
        try:
            if self.root.state() == "normal" and not self._compacta:
                self.config["geometria_grande"] = self.root.geometry()
        except tk.TclError:
            pass
        guardar_config(self.config)

    def cerrar(self):
        """La X de la ventana: con la bandeja activa, Flash Copia se esconde y sigue copiando."""
        if self.bandeja.disponible and self.config.get("bandeja", True):
            self.esconder()
        else:
            self.salir()

    def salir(self, preguntar=True):
        c, _, _ = self.motor.contar()
        quedan = c[PENDIENTE] + c[COPIANDO] + c[SIN_ESPACIO]
        if preguntar and quedan:
            self._al_frente()
            guardar = self.config.get("guardar_cola", True)
            texto = ("Todavía faltan %d archivo(s).\n\n" % quedan) + (
                "Si cierras, la cola se guarda y al volver a abrir Flash Copia podrás continuar donde ibas."
                if guardar else "Si cierras, la copia se detiene.")
            v, _ = Dialogo(self.root, NOMBRE, texto, [("Cerrar", "si"), ("Seguir copiando", "no")],
                           icono="aviso", por_defecto="no").mostrar()
            if v != "si":
                return
        self._cerrando = True
        self.guardar_config()
        self.bandeja.parar()
        self.motor.cerrar()
        if self.config.get("guardar_cola", True):
            try:
                self.motor.guardar(ruta_cola())
            except OSError:
                pass
        self.root.destroy()


def main():
    sistema.poner_ids_de_app()
    argumentos = sys.argv[1:]
    if sistema.enviar_a_abierto(argumentos):
        return
    root = TkinterDnD.Tk() if TkinterDnD is not None else tk.Tk()
    App(root, argumentos)
    root.mainloop()


if __name__ == "__main__":
    main()
