"""Pruebas del motor de copia. Ejecutar: python pruebas/prueba_motor.py"""
import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import motor  # noqa: E402
from motor import Motor, HECHO, OMITIDO, ERROR, SIN_ESPACIO, PENDIENTE, CANCELADO  # noqa: E402

FALLOS = []


def esperar(m, cond, t=20):
    fin = time.time() + t
    while time.time() < fin:
        if cond():
            return True
        time.sleep(0.05)
    return False


def termino(m):
    return lambda: all(e.estado not in (PENDIENTE, motor.COPIANDO) for e in m.elementos) and m.actual is None


def prueba(f):
    def envoltura():
        base = tempfile.mkdtemp()
        try:
            f(base)
            print("OK   ", f.__name__)
        except AssertionError as ex:
            print("FALLA", f.__name__, ex)
            FALLOS.append(f.__name__)
        finally:
            shutil.rmtree(base, ignore_errors=True)
    return envoltura


def crear(ruta, tam, byte=b"a"):
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta, "wb") as f:
        f.write(byte * tam)


@prueba
def copia_carpeta(base):
    crear(os.path.join(base, "o", "uno.txt"), 1000)
    crear(os.path.join(base, "o", "sub", "dos.bin"), 9 * 1024 * 1024, b"z")
    os.makedirs(os.path.join(base, "o", "vacia"))
    m = Motor()
    m.agregar([os.path.join(base, "o")], os.path.join(base, "d"))
    assert esperar(m, termino(m))
    assert open(os.path.join(base, "d", "o", "sub", "dos.bin"), "rb").read() == b"z" * 9 * 1024 * 1024
    assert os.path.isdir(os.path.join(base, "d", "o", "vacia"))
    assert all(e.estado == HECHO for e in m.elementos), [(e.origen, e.estado, e.mensaje) for e in m.elementos]
    assert not any(n.endswith(".copiando") for _, _, fs in os.walk(base) for n in fs)


@prueba
def pausa_y_continua(base):
    crear(os.path.join(base, "o", "grande.bin"), 30 * 1024 * 1024)
    m = Motor({"limite_mb": 40})
    m.agregar([os.path.join(base, "o")], os.path.join(base, "d"))
    assert esperar(m, lambda: m.actual is not None and m.actual.copiado > 0)
    m.pausar()
    time.sleep(0.4)
    a = m.elementos[0].copiado
    time.sleep(0.6)
    assert m.elementos[0].copiado == a, "siguió copiando en pausa"
    m.reanudar()
    assert esperar(m, termino(m), 30)
    assert m.elementos[0].estado == HECHO


@prueba
def reordenar(base):
    for n in "abcd":
        crear(os.path.join(base, "o", n + ".txt"), 10)
    m = Motor()
    m.pausar()
    m.agregar([os.path.join(base, "o")], os.path.join(base, "d"))
    ids = [e.id for e in m.elementos]
    m.reordenar([ids[3]], "arriba")
    m.reordenar([ids[0]], "abajo")
    m.reordenar([ids[2]], "subir")
    nombres = [os.path.basename(e.origen)[0] for e in m.elementos]
    assert nombres == ["d", "c", "b", "a"], nombres
    m.ordenar("nombre")
    assert [os.path.basename(e.origen)[0] for e in m.elementos] == list("abcd")
    m.reanudar()
    assert esperar(m, termino(m))


@prueba
def existe_politicas(base):
    crear(os.path.join(base, "o", "x.txt"), 10, b"n")
    crear(os.path.join(base, "d", "x.txt"), 5, b"v")
    os.chmod(os.path.join(base, "d", "x.txt"), 0o444)
    m = Motor({"si_existe": "omitir"})
    m.agregar([os.path.join(base, "o", "x.txt")], os.path.join(base, "d"))
    assert esperar(m, termino(m))
    assert m.elementos[0].estado == OMITIDO
    m.opciones["si_existe"] = "renombrar"
    m.reintentar()
    assert esperar(m, termino(m))
    assert os.path.exists(os.path.join(base, "d", "x (2).txt"))
    m.opciones["si_existe"] = "reemplazar"
    m.agregar([os.path.join(base, "o", "x.txt")], os.path.join(base, "d"))
    assert esperar(m, termino(m))
    assert open(os.path.join(base, "d", "x.txt"), "rb").read() == b"n" * 10


@prueba
def preguntar_existe_para_todos(base):
    for n in "abc":
        crear(os.path.join(base, "o", n), 3, b"1")
        crear(os.path.join(base, "d", "o", n), 3, b"2")
    llamadas = []

    def preguntar(tipo, datos):
        llamadas.append(tipo)
        return ("reemplazar", True)
    m = Motor(preguntar=preguntar)
    m.agregar([os.path.join(base, "o")], os.path.join(base, "d"))
    assert esperar(m, termino(m))
    assert llamadas == ["existe"], llamadas
    assert open(os.path.join(base, "d", "o", "c"), "rb").read() == b"111"


@prueba
def sin_espacio_forzado(base):
    """Forzar: copia lo que cabe y el resto espera; al liberar espacio sigue solo."""
    crear(os.path.join(base, "o", "grande.bin"), 6 * 1024 * 1024)
    crear(os.path.join(base, "o", "chico1.bin"), 100 * 1024)
    crear(os.path.join(base, "o", "chico2.bin"), 100 * 1024)
    libre = {"n": 4 * 1024 * 1024}

    def espacio(_):
        usado = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(os.path.join(base, "d")) for f in fs) \
            if os.path.isdir(os.path.join(base, "d")) else 0
        return libre["n"] - usado
    m = Motor({"forzar": True}, espacio=espacio)
    m.agregar([os.path.join(base, "o")], os.path.join(base, "d"))
    assert esperar(m, termino(m))
    estados = {os.path.basename(e.origen): e.estado for e in m.elementos}
    assert estados == {"grande.bin": SIN_ESPACIO, "chico1.bin": HECHO, "chico2.bin": HECHO}, estados
    assert m.faltantes(), "debería avisar que falta espacio"
    libre["n"] = 20 * 1024 * 1024          # «el usuario libera espacio»
    assert esperar(m, lambda: m.elementos[0].estado == HECHO, 10), m.elementos[0].estado


@prueba
def sin_espacio_otro_destino(base):
    crear(os.path.join(base, "o", "a.bin"), 3 * 1024 * 1024)

    def espacio(ruta):
        return 1024 if os.path.join(base, "lleno") in ruta else 1 << 40

    def preguntar(tipo, datos):
        assert tipo == "espacio"
        return ("destino", os.path.join(base, "otro"))
    m = Motor(preguntar=preguntar, espacio=espacio)
    m.agregar([os.path.join(base, "o")], os.path.join(base, "lleno"))
    assert esperar(m, termino(m))
    assert os.path.exists(os.path.join(base, "otro", "o", "a.bin"))


@prueba
def error_con_reintentos(base):
    crear(os.path.join(base, "o", "a.txt"), 10)
    m = Motor({"forzar": True, "reintentos": 2, "espera_reintento": 0.1})
    m.agregar([os.path.join(base, "o")], os.path.join(base, "d"))
    m.pausar()
    os.remove(os.path.join(base, "o", "a.txt"))   # desaparece antes de copiarse
    m.reanudar()
    assert esperar(m, termino(m))
    assert m.elementos[0].estado == ERROR
    assert sum(1 for r in m.registro if "Reintentando" in r[2]) == 2


@prueba
def continua_parcial(base):
    datos = os.urandom(9 * 1024 * 1024)
    crear(os.path.join(base, "o", "a.bin"), 0)
    open(os.path.join(base, "o", "a.bin"), "wb").write(datos)
    os.makedirs(os.path.join(base, "d"))
    open(os.path.join(base, "d", "a.bin.copiando"), "wb").write(datos[:5 * 1024 * 1024])
    m = Motor()
    m.agregar([os.path.join(base, "o", "a.bin")], os.path.join(base, "d"))
    assert esperar(m, termino(m))
    assert open(os.path.join(base, "d", "a.bin"), "rb").read() == datos
    assert m.bytes_hechos == len(datos) - 4 * 1024 * 1024, m.bytes_hechos


@prueba
def mover(base):
    crear(os.path.join(base, "o", "s", "a.txt"), 10)
    m = Motor()
    m.agregar([os.path.join(base, "o")], os.path.join(base, "d"), mover=True)
    assert esperar(m, termino(m))
    assert os.path.exists(os.path.join(base, "d", "o", "s", "a.txt"))
    assert not os.path.exists(os.path.join(base, "o"))


@prueba
def copia_sobre_si_misma(base):
    crear(os.path.join(base, "o", "a.txt"), 10)
    m = Motor()
    m.agregar([os.path.join(base, "o")], base)
    assert esperar(m, termino(m))
    assert os.path.exists(os.path.join(base, "o - copia", "a.txt"))
    _, problemas = m.agregar([base], os.path.join(base, "o"))
    assert problemas


@prueba
def saltar_y_cancelar(base):
    crear(os.path.join(base, "o", "a.bin"), 20 * 1024 * 1024)
    crear(os.path.join(base, "o", "b.bin"), 20 * 1024 * 1024)
    m = Motor({"limite_mb": 20})
    m.agregar([os.path.join(base, "o")], os.path.join(base, "d"))
    assert esperar(m, lambda: m.actual is not None and m.actual.copiado > 0)
    m.saltar()
    assert esperar(m, lambda: m.elementos[0].estado == OMITIDO)
    assert esperar(m, lambda: m.elementos[1].copiado > 0)
    m.cancelar()
    assert esperar(m, termino(m))
    assert m.elementos[1].estado == CANCELADO
    assert not os.path.exists(os.path.join(base, "d", "o", "b.bin.copiando"))


@prueba
def guardar_y_cargar(base):
    crear(os.path.join(base, "o", "a.txt"), 10)
    m = Motor()
    m.pausar()
    m.agregar([os.path.join(base, "o")], os.path.join(base, "d"))
    assert m.guardar(os.path.join(base, "cola.json")) == 1
    m2 = Motor()
    m2.cargar(os.path.join(base, "cola.json"))
    assert esperar(m2, termino(m2))
    assert os.path.exists(os.path.join(base, "d", "o", "a.txt"))


@prueba
def verificar(base):
    crear(os.path.join(base, "o", "a.bin"), 5 * 1024 * 1024)
    m = Motor({"verificar": True})
    m.agregar([os.path.join(base, "o")], os.path.join(base, "d"))
    assert esperar(m, termino(m))
    assert m.elementos[0].estado == HECHO and m.elementos[0].mensaje == "Verificado"


for nombre, f in list(globals().items()):
    if callable(f) and getattr(f, "__name__", "") == "envoltura":
        f()

print()
print("Todas las pruebas pasaron." if not FALLOS else "Fallaron: %s" % ", ".join(FALLOS))
sys.exit(1 if FALLOS else 0)
