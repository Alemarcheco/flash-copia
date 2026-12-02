"""Icono en la bandeja (junto al reloj) con el progreso dibujado encima."""
import queue

try:
    from PIL import Image, ImageDraw
except Exception:
    Image = None

try:
    import pystray
except Exception:
    pystray = None


AZUL = (0, 103, 192, 255)
AZUL_CLARO = (153, 204, 255, 255)
BLANCO = (255, 255, 255, 255)
VERDE = (16, 124, 16, 255)
NARANJA = (214, 120, 0, 255)


def dibujar_icono(tam=64, progreso=None, pausado=False, aviso=False):
    """Dos hojas superpuestas (copiar) y, si hay copia en marcha, una barra de progreso."""
    if Image is None:
        return None
    esc = 4
    t = tam * esc
    img = Image.new("RGBA", (t, t), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    r = t * 0.18
    d.rounded_rectangle((0, 0, t - 1, t - 1), radius=r, fill=AZUL)

    def hoja(x, y, w, h, relleno, borde):
        pliegue = w * 0.32
        puntos = [(x, y), (x + w - pliegue, y), (x + w, y + pliegue), (x + w, y + h), (x, y + h)]
        d.polygon(puntos, fill=relleno)
        d.line(puntos + [puntos[0]], fill=borde, width=max(2, int(t * 0.025)))
        d.polygon([(x + w - pliegue, y), (x + w - pliegue, y + pliegue), (x + w, y + pliegue)], fill=borde)

    alto_hojas = 0.50 if progreso is not None else 0.58
    hoja(t * 0.17, t * 0.12, t * 0.42, t * alto_hojas, AZUL_CLARO, AZUL_CLARO)
    hoja(t * 0.38, t * 0.24, t * 0.44, t * alto_hojas, BLANCO, BLANCO)
    # rayo
    cx, cy = t * 0.60, t * (0.24 + alto_hojas / 2)
    a = t * (alto_hojas * 0.40)
    rayo = [(0.10, -1.00), (-0.55, 0.12), (-0.05, 0.12), (-0.22, 1.00), (0.55, -0.20), (0.05, -0.20), (0.30, -1.00)]
    d.polygon([(cx + x * a, cy + y * a) for x, y in rayo], fill=(255, 196, 0, 255))
    if progreso is not None:
        x0, x1 = t * 0.10, t * 0.90
        y0, y1 = t * 0.80, t * 0.93
        d.rounded_rectangle((x0, y0, x1, y1), radius=(y1 - y0) / 2, fill=(0, 40, 90, 255))
        color = NARANJA if (pausado or aviso) else VERDE
        ancho = (x1 - x0) * max(0.0, min(1.0, progreso))
        if ancho > (y1 - y0):
            d.rounded_rectangle((x0, y0, x0 + ancho, y1), radius=(y1 - y0) / 2, fill=color)
        elif ancho > 0:
            d.ellipse((x0, y0, x0 + (y1 - y0), y1), fill=color)
    return img.resize((tam, tam), Image.LANCZOS)


class Bandeja:
    """Envuelve pystray. Las órdenes del menú se dejan en `ordenes` para que la ventana las ejecute."""

    def __init__(self, titulo="Flash Copia"):
        self.ordenes = queue.Queue()
        self.icono = None
        self._ultimo = None
        self.pausado = False
        self.reemplazar = True
        if pystray is None or Image is None:
            return
        I = pystray.MenuItem
        menu = pystray.Menu(
            I("Mostrar Flash Copia", lambda: self.ordenes.put("mostrar"), default=True),
            I(lambda _i: "Continuar" if self.pausado else "Pausar", lambda: self.ordenes.put("pausa")),
            pystray.Menu.SEPARATOR,
            I("Usar Flash Copia al pegar (Ctrl+V)", lambda: self.ordenes.put("reemplazar"),
              checked=lambda _i: self.reemplazar),
            I("Opciones…", lambda: self.ordenes.put("opciones")),
            pystray.Menu.SEPARATOR,
            I("Salir de Flash Copia", lambda: self.ordenes.put("salir")),
        )
        try:
            self.icono = pystray.Icon("Flash Copia", dibujar_icono(64), titulo, menu)
            self.icono.run_detached()
        except Exception:
            self.icono = None

    @property
    def disponible(self):
        return self.icono is not None

    def actualizar(self, progreso, texto, pausado=False, aviso=False):
        if not self.icono:
            return
        self.pausado = pausado
        clave = (None if progreso is None else int(progreso * 50), pausado, aviso)
        try:
            if clave != self._ultimo:
                self._ultimo = clave
                self.icono.icon = dibujar_icono(64, progreso, pausado, aviso)
            texto = texto[:120]
            if self.icono.title != texto:
                self.icono.title = texto
        except Exception:
            pass

    def avisar(self, titulo, texto):
        if self.icono:
            try:
                self.icono.notify(texto, titulo)
            except Exception:
                pass

    def parar(self):
        if self.icono:
            try:
                self.icono.stop()
            except Exception:
                pass
