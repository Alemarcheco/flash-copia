"""Motor de copia de Flash Copia.

No tiene interfaz: trabaja en un hilo propio y la ventana solo lo consulta.
Así se puede probar solo (ver pruebas/prueba_motor.py).

Ideas principales:
- La cola es una lista plana de archivos; el orden de la lista es el orden de copia,
  y se puede cambiar mientras copia.
- Cada archivo se escribe primero como «nombre.copiando» y se renombra al terminar,
  así nunca queda un archivo a medias con el nombre bueno. Si la copia se corta,
  la próxima vez continúa desde donde iba.
- «Forzar copia»: reemplaza aunque el destino sea de solo lectura, reintenta los
  archivos bloqueados, sigue aunque haya errores (los apunta en el registro) y,
  si no cabe todo, copia lo que quepa y deja el resto esperando espacio.
"""
import errno
import hashlib
import itertools
import json
import os
import shutil
import stat
import threading
import time

TAM_BLOQUE = 4 * 1024 * 1024
SUFIJO_PARCIAL = ".copiando"
MARGEN_LIBRE = 2 * 1024 * 1024          # se dejan 2 MB libres como mínimo
LIMITE_FAT32 = 4 * 1024 ** 3 - 1

PENDIENTE = "pendiente"
COPIANDO = "copiando"
HECHO = "hecho"
OMITIDO = "omitido"
ERROR = "error"
SIN_ESPACIO = "sin_espacio"
CANCELADO = "cancelado"

TEXTO_ESTADO = {
    PENDIENTE: "En cola",
    COPIANDO: "Copiando",
    HECHO: "Hecho",
    OMITIDO: "Omitido",
    ERROR: "Error",
    SIN_ESPACIO: "Esperando espacio",
    CANCELADO: "Cancelado",
}

POR_DEFECTO = {
    "si_existe": "preguntar",       # preguntar | reemplazar | si_es_nuevo | omitir | renombrar
    "si_error": "preguntar",        # preguntar | reintentar | omitir
    "reintentos": 3,
    "espera_reintento": 2.0,
    "forzar": False,
    "sin_espacio": "preguntar",     # preguntar | seguir
    "pequenos_primero": False,
    "verificar": False,
    "limite_mb": 0,                 # 0 = sin límite de velocidad
    "esperar_espacio": True,        # reanudar solo cuando se libera espacio
}

_ids = itertools.count(1)


class Saltado(Exception):
    pass


class Cancelado(Exception):
    pass


class SinEspacio(Exception):
    def __init__(self, falta, libre):
        super().__init__("No hay espacio")
        self.falta = falta
        self.libre = libre


# ------------------------------------------------------------------ utilidades

def larga(ruta):
    """En Windows añade \\\\?\\ para poder usar rutas de más de 260 letras."""
    if os.name != "nt" or not ruta:
        return ruta
    if ruta.startswith("\\\\?\\"):
        return ruta
    ruta = os.path.abspath(ruta)
    if len(ruta) < 240:
        return ruta
    if ruta.startswith("\\\\"):
        return "\\\\?\\UNC\\" + ruta[2:]
    return "\\\\?\\" + ruta


def corta(ruta):
    if ruta.startswith("\\\\?\\UNC\\"):
        return "\\\\" + ruta[8:]
    if ruta.startswith("\\\\?\\"):
        return ruta[4:]
    return ruta


def mismo(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def existente(ruta):
    """La carpeta existente más cercana (para medir espacio aunque aún no exista)."""
    ruta = os.path.abspath(ruta)
    while not os.path.exists(larga(ruta)):
        padre = os.path.dirname(ruta)
        if padre == ruta:
            break
        ruta = padre
    return ruta


def espacio_libre(ruta):
    try:
        return shutil.disk_usage(larga(existente(ruta))).free
    except OSError:
        return 1 << 62


def unidad_de(ruta):
    ruta = existente(ruta)
    if os.name == "nt":
        unidad = os.path.splitdrive(ruta)[0]
        return (unidad + "\\") if unidad and not unidad.startswith("\\\\") else (unidad or ruta)
    while not os.path.ismount(ruta):
        padre = os.path.dirname(ruta)
        if padre == ruta:
            break
        ruta = padre
    return ruta


def mismo_volumen(a, b):
    try:
        return os.stat(larga(existente(a))).st_dev == os.stat(larga(existente(b))).st_dev
    except OSError:
        return False


def sistema_archivos(ruta):
    """'NTFS', 'FAT32', 'exFAT'… (solo en Windows; en otros sistemas None)."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        raiz = unidad_de(ruta)
        if not raiz.endswith("\\"):
            raiz += "\\"
        nombre = ctypes.create_unicode_buffer(64)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(raiz), None, 0, None, None, None, nombre, 64)
        return nombre.value if ok else None
    except Exception:
        return None


def es_error_espacio(e):
    return getattr(e, "errno", None) == errno.ENOSPC or getattr(e, "winerror", None) in (39, 112)


def texto_error(e):
    w = getattr(e, "winerror", None)
    conocidos = {
        5: "Acceso denegado (el archivo está protegido o no tienes permiso).",
        32: "El archivo está siendo usado por otro programa.",
        33: "Otro programa tiene bloqueada una parte del archivo.",
        21: "El disco no está listo (¿se desconectó la memoria?).",
        23: "Error de lectura del disco (datos dañados, CRC).",
        1117: "Error de entrada/salida del dispositivo.",
        2: "El archivo ya no existe.",
        3: "La carpeta ya no existe.",
        206: "El nombre o la ruta es demasiado largo.",
        123: "El nombre tiene caracteres que el destino no admite.",
    }
    if w in conocidos:
        return conocidos[w]
    if isinstance(e, PermissionError):
        return "Acceso denegado (el archivo está protegido, en uso o no tienes permiso)."
    if isinstance(e, FileNotFoundError):
        return "El archivo o la carpeta ya no existe."
    return getattr(e, "strerror", None) or str(e)


def formato_tamano(n):
    n = float(n or 0)
    for unidad in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or unidad == "TB":
            if unidad == "bytes":
                return "%d bytes" % n
            return ("%.1f %s" % (n, unidad)).replace(".", ",")
        n /= 1024


def formato_tiempo(s):
    s = int(max(0, s))
    if s < 60:
        return "%d s" % s
    if s < 3600:
        return "%d min %02d s" % (s // 60, s % 60)
    return "%d h %02d min" % (s // 3600, (s % 3600) // 60)


def nombre_libre(ruta, plantilla=" (%d)"):
    if not os.path.exists(larga(ruta)):
        return ruta
    base, ext = os.path.splitext(ruta)
    if os.path.isdir(larga(ruta)):
        base, ext = ruta, ""
    i = 2
    while os.path.exists(larga(base + (plantilla % i) + ext)) or \
            os.path.exists(larga(base + (plantilla % i) + ext + SUFIJO_PARCIAL)):
        i += 1
    return base + (plantilla % i) + ext


def quitar_solo_lectura(ruta):
    try:
        modo = os.stat(larga(ruta)).st_mode
        if not modo & stat.S_IWRITE:
            os.chmod(larga(ruta), modo | stat.S_IWRITE)
    except OSError:
        pass
    if os.name == "nt":
        try:  # quita también «oculto» y «sistema», que impiden reemplazar
            import ctypes
            ctypes.windll.kernel32.SetFileAttributesW(ctypes.c_wchar_p(larga(ruta)), 0x80)
        except Exception:
            pass


def resumen_hash(ruta, avisar=None):
    h = hashlib.blake2b(digest_size=20)
    with open(larga(ruta), "rb") as f:
        while True:
            if avisar:
                avisar()
            b = f.read(TAM_BLOQUE)
            if not b:
                break
            h.update(b)
    return h.digest()


# ------------------------------------------------------------------ elementos

class Elemento:
    def __init__(self, origen, destino, tamano=0, es_dir=False, mover=False,
                 trabajo=0, raiz=""):
        self.id = next(_ids)
        self.origen = origen
        self.destino = destino
        self.tamano = tamano
        self.es_dir = es_dir
        self.mover = mover
        self.trabajo = trabajo
        self.raiz = raiz            # carpeta de destino elegida por el usuario
        self.estado = PENDIENTE
        self.copiado = 0
        self.mensaje = ""
        self.version = 0            # cambia cada vez que algo de la fila cambia

    def poner(self, estado, mensaje=None):
        self.estado = estado
        if mensaje is not None:
            self.mensaje = mensaje
        self.version += 1

    def a_dict(self):
        return {k: getattr(self, k) for k in (
            "origen", "destino", "tamano", "es_dir", "mover", "trabajo", "raiz",
            "estado", "mensaje")}

    @classmethod
    def de_dict(cls, d):
        e = cls(d["origen"], d["destino"], d.get("tamano", 0), d.get("es_dir", False),
                d.get("mover", False), d.get("trabajo", 0), d.get("raiz", ""))
        e.estado = d.get("estado", PENDIENTE)
        if e.estado == COPIANDO:
            e.estado = PENDIENTE
        e.mensaje = d.get("mensaje", "")
        return e


def analizar(origenes, destino, mover=False, trabajo=0, avisar=None, renombrar_carpetas=True):
    """Convierte archivos/carpetas en una lista de Elementos.

    Devuelve (elementos, problemas). `avisar(n)` se llama de vez en cuando con el
    número de archivos encontrados.
    """
    destino = os.path.abspath(destino)
    elementos, problemas = [], []
    contados = 0

    def nuevo(o, d, t=0, es_dir=False):
        nonlocal contados
        elementos.append(Elemento(o, d, t, es_dir, mover, trabajo, destino))
        contados += 1
        if avisar and contados % 500 == 0:
            avisar(contados)

    for o in origenes:
        o = os.path.abspath(o)
        nombre = os.path.basename(o.rstrip("\\/")) or (os.path.splitdrive(o)[0].rstrip(":") or "raiz")
        destino_o = os.path.join(destino, nombre)

        if not os.path.exists(larga(o)):
            problemas.append("No existe: %s" % o)
            continue

        if os.path.isdir(larga(o)):
            if mismo(destino, o) or os.path.normcase(destino).startswith(os.path.normcase(o.rstrip("\\/") + os.sep)):
                problemas.append("No se puede copiar «%s» dentro de sí misma." % nombre)
                continue
            if mismo(destino_o, o):
                if mover:
                    problemas.append("«%s» ya está en esa carpeta." % nombre)
                    continue
                destino_o = nombre_libre(destino_o + " - copia", " %d")
            # Mover una carpeta dentro del mismo disco: basta con renombrarla.
            if mover and renombrar_carpetas and mismo_volumen(o, destino) and not os.path.exists(larga(destino_o)):
                tam = 0
                for raiz, _, archivos in os.walk(larga(o)):
                    for a in archivos:
                        try:
                            tam += os.stat(os.path.join(raiz, a)).st_size
                        except OSError:
                            pass
                nuevo(o, destino_o, tam, es_dir=True)
                continue

            def al_fallar(err):
                problemas.append("No se pudo leer «%s»: %s" % (corta(err.filename or ""), texto_error(err)))

            base_larga = larga(o)
            for raiz, dirs, archivos in os.walk(base_larga, onerror=al_fallar):
                dirs.sort(key=str.lower)
                archivos.sort(key=str.lower)
                rel = os.path.relpath(raiz, base_larga)
                carpeta_dest = destino_o if rel == "." else os.path.join(destino_o, rel)
                if not dirs and not archivos:
                    nuevo(corta(raiz), carpeta_dest, 0, es_dir=True)
                for a in archivos:
                    completo = os.path.join(raiz, a)
                    try:
                        t = os.stat(completo).st_size
                    except OSError:
                        t = 0
                    nuevo(corta(completo), os.path.join(carpeta_dest, a), t)
        else:
            if mismo(destino_o, o):
                if mover:
                    problemas.append("«%s» ya está en esa carpeta." % nombre)
                    continue
                b, ext = os.path.splitext(destino_o)
                destino_o = nombre_libre(b + " - copia" + ext, " %d")
            try:
                t = os.stat(larga(o)).st_size
            except OSError:
                t = 0
            nuevo(o, destino_o, t)
    return elementos, problemas


# ------------------------------------------------------------------ motor

class Motor:
    def __init__(self, opciones=None, preguntar=None, espacio=espacio_libre):
        self.opciones = dict(POR_DEFECTO)
        self.opciones.update(opciones or {})
        self.preguntar = preguntar            # función(tipo, datos) -> respuesta
        self.espacio = espacio
        self.elementos = []
        self.trabajos = {}                    # id -> {"origenes", "mover"}
        self.lock = threading.RLock()
        self.orden_version = 0
        self.actual = None
        self.bytes_hechos = 0                 # bytes escritos (para la velocidad)
        self.registro = []                    # (hora, nivel, texto)
        self.recordar = {}                    # respuestas «hacer lo mismo con todos»
        self.al_terminar = None               # función() cuando se vacía la cola
        self._despertar = threading.Event()
        self._sin_pausa = threading.Event()
        self._sin_pausa.set()
        self._saltar = False
        self._cancelar = False
        self._salir = False
        self._ocupado = False
        self._contador_trabajos = itertools.count(1)
        self._hilo = threading.Thread(target=self._bucle, name="motor", daemon=True)
        self._hilo.start()

    # ---------------------------------------------------------- registro
    def log(self, nivel, texto):
        with self.lock:
            self.registro.append((time.strftime("%H:%M:%S"), nivel, texto))

    # ---------------------------------------------------------- añadir
    def nuevo_trabajo(self, origenes, mover):
        t = next(self._contador_trabajos)
        with self.lock:
            self.trabajos[t] = {"origenes": list(origenes), "mover": mover}
        return t

    def encolar(self, elementos):
        with self.lock:
            if self.opciones.get("pequenos_primero"):
                elementos = sorted(elementos, key=lambda e: e.tamano)
            self.elementos.extend(elementos)
            self.orden_version += 1
        self._despertar.set()

    def agregar(self, origenes, destino, mover=False, avisar=None):
        """Analiza y encola (bloquea mientras recorre carpetas)."""
        t = self.nuevo_trabajo(origenes, mover)
        elementos, problemas = analizar(origenes, destino, mover, t, avisar)
        for p in problemas:
            self.log("error", p)
        total = sum(e.tamano for e in elementos)
        verbo = "Mover" if mover else "Copiar"
        self.log("info", "%s %d archivo(s) (%s) a %s" % (
            verbo, sum(1 for e in elementos if not e.es_dir), formato_tamano(total), destino))
        self.encolar(elementos)
        return elementos, problemas

    # ---------------------------------------------------------- controles
    @property
    def pausado(self):
        return not self._sin_pausa.is_set()

    def pausar(self):
        self._sin_pausa.clear()
        self.log("info", "En pausa.")

    def reanudar(self):
        self._sin_pausa.set()
        self._despertar.set()
        self.log("info", "Continúa la copia.")

    def saltar(self):
        if self.actual is not None:
            self._saltar = True
            self._sin_pausa.set()

    def cancelar(self):
        with self.lock:
            for e in self.elementos:
                if e.estado in (PENDIENTE, SIN_ESPACIO):
                    e.poner(CANCELADO, "Cancelado")
            self._cancelar = self.actual is not None
        self._sin_pausa.set()
        self._despertar.set()
        self.log("aviso", "Copia cancelada.")

    def cerrar(self, esperar=5.0):
        self._salir = True
        self._cancelar = True
        self._sin_pausa.set()
        self._despertar.set()
        self._hilo.join(esperar)

    # ---------------------------------------------------------- organizar
    def reordenar(self, ids, donde):
        ids = set(ids)
        with self.lock:
            lista = self.elementos
            elegidos = [e for e in lista if e.id in ids]
            if not elegidos:
                return
            if donde in ("arriba", "abajo"):
                resto = [e for e in lista if e.id not in ids]
                if donde == "arriba":
                    # justo detrás de lo ya terminado / en curso
                    i = 0
                    while i < len(resto) and resto[i].estado not in (PENDIENTE, SIN_ESPACIO, ERROR, CANCELADO):
                        i += 1
                    lista[:] = resto[:i] + elegidos + resto[i:]
                else:
                    lista[:] = resto + elegidos
            elif donde == "subir":
                for i in range(1, len(lista)):
                    if lista[i].id in ids and lista[i - 1].id not in ids:
                        lista[i - 1], lista[i] = lista[i], lista[i - 1]
            elif donde == "bajar":
                for i in range(len(lista) - 2, -1, -1):
                    if lista[i].id in ids and lista[i + 1].id not in ids:
                        lista[i + 1], lista[i] = lista[i], lista[i + 1]
            self.orden_version += 1

    def colocar(self, ids, antes_de):
        """Arrastrar con el ratón: pone los elegidos justo antes de `antes_de` (None = al final)."""
        ids = set(ids)
        with self.lock:
            elegidos = [e for e in self.elementos if e.id in ids]
            resto = [e for e in self.elementos if e.id not in ids]
            i = len(resto)
            for j, e in enumerate(resto):
                if e.id == antes_de:
                    i = j
                    break
            self.elementos[:] = resto[:i] + elegidos + resto[i:]
            self.orden_version += 1

    def ordenar(self, criterio):
        claves = {
            "nombre": lambda e: os.path.basename(e.origen).lower(),
            "pequenos": lambda e: e.tamano,
            "grandes": lambda e: -e.tamano,
            "tipo": lambda e: (os.path.splitext(e.origen)[1].lower(), os.path.basename(e.origen).lower()),
            "carpeta": lambda e: e.origen.lower(),
        }
        with self.lock:
            fijos = [e for e in self.elementos if e.estado not in (PENDIENTE, SIN_ESPACIO)]
            moviles = [e for e in self.elementos if e.estado in (PENDIENTE, SIN_ESPACIO)]
            moviles.sort(key=claves[criterio])
            self.elementos[:] = fijos + moviles
            self.orden_version += 1

    def quitar(self, ids):
        ids = set(ids)
        with self.lock:
            self.elementos[:] = [e for e in self.elementos
                                 if e.id not in ids or e.estado == COPIANDO]
            self.orden_version += 1

    def quitar_terminados(self):
        with self.lock:
            self.elementos[:] = [e for e in self.elementos if e.estado not in (HECHO, OMITIDO, CANCELADO)]
            self.orden_version += 1

    def reintentar(self, ids=None):
        n = 0
        with self.lock:
            for e in self.elementos:
                if (ids is None or e.id in ids) and e.estado in (ERROR, SIN_ESPACIO, OMITIDO, CANCELADO):
                    e.poner(PENDIENTE, "")
                    n += 1
        if n:
            self.log("info", "%d archivo(s) vuelven a la cola." % n)
        self._despertar.set()
        return n

    def cambiar_destino(self, ids, carpeta):
        """Manda los elementos elegidos (aún no copiados) a otra carpeta."""
        carpeta = os.path.abspath(carpeta)
        n = 0
        with self.lock:
            for e in self.elementos:
                if (ids is None or e.id in ids) and e.estado in (PENDIENTE, SIN_ESPACIO, ERROR, CANCELADO):
                    rel = os.path.relpath(e.destino, e.raiz) if e.raiz else os.path.basename(e.destino)
                    e.destino = os.path.join(carpeta, rel)
                    e.raiz = carpeta
                    e.poner(PENDIENTE, "")
                    n += 1
        self.log("info", "%d archivo(s) irán ahora a %s" % (n, carpeta))
        self._despertar.set()
        return n

    # ---------------------------------------------------------- consultas
    def faltantes(self):
        """Discos donde lo que falta por copiar no cabe: [(unidad, necesita, libre)]."""
        necesita = {}
        with self.lock:
            for e in self.elementos:
                if e.estado in (PENDIENTE, SIN_ESPACIO, COPIANDO) and not (e.es_dir and e.mover):
                    u = unidad_de(e.raiz or os.path.dirname(e.destino))
                    necesita.setdefault(u, [0, e.raiz or os.path.dirname(e.destino)])
                    necesita[u][0] += max(0, e.tamano - e.copiado)
        salida = []
        for u, (n, ruta) in necesita.items():
            libre = self.espacio(ruta)
            if n + MARGEN_LIBRE > libre:
                salida.append((u, n, libre))
        return salida

    def contar(self):
        c = {k: 0 for k in TEXTO_ESTADO}
        total = hecho = 0
        with self.lock:
            for e in self.elementos:
                c[e.estado] += 1
                if e.estado in (HECHO, COPIANDO, PENDIENTE, SIN_ESPACIO):
                    total += e.tamano
                if e.estado in (HECHO, COPIANDO):
                    hecho += e.tamano if e.estado == HECHO else e.copiado
        return c, total, hecho

    # ---------------------------------------------------------- guardar cola
    def guardar(self, ruta):
        with self.lock:
            quedan = [e.a_dict() for e in self.elementos if e.estado in (PENDIENTE, COPIANDO, ERROR, SIN_ESPACIO)]
            trabajos = {str(k): v for k, v in self.trabajos.items()}
        if not quedan:
            try:
                os.remove(ruta)
            except OSError:
                pass
            return 0
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump({"elementos": quedan, "trabajos": trabajos}, f, ensure_ascii=False)
        return len(quedan)

    def cargar(self, ruta):
        with open(ruta, encoding="utf-8") as f:
            datos = json.load(f)
        with self.lock:
            for k, v in datos.get("trabajos", {}).items():
                self.trabajos[int(k)] = v
            ultimo = max([0] + list(self.trabajos))
            self._contador_trabajos = itertools.count(ultimo + 1)
        self.encolar([Elemento.de_dict(d) for d in datos.get("elementos", [])])

    # ---------------------------------------------------------- bucle
    def _siguiente(self):
        if self.pausado:
            return None
        with self.lock:
            for e in self.elementos:
                if e.estado == PENDIENTE:
                    e.poner(COPIANDO, "")
                    self.actual = e
                    self._saltar = False
                    self._cancelar = False
                    return e
        return None

    def _bucle(self):
        while not self._salir:
            e = self._siguiente()
            if e is None:
                if self._ocupado:
                    self._ocupado = False
                    self._fin_de_cola()
                hay_espera = any(x.estado == SIN_ESPACIO for x in self.elementos)
                self._despertar.wait(2.0 if hay_espera else None)
                self._despertar.clear()
                if hay_espera and not self.pausado and self.opciones.get("esperar_espacio", True):
                    self._revisar_espacio()
                continue
            self._ocupado = True
            try:
                self._procesar(e)
            except Exception as ex:          # nunca dejar morir el hilo
                e.poner(ERROR, "Fallo inesperado: %s" % ex)
                self.log("error", "%s: fallo inesperado: %s" % (e.origen, ex))
            finally:
                with self.lock:
                    self.actual = None
                    self._saltar = False
                    self._cancelar = False
                self._revisar_trabajo(e.trabajo)

    def _fin_de_cola(self):
        c, total, hecho = self.contar()
        partes = ["%d hecho(s)" % c[HECHO]]
        if c[OMITIDO]:
            partes.append("%d omitido(s)" % c[OMITIDO])
        if c[ERROR]:
            partes.append("%d con error" % c[ERROR])
        if c[SIN_ESPACIO]:
            partes.append("%d esperando espacio" % c[SIN_ESPACIO])
        self.log("fin", "Cola terminada: " + ", ".join(partes) + ".")
        if self.al_terminar:
            try:
                self.al_terminar()
            except Exception:
                pass

    def _revisar_espacio(self):
        with self.lock:
            esperando = [e for e in self.elementos if e.estado == SIN_ESPACIO]
        libres = {}
        vuelven = 0
        for e in esperando:
            carpeta = os.path.dirname(e.destino)
            u = unidad_de(carpeta)
            if u not in libres:
                libres[u] = self.espacio(carpeta)
            if e.tamano + MARGEN_LIBRE <= libres[u]:
                libres[u] -= e.tamano
                e.poner(PENDIENTE, "")
                vuelven += 1
        if vuelven:
            self.log("info", "Hay espacio libre otra vez: continúan %d archivo(s)." % vuelven)
            self._despertar.set()

    def _revisar_trabajo(self, t):
        """Al mover carpetas: borra las carpetas de origen que quedaron vacías."""
        with self.lock:
            info = self.trabajos.get(t)
            if not info or not info.get("mover") or info.get("limpio"):
                return
            if any(e.trabajo == t and e.estado in (PENDIENTE, COPIANDO, SIN_ESPACIO) for e in self.elementos):
                return
            info["limpio"] = True
        for o in info["origenes"]:
            if os.path.isdir(larga(o)):
                for raiz, _, _ in os.walk(larga(o), topdown=False):
                    try:
                        os.rmdir(raiz)
                    except OSError:
                        pass

    # ---------------------------------------------------------- un elemento
    def _procesar(self, e):
        try:
            if e.es_dir:
                if e.mover:
                    self._mover_carpeta(e)
                else:
                    os.makedirs(larga(e.destino), exist_ok=True)
                    e.poner(HECHO, "Carpeta")
                return
            self._copiar_con_reintentos(e)
        except Saltado:
            e.poner(OMITIDO, "Saltado")
            self.log("aviso", "Saltado: %s" % e.origen)
        except Cancelado:
            if self._salir:          # se cierra el programa: queda en la cola para después
                e.poner(PENDIENTE, "Se quedó a medias; continúa al volver a abrir")
            else:
                e.poner(CANCELADO, "Cancelado")
        except SinEspacio as s:
            self._sin_espacio(e, s)

    def _mover_carpeta(self, e):
        try:
            os.makedirs(larga(os.path.dirname(e.destino)), exist_ok=True)
            os.rename(larga(e.origen), larga(e.destino))
            e.copiado = e.tamano
            e.poner(HECHO, "Carpeta movida")
            self.log("ok", "Carpeta movida: %s" % e.destino)
        except OSError as ex:
            # Si no se puede renombrar, se mueve archivo por archivo.
            self.log("aviso", "No se pudo mover la carpeta de una vez (%s); se copia archivo por archivo." % texto_error(ex))
            elementos, problemas = analizar([e.origen], os.path.dirname(e.destino), True, e.trabajo,
                                            renombrar_carpetas=False)
            for el in elementos:
                el.raiz = e.raiz
                if el.es_dir:          # carpetas vacías: solo crearlas
                    el.mover = False
            with self.lock:
                i = self.elementos.index(e) if e in self.elementos else len(self.elementos)
                self.elementos[i + 1:i + 1] = elementos
                self.orden_version += 1
            e.poner(HECHO, "Dividida en archivos")

    def _sin_espacio(self, e, s):
        borrar_parcial(e)
        politica = "seguir" if self.opciones.get("forzar") else self.recordar.get("espacio", self.opciones.get("sin_espacio"))
        texto = "No cabe: faltan %s (libres %s)" % (formato_tamano(s.falta + MARGEN_LIBRE - s.libre), formato_tamano(s.libre))
        if politica == "seguir":
            e.poner(SIN_ESPACIO, texto)
            self.log("aviso", "%s — %s. Sigue con lo que quepa." % (os.path.basename(e.origen), texto))
            return
        r = self._preguntar("espacio", {"elemento": e, "falta": s.falta, "libre": s.libre,
                                        "unidad": unidad_de(os.path.dirname(e.destino))})
        accion = r[0] if isinstance(r, tuple) else r
        if accion == "reintentar":
            e.poner(PENDIENTE, "")
        elif accion == "seguir":
            self.recordar["espacio"] = "seguir"
            e.poner(SIN_ESPACIO, texto)
            self.log("aviso", "%s — %s. Sigue con lo que quepa." % (os.path.basename(e.origen), texto))
        elif accion == "destino":
            e.poner(SIN_ESPACIO, texto)
            raiz = e.raiz
            with self.lock:
                ids = [x.id for x in self.elementos if x.raiz == raiz and x.estado in (PENDIENTE, SIN_ESPACIO)]
            self.cambiar_destino(ids, r[1])
        elif accion == "omitir":
            e.poner(OMITIDO, texto)
            self.log("aviso", "Omitido por falta de espacio: %s" % e.origen)
        else:
            e.poner(SIN_ESPACIO, texto)
            self.cancelar()

    def _preguntar(self, tipo, datos):
        if self.preguntar is None:
            return {"existe": "omitir", "error": "omitir", "espacio": "seguir"}[tipo]
        return self.preguntar(tipo, datos)

    def _punto_control(self):
        while not self._sin_pausa.is_set():
            if self._saltar:
                raise Saltado()
            if self._cancelar or self._salir:
                raise Cancelado()
            self._sin_pausa.wait(0.2)
        if self._saltar:
            raise Saltado()
        if self._cancelar or self._salir:
            raise Cancelado()

    def _esperar(self, segundos):
        fin = time.monotonic() + segundos
        while time.monotonic() < fin:
            self._punto_control()
            time.sleep(0.1)

    def _copiar_con_reintentos(self, e):
        intento = 0
        while True:
            try:
                self._copiar_archivo(e)
                return
            except (Saltado, Cancelado, SinEspacio):
                raise
            except OSError as ex:
                if es_error_espacio(ex):
                    raise SinEspacio(e.tamano, self.espacio(os.path.dirname(e.destino)))
                mensaje = texto_error(ex)
                accion = self._decidir_error(e, mensaje, intento)
                if accion == "reintentar":
                    intento += 1
                    e.mensaje = "Reintento %d: %s" % (intento, mensaje)
                    e.version += 1
                    self.log("aviso", "Reintentando (%d) %s: %s" % (intento, e.origen, mensaje))
                    self._esperar(self.opciones.get("espera_reintento", 2.0))
                    continue
                if accion == "cancelar":
                    e.poner(ERROR, mensaje)
                    self.cancelar()
                    return
                e.poner(ERROR, mensaje)
                self.log("error", "%s: %s" % (e.origen, mensaje))
                return

    def _decidir_error(self, e, mensaje, intento):
        if self.opciones.get("forzar") or self.opciones.get("si_error") == "reintentar":
            return "reintentar" if intento < int(self.opciones.get("reintentos", 3)) else "omitir"
        if self.opciones.get("si_error") == "omitir" or self.recordar.get("error") == "omitir":
            return "omitir"
        r = self._preguntar("error", {"elemento": e, "mensaje": mensaje, "intento": intento})
        if r == "omitir_todos":
            self.recordar["error"] = "omitir"
            return "omitir"
        return r

    def _decidir_existe(self, e, st_o, st_d):
        politica = self.recordar.get("existe") or self.opciones.get("si_existe", "preguntar")
        if politica == "preguntar":
            r = self._preguntar("existe", {"elemento": e, "origen": st_o, "destino": st_d})
            if isinstance(r, tuple):        # (accion, para_todos)
                accion, todos = r
            else:
                accion, todos = r, False
            if todos:
                self.recordar["existe"] = accion
            politica = accion
        return politica

    def _copiar_archivo(self, e):
        src, dst = larga(e.origen), larga(e.destino)
        st = os.stat(src)
        if st.st_size != e.tamano:
            e.tamano = st.st_size

        if os.path.exists(dst):
            accion = self._decidir_existe(e, st, os.stat(dst))
            if accion == "cancelar":
                raise Cancelado()
            if accion == "omitir":
                e.poner(OMITIDO, "Ya existía")
                return
            if accion == "si_es_nuevo" and st.st_mtime <= os.stat(dst).st_mtime + 2:
                e.poner(OMITIDO, "El de destino es igual o más nuevo")
                return
            if accion == "renombrar":
                e.destino = nombre_libre(e.destino)
                dst = larga(e.destino)
                e.version += 1

        carpeta = os.path.dirname(e.destino)

        # Mover en el mismo disco: renombrar es instantáneo.
        if e.mover and mismo_volumen(e.origen, carpeta):
            os.makedirs(larga(carpeta), exist_ok=True)
            if os.path.exists(dst):
                quitar_solo_lectura(dst)
            os.replace(src, dst)
            e.copiado = e.tamano
            e.poner(HECHO, "Movido")
            return

        if e.tamano > LIMITE_FAT32 and sistema_archivos(carpeta) == "FAT32":
            e.poner(ERROR, "El destino es FAT32 y no admite archivos de más de 4 GB "
                           "(formatéalo como exFAT o NTFS).")
            self.log("error", "%s: no cabe en FAT32 (más de 4 GB)" % e.origen)
            return

        parcial = dst + SUFIJO_PARCIAL
        ya = 0
        if os.path.exists(parcial):
            ya = os.path.getsize(parcial)
            if ya > e.tamano:
                ya = 0
            ya -= ya % TAM_BLOQUE                      # retrocede al último bloque entero
        falta = e.tamano - ya
        libre = self.espacio(carpeta)
        if falta + MARGEN_LIBRE > libre:
            raise SinEspacio(falta, libre)

        os.makedirs(larga(carpeta), exist_ok=True)
        if ya:
            self.log("info", "Continúa donde se quedó (%s ya copiados): %s" % (formato_tamano(ya), e.origen))
        try:
            self._copiar_datos(e, src, parcial, ya)
        except (Saltado, Cancelado):
            if not self._salir:
                borrar_parcial(e)
            raise

        if self.opciones.get("verificar"):
            e.mensaje = "Verificando…"
            e.version += 1
            if resumen_hash(src, self._punto_control) != resumen_hash(parcial, self._punto_control):
                borrar_parcial(e)
                raise OSError(errno.EIO, "La copia no coincide con el original (verificación fallida)")

        if os.path.exists(dst):
            quitar_solo_lectura(dst)
        os.replace(parcial, dst)
        try:
            shutil.copystat(src, dst)
        except OSError:
            pass
        if e.mover:
            quitar_solo_lectura(src)
            os.remove(src)
        e.poner(HECHO, "Verificado" if self.opciones.get("verificar") else ("Movido" if e.mover else ""))

    def _copiar_datos(self, e, src, parcial, ya):
        limite = float(self.opciones.get("limite_mb") or 0) * 1024 * 1024
        with open(src, "rb") as fi, open(parcial, "r+b" if ya else "wb") as fo:
            if ya:
                fi.seek(ya)
                fo.seek(ya)
                fo.truncate()
            e.copiado = ya
            inicio = time.monotonic()
            desde = 0
            while True:
                self._punto_control()
                bloque = fi.read(TAM_BLOQUE if not limite else min(TAM_BLOQUE, max(65536, int(limite / 10))))
                if not bloque:
                    break
                try:
                    fo.write(bloque)
                except OSError as ex:
                    if es_error_espacio(ex):
                        raise SinEspacio(e.tamano - e.copiado, self.espacio(os.path.dirname(e.destino)))
                    raise
                n = len(bloque)
                e.copiado += n
                self.bytes_hechos += n
                if limite:
                    desde += n
                    debe = desde / limite - (time.monotonic() - inicio)
                    if debe > 0:
                        self._esperar(debe) if debe > 0.15 else time.sleep(debe)
            try:
                fo.flush()
            except OSError as ex:
                if es_error_espacio(ex):
                    raise SinEspacio(e.tamano, self.espacio(os.path.dirname(e.destino)))
                raise


def borrar_parcial(e):
    try:
        os.remove(larga(e.destino) + SUFIJO_PARCIAL)
    except OSError:
        pass
