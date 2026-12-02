# Flash Copia

Copiador de archivos para Windows 11, gratis: cola de copias que se puede ordenar,
pausar y continuar, saltar archivos, reintentar errores y **forzar la copia** aunque
no quepa todo en el destino (copia lo que entra y sigue solo cuando hay espacio).

- Toma el **Ctrl+V del Explorador** cuando se pegan archivos (se puede desactivar).
- Vive en la **bandeja** junto al reloj con el progreso dibujado en el icono.
- Ventana pequeña como la de Windows 11 (con gráfica de velocidad); al maximizar muestra la cola.
- Aspecto Windows 11: tema claro/oscuro automático, iconos Fluent (Microsoft, MIT), barra de título a juego.
- Reanuda copias cortadas, verifica (opcional), limita velocidad, apaga el PC al terminar.

## Descargar

En **Releases** está `FlashCopia-Instalador.exe` (se compila solo en GitHub Actions
con cada cambio en `main`). Instrucciones en `LEEME.txt`.

## Código

- `app/motor.py` — motor de copia (sin interfaz). Pruebas: `python pruebas/prueba_motor.py`
- `app/flash_copia.py` — ventana (Tkinter + tema Sun Valley)
- `app/sistema.py` — Windows: portapapeles, Ctrl+V del Explorador, menú contextual, inicio
- `app/bandeja.py` — icono en la bandeja
- `instalador/flash-copia.iss` — instalador (Inno Setup)
